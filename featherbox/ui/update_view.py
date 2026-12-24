"""Atualização na tela: quando procurar, o aviso, o cartão das Configurações e o item da bandeja.

``services/updater.py`` faz o trabalho; aqui se decide o que mostrar, onde e quando.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from featherbox import APP_NAME, __version__
from featherbox.core.context import AppServices
from featherbox.core.update_source import PAGE_URL
from featherbox.services.updater import Updater, UpdateState
from featherbox.ui.announce import announce
from featherbox.ui.api import Card, StatusLabel, button, muted, row, subtitle

FIRST_CHECK_MS = 10_000
CHECK_INTERVAL_MS = 12 * 60 * 60 * 1000
WATCH_MS = 1000  # enquanto o aviso espera a janela ficar livre
STOP_SECONDS = 3
AUTO = "updates.auto"  # por computador, fora do backup

RESTART = (
    "O app fecha e abre de novo. Seus dados continuam como estão; texto ainda não salvo nas telas "
    "se perde."
)
PRIVACY = (
    f"O {APP_NAME} procura versão nova ao abrir e a cada 12 horas. Isso mostra ao GitHub só o "
    "acesso, como em qualquer site: seu endereço IP e o horário. Nada seu é enviado."
)
NOT_INSTALLED = "Esta cópia não se atualiza sozinha."
WORKING = ("downloading", "waiting", "installing")
UPDATED, UNFINISHED = "updated", "unfinished"  # só na abertura depois de uma troca


@dataclass(frozen=True)
class Texts:
    """O que cada lugar diz sobre um estado."""

    title: str
    text: str
    tray: str
    tray_enabled: bool = True


def describe(state: UpdateState, current: str) -> Texts:
    new = state.version
    searching = Texts("Procurando atualizações…", "", "Procurando atualizações…", False)
    failed = Texts("A atualização não foi feita", state.message, f"Atualizar agora ({new})")
    known: dict[str, Texts] = {
        "checking": searching,
        "available": Texts(
            "Nova atualização disponível",
            f"A versão {new} do {APP_NAME} está pronta para instalar. Você está na versão "
            f"{current}.",
            f"Atualizar agora ({new})",
        ),
        "downloading": Texts(
            f"Atualizando para a versão {new}",
            f"Baixando: {state.percent}%",
            f"Baixando a versão {new}: {state.percent}%",
        ),
        "waiting": Texts(
            f"Atualizando para a versão {new}",
            f"Esperando terminar: {state.message}. A atualização começa em seguida.",
            f"Versão {new}: esperando terminar o trabalho",
        ),
        "installing": Texts(
            f"Atualizando para a versão {new}",
            f"Instalando. O {APP_NAME} vai fechar e abrir de novo sozinho.",
            "Instalando a atualização…",
            False,
        ),
        "failed": failed,
        UPDATED: Texts(
            "Atualização concluída",
            f"Atualizado para a versão {current}.",
            "Verificar atualizações",
        ),
        UNFINISHED: Texts(
            "A atualização não terminou",
            f"O app continua na versão {current}.",
            "Verificar atualizações",
        ),
    }
    return known.get(state.kind) or Texts(
        f"Você está na versão {current}", "", "Verificar atualizações"
    )


class UpdateCenter(QObject):
    """Liga o ``Updater`` à janela e à bandeja. Só existe no app instalado."""

    changed = Signal()

    def __init__(
        self,
        services: AppServices,
        updater: Updater,
        window: Any,
        tray: Any | None,
        show_window: Callable[[], None],
        current: str = __version__,
    ) -> None:
        super().__init__(window)
        self.app = services
        self.updater = updater
        self.current = current
        self.window = window
        self.tray = tray
        self._show_window = show_window
        self.opening = ""  # UPDATED ou UNFINISHED, até a pessoa ver ou haver algo mais novo
        self._wanted = False  # há um aviso esperando a janela ficar livre
        self._told = ""  # versão que a bandeja já anunciou
        self._from_tray = False  # a procura em curso foi pedida pela bandeja
        self._last = "idle"
        self._percent = -1
        self._tasks: set[asyncio.Task] = set()
        self._first = QTimer(self, singleShot=True, interval=FIRST_CHECK_MS)
        self._again = QTimer(self, interval=CHECK_INTERVAL_MS)
        self._watch = QTimer(self, interval=WATCH_MS)
        for timer in (self._first, self._again):
            timer.timeout.connect(lambda: self.check(manual=False))
        self._watch.timeout.connect(self.place_notice)
        self.notice = UpdateNotice(self, window)
        self._unsubscribe = updater.changed.subscribe(self._updated)
        if tray:
            tray.set_update(self._tray_clicked)
            tray.icon.messageClicked.connect(self._message_clicked)
        self._refresh_tray()

    # -- estado ---------------------------------------------------------------
    @property
    def state(self) -> UpdateState:
        return UpdateState(self.opening) if self.opening else self.updater.state

    @property
    def automatic(self) -> bool:
        return self.app.settings.get_state(AUTO, True) is not False

    def set_automatic(self, enabled: bool) -> None:
        self.app.settings.set_state(AUTO, None if enabled else False)
        self._schedule()

    def start(self, expected: str | None) -> None:
        """``expected``: a versão que o instalador devia ter deixado, se houve uma troca."""
        if expected:
            self.opening = UPDATED if expected == self.current else UNFINISHED
            self._refresh()
            self._want()
        self._schedule()

    def _schedule(self) -> None:
        for timer in (self._first, self._again):
            timer.start() if self.automatic else timer.stop()

    def dismissed(self) -> None:
        """A pessoa fechou o aviso: o resultado da troca já foi visto."""
        if self.opening == UPDATED:
            self.opening = ""
            self._refresh()

    def _refresh(self) -> None:
        self.notice.refresh()
        self._refresh_tray()
        self.changed.emit()

    # -- ações ----------------------------------------------------------------
    def check(self, manual: bool, from_tray: bool = False) -> None:
        if manual:
            self._from_tray = from_tray
        self._run(self.updater.check(manual))

    def install(self) -> None:
        """Baixa e instala. Numa tarefa própria: se fosse do app, esperaria por si mesma."""
        if self.state.kind == UNFINISHED:
            self.check(manual=True)
        elif self.state.kind in ("available", "failed"):
            self._run(self.updater.install())

    def cancel(self) -> None:
        self.updater.cancel()

    def _run(self, work: Any) -> None:
        task = asyncio.get_event_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def stop(self) -> None:
        """Antes de sair: nada novo começa, e o download em curso para."""
        self.close()
        for task in list(self._tasks):
            if self.updater.state.kind != "installing":
                task.cancel()
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=STOP_SECONDS)

    def close(self) -> None:
        self._unsubscribe()
        for timer in (self._first, self._again, self._watch):
            timer.stop()
        self._wanted = False
        self.updater.cancel()
        self.notice.hide()

    # -- reação ---------------------------------------------------------------
    def _updated(self, state: UpdateState) -> None:
        before, self._last = self._last, state.kind
        if state.manual or state.kind in ("available", "failed", *WORKING):
            self.opening = ""
        self._refresh()
        asked, answered = state.manual, before == "checking" and state.kind != "checking"
        if answered and state.kind == "available":
            self._want(ask=asked)
        elif answered and asked and state.kind in ("none", "check_error"):
            self._answer(state)
        elif state.kind == "failed":
            self._want()
        if answered:
            self._from_tray = False
        self._speak(state, before)

    def _answer(self, state: UpdateState) -> None:
        """Só o que a pessoa pediu tem resposta quando não há versão nova."""
        text = answer_text(state, self.current)
        announce(self.window, text)
        if self._from_tray and self.tray:
            self.tray.notify(APP_NAME, text)

    def _speak(self, state: UpdateState, before: str) -> None:
        """O leitor de tela ouve as mudanças e o progresso de 25 em 25."""
        if state.kind not in (*WORKING, "failed"):
            self._percent = -1
            return
        step = state.percent // 25
        if state.kind != before or (state.kind == "downloading" and step != self._percent):
            self._percent = step
            texts = describe(state, self.current)
            announce(self.window, f"{texts.title}. {texts.text}")

    # -- aviso ----------------------------------------------------------------
    def _want(self, ask: bool = False) -> None:
        self._wanted = True
        self._watch.start()
        self.place_notice()
        version = self.state.version
        if self._wanted and self.tray and not self.window.isVisible() and version:
            if self._told != version or ask or self.state.kind == "failed":
                self._told = version
                texts = describe(self.state, self.current)
                self.tray.notify(texts.title, texts.text)

    @property
    def _window_free(self) -> bool:
        window = self.window
        return (
            window.isVisible()
            and not window.isMinimized()
            and not window.is_locked
            and QApplication.activeModalWidget() is None
            and QApplication.activePopupWidget() is None
        )

    def place_notice(self) -> None:
        """Mostra o aviso quando a janela estiver livre; com ela escondida, ele a acompanha."""
        if self.notice.isVisible():
            if not self.window.isVisible() or self.window.is_locked:
                self.notice.hide()
                self._wanted = True
        elif self._wanted and self._window_free:
            self._wanted = False
            self.notice.appear()
            texts = describe(self.state, self.current)
            announce(self.window, f"{texts.title}. {texts.text}")
        if not self._wanted and not self.notice.isVisible():
            self._watch.stop()

    def open_notice(self) -> None:
        """A pessoa pediu para ver: aqui, sim, o aviso recebe o foco."""
        self._show_window()
        self._wanted = True
        self._watch.start()
        self.place_notice()
        if self.notice.isVisible():
            self.notice.raise_()
            self.notice.activateWindow()
            self.notice.focus_action()

    def _tray_clicked(self) -> None:
        if self.state.kind in ("available", "failed", *WORKING):
            self.open_notice()  # o aviso diz o que se perde antes de fechar o app
        else:
            self.check(manual=True, from_tray=True)

    def _message_clicked(self) -> None:
        if self._wanted:
            self.open_notice()

    def _refresh_tray(self) -> None:
        if self.tray:
            texts = describe(self.state, self.current)
            self.tray.show_update(texts.tray, texts.tray_enabled)


def answer_text(state: UpdateState, current: str) -> str:
    if state.kind == "check_error":
        return state.message
    return f"Você já está na versão mais recente ({current})."


def _progress_bar() -> QProgressBar:
    bar = QProgressBar()
    bar.setRange(0, 100)
    bar.setTextVisible(False)
    bar.setAccessibleName("Progresso da atualização")
    return bar


def _show_progress(bar: QProgressBar, state: UpdateState) -> None:
    if state.kind == "waiting":
        bar.setRange(0, 0)  # sem prazo conhecido
    else:
        bar.setRange(0, 100)
        bar.setValue(state.percent if state.kind == "downloading" else 100)
    bar.setVisible(state.kind in WORKING)


class UpdateNotice(QDialog):
    """Janela à parte, não modal: aparece sem tirar o foco de onde a pessoa está."""

    def __init__(self, center: UpdateCenter, parent: QWidget) -> None:
        super().__init__(parent)
        self.center = center
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        self.title = subtitle("")
        self.text = muted("")
        self.text.setProperty("role", "")
        self.notes = muted("")
        self.warning = muted(RESTART)
        self.active = StatusLabel()
        self.bar = _progress_bar()
        policy = self.bar.sizePolicy()
        policy.setRetainSizeWhenHidden(True)  # o progresso aparece sem mexer no resto
        self.bar.setSizePolicy(policy)
        self.update_button = button("Atualizar agora", "primary")
        self.update_button.clicked.connect(self._update)
        self.cancel_button = button("Cancelar")
        self.cancel_button.clicked.connect(self._cancel)
        self.later_button = button("Depois")
        self.later_button.clicked.connect(self.reject)
        # Enter numa janela que apareceu sozinha não pode começar nem adiar nada.
        for item in (self.update_button, self.cancel_button, self.later_button):
            item.setAutoDefault(False)
        for item in (self.title, self.text, self.notes, self.warning, self.active, self.bar):
            layout.addWidget(item)
        layout.addStretch(1)
        layout.addLayout(row(self.update_button, self.cancel_button, self.later_button))

    def appear(self) -> None:
        self.refresh()
        area = self.parentWidget().frameGeometry()
        self.move(area.right() - self.width() - 24, area.bottom() - self.height() - 48)
        self.show()

    def refresh(self) -> None:
        state = self.center.state
        working = state.kind in WORKING
        # Durante a troca a altura fica a que estava: os botões não fogem do cursor.
        if working and self.isVisible():
            self.setFixedHeight(self.height())
        else:
            self.setMinimumHeight(0)
            self.setMaximumHeight(16_777_215)
        if state.kind not in ("available", "failed", UPDATED, UNFINISHED, *WORKING):
            self.hide()
            return
        texts = describe(state, self.center.current)
        self.setWindowTitle(texts.title)
        self.title.setText(texts.title)
        self.text.setText(texts.text)
        self.notes.setText(state.notes)
        self.notes.setVisible(bool(state.notes))
        offered = state.kind in ("available", "failed")
        self.warning.setVisible(offered or working)
        signals = [signal.text for signal in self.center.app.hub.signals.values()]
        self.active.show_message(
            f"Em execução: {'; '.join(signals)}" if signals and offered else "", "warn"
        )
        _show_progress(self.bar, state)
        focused = self.update_button.hasFocus()
        retry = state.kind in ("failed", UNFINISHED)
        self.update_button.setText("Tentar de novo" if retry else "Atualizar agora")
        self.update_button.setVisible(state.kind != UPDATED)
        self.update_button.setEnabled(not working)
        self.cancel_button.setVisible(working)
        self.cancel_button.setEnabled(state.kind != "installing")
        self.later_button.setText("Depois" if state.kind == "available" else "Fechar")
        if working and focused:
            self.cancel_button.setFocus()
        elif not self.isVisible() or not working:
            self.adjustSize()

    def reject(self) -> None:
        super().reject()
        self.center.dismissed()

    def focus_action(self) -> None:
        for item in (self.update_button, self.cancel_button, self.later_button):
            if item.isVisible() and item.isEnabled():
                item.setFocus(Qt.FocusReason.OtherFocusReason)
                return

    def _update(self) -> None:
        self.center.install()

    def _cancel(self) -> None:
        self.center.cancel()
        self.later_button.setFocus()


class UpdatesCard(Card):
    """Linha "Atualizações" das Configurações. Sem ``center``, a cópia não se atualiza sozinha."""

    def __init__(self, center: UpdateCenter | None, parent: QWidget | None = None) -> None:
        super().__init__("Atualizações", parent)
        self.center = center
        self.state = StatusLabel()
        self.detail = muted("")
        self.body.addWidget(self.state)
        self.body.addWidget(self.detail)
        if center is None:
            self.state.show_message(f"{APP_NAME} {__version__}. {NOT_INSTALLED}")
            self.detail.setText("As versões novas ficam na página de download, no GitHub.")
            self.page_button = button("Abrir a página de download")
            self.page_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(PAGE_URL)))
            self.body.addLayout(row(self.page_button))
            return
        self.bar = _progress_bar()
        self.body.addWidget(self.bar)
        self.check_button = button("Procurar atualizações")
        self.check_button.clicked.connect(self._check)
        self.update_button = button("Atualizar agora", "primary")
        self.update_button.clicked.connect(self._update)
        self.cancel_button = button("Cancelar")
        self.cancel_button.clicked.connect(self._cancel)
        self.body.addLayout(row(self.check_button, self.update_button, self.cancel_button))
        self.automatic = QCheckBox("Procurar atualizações sozinho")
        self.automatic.setChecked(center.automatic)
        self.automatic.toggled.connect(center.set_automatic)
        self.body.addWidget(self.automatic)
        self.body.addWidget(muted(f"{PRIVACY} Desligado, o botão acima continua funcionando."))
        center.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        if self.center is None:
            return
        state, current = self.center.state, self.center.current
        kind = state.kind
        texts = describe(state, current)
        text, level, detail = texts.title, "", texts.text
        if kind == "available":
            text = f"Nova versão {state.version} disponível"
            detail = f"Você está na versão {current}. {RESTART}"
        elif kind == "checking" or (kind == "check_error" and not state.manual):
            text = f"Você está na versão {current}"
            detail = ""
        elif kind == "none":
            text, level = f"Você está na versão {current}", "ok"
            if state.manual:
                text = answer_text(state, current)
        elif kind == "check_error":
            text, level = state.message, "warn"
        elif kind == "failed":
            text, level, detail = texts.text, "error", ""
        elif kind == UNFINISHED:
            text, level, detail = f"{texts.title}. {texts.text}", "warn", ""
        elif kind == UPDATED:
            text, level, detail = texts.text, "ok", ""
        elif kind in WORKING:
            level = "busy"
        self.state.show_message(text, level)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        _show_progress(self.bar, state)
        working = kind in WORKING
        offered = kind in ("available", "failed", UNFINISHED)
        searching = kind == "checking"
        up_to_date = kind == "none"
        label = f"{APP_NAME} {current} · Atualizado" if up_to_date else "Procurar atualizações"
        # Continua ligado durante a procura: desligar o botão tiraria o foco de quem usa o teclado.
        self.check_button.setText("Procurando…" if searching else label)
        self.check_button.setAccessibleName(
            f"{APP_NAME} {current}, atualizado. Procurar de novo" if up_to_date else ""
        )
        focused = self.update_button.hasFocus() or self.check_button.hasFocus()
        self.check_button.setVisible(not working and not offered)
        self.update_button.setVisible(working or offered)
        self.update_button.setEnabled(offered)
        self.update_button.setText(
            "Atualizar agora" if not offered or kind == "available" else "Tentar de novo"
        )
        self.cancel_button.setVisible(working)
        self.cancel_button.setEnabled(kind != "installing")
        if focused and working:
            self.cancel_button.setFocus()
        elif focused and offered:
            self.update_button.setFocus()

    def _check(self) -> None:
        self.center.check(manual=True)

    def _update(self) -> None:
        self.center.install()

    def _cancel(self) -> None:
        self.center.cancel()
