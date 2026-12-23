"""Tela para criptografar e descriptografar arquivos e pastas."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QFormLayout, QLabel, QProgressBar, QRadioButton

from featherbox_kit.passwords import PasswordError, check_new, generate
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.clipboard import SecretClipboard
from featherbox_kit.qt.password_field import PasswordField
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import folders, logic
from .age_format import HighCost

_CLIPBOARD_SECONDS = 20
_SHOWN = 10  # itens deixados de fora que aparecem um a um
_log = logging.getLogger(__name__)


class _DropArea(FileDropArea):
    """Aceita também uma pasta arrastada."""

    def accepted(self, paths: Iterable[Path]) -> list[Path]:
        return [path for path in paths if path.is_file() or path.is_dir()][:1]


class CryptoFilesPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.job: logic.Job | None = None
        self.source: Path | None = None
        self.clipboard = SecretClipboard(_CLIPBOARD_SECONDS, self)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._show_progress)
        self._build_source()
        self._build_password()
        self._build_action()
        self.body.addStretch(1)
        self.encrypting.toggled.connect(self._sync)
        self._sync()

    # -- montagem -------------------------------------------------------------------
    def _build_source(self) -> None:
        self.source_card = card = Card("1. Arquivo ou pasta")
        self.encrypting = QRadioButton("Criptografar")
        self.decrypting = QRadioButton("Descriptografar")
        self.encrypting.setChecked(True)
        card.body.addLayout(row(self.encrypting, self.decrypting))
        drop = _DropArea("Arraste um arquivo ou uma pasta aqui, ou clique para escolher um arquivo")
        drop.files_selected.connect(lambda paths: self.set_source(paths[0]))
        card.body.addWidget(drop)
        self.folder_button = button("Escolher pasta…", icon="folder")
        self.folder_button.clicked.connect(self.choose_folder)
        self.source_label = muted("Nada escolhido.")
        card.body.addLayout(row(self.folder_button))
        card.body.addWidget(self.source_label)
        self.extract = QCheckBox("Extrair a pasta (desmarque para salvar só o arquivo .tar)")
        self.extract.setChecked(True)
        card.body.addWidget(self.extract)
        self.body.addWidget(card)

    def _build_password(self) -> None:
        self.password_card = card = Card("2. Senha")
        self.password, self.confirmation = PasswordField(), PasswordField()
        self.password.setPlaceholderText("12 caracteres ou mais")
        form = QFormLayout()
        self.confirmation_label = QLabel("Repita a senha")
        form.addRow("Senha", self.password)
        form.addRow(self.confirmation_label, self.confirmation)
        card.body.addLayout(form)
        self.generate_button = button("Gerar senha", icon="sparkles")
        self.generate_button.clicked.connect(self.generate_password)
        self.copy_button = button("Copiar senha")
        self.copy_button.clicked.connect(self.copy_password)
        card.body.addLayout(row(self.generate_button, self.copy_button))
        self.password_status = StatusLabel()
        card.body.addWidget(self.password_status)
        self.warning = muted(
            "Senha perdida não tem recuperação: nem este programa nem ninguém abre o arquivo sem "
            "ela. Guarde-a em um lugar seguro antes de continuar."
        )
        card.body.addWidget(self.warning)
        self.understood = QCheckBox("Entendi que sem esta senha ninguém recupera o arquivo")
        card.body.addWidget(self.understood)
        self.body.addWidget(card)

    def _build_action(self) -> None:
        card = Card("3. Resultado")
        self.run_button = button("Criptografar e salvar…", "primary")
        self.run_button.clicked.connect(self.start)
        self.cancel_button = button("Cancelar")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        card.body.addLayout(row(self.run_button, self.cancel_button))
        self.progress = QProgressBar()
        self.progress.hide()
        card.body.addWidget(self.progress)
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        self.note = muted("")
        card.body.addWidget(self.note)
        self.body.addWidget(card)

    def _sync(self, *_) -> None:
        encrypt = self.encrypting.isChecked()
        for widget in (
            self.folder_button,
            self.confirmation_label,
            self.confirmation,
            self.generate_button,
            self.copy_button,
            self.warning,
            self.understood,
        ):
            widget.setVisible(encrypt)
        is_folder = self.source is not None and folders.is_folder(self.source)
        self.extract.setVisible(not encrypt and is_folder)
        self.password.setPlaceholderText("12 caracteres ou mais" if encrypt else "")
        self.password_status.clear()
        verb = "Criptografar" if encrypt else "Descriptografar"
        self.run_button.setText(f"{verb} e salvar…")
        self.note.setText(
            "O original não é alterado nem apagado: ele continua legível no disco, e cabe a você "
            "decidir o que fazer com ele. O nome do arquivo continua visível; só o conteúdo fica "
            "protegido."
            if encrypt
            else "O resultado vai direto para onde você escolher, sem cópia em outro lugar. Só é "
            "entregue se o arquivo estiver inteiro. O arquivo .age não é alterado."
        )

    # -- entrada --------------------------------------------------------------------
    def set_source(self, path: Path) -> None:
        self.source = Path(path)
        is_dir = self.source.is_dir()
        self.source_label.setText(f"{'Pasta' if is_dir else 'Arquivo'}: {self.source}")
        self.status.clear()
        sealed = not is_dir and self.source.suffix.lower() == logic.SUFFIX
        (self.decrypting if sealed else self.encrypting).setChecked(True)
        self._sync()

    def choose_folder(self) -> None:
        chosen = dialogs.ask_directory(self)
        if chosen:
            self.set_source(Path(chosen))

    def generate_password(self) -> None:
        password = generate()
        self.password.setText(password)
        self.confirmation.setText(password)
        self._copy(password, "Senha gerada e copiada")

    def copy_password(self) -> None:
        if self.password.text():
            self._copy(self.password.text(), "Senha copiada")

    def _copy(self, password: str, done: str) -> None:
        self.clipboard.copy(password)
        self.password_status.show_message(
            f"{done}. Ela some da área de transferência em {_CLIPBOARD_SECONDS} segundos: "
            "guarde-a agora em um lugar seguro.",
            "warn",
        )

    # -- execução -------------------------------------------------------------------
    def start(self) -> None:
        if self.job is not None:
            return
        encrypt = self.encrypting.isChecked()
        password = self.password.text()
        try:
            if self.source is None:
                raise logic.CryptoFileError("Escolha um arquivo ou uma pasta.")
            if encrypt:
                check_new(password, self.confirmation.text())
                if not self.understood.isChecked():
                    raise logic.CryptoFileError(
                        "Marque que entendeu que a senha perdida não tem recuperação."
                    )
            elif not password:
                raise logic.CryptoFileError("Digite a senha.")
            work = self._encryption(password) if encrypt else self._decryption(password)
        except (logic.CryptoFileError, PasswordError) as error:
            self.status.show_message(str(error), "error")
            return
        if work is not None:
            self._run(work)

    def _encryption(self, password: str) -> Callable[[logic.Job, bool], str] | None:
        source, saving = self.source, self.ctx.files.saving_to
        module = folders if source.is_dir() else logic
        target = self._ask_target(module.encrypted_name(source))
        if target is None:
            return None
        replace = target.exists()  # o diálogo já perguntou; se surgir depois, é recusado

        def work(job: logic.Job, _: bool) -> str:
            skipped = module.save_encrypted(
                source, target, password, replace=replace, saving=saving, job=job
            )
            text = f"Salvo e conferido em {target}."
            if skipped:
                names = "\n".join(skipped[:_SHOWN])
                more = f"\n… e mais {len(skipped) - _SHOWN}" if len(skipped) > _SHOWN else ""
                text += f"\nFicaram de fora {len(skipped)} link(s) ou item(ns) especial(is):\n"
                text += names + more
            return text

        return work

    def _decryption(self, password: str) -> Callable[[logic.Job, bool], str] | None:
        source, saving = self.source, self.ctx.files.saving_to
        if folders.is_folder(source) and self.extract.isChecked():
            chosen = dialogs.ask_directory(self, str(source.parent))
            if not chosen:
                return None
            target = folders.free_path(Path(chosen) / folders.decrypted_name(source))

            def work(job: logic.Job, allow: bool) -> str:
                folders.save_decrypted(source, target, password, job=job, allow_high_cost=allow)
                return f"Pasta extraída em {target}."
        else:
            target = self._ask_target(logic.decrypted_name(source))
            if target is None:
                return None
            replace = target.exists()

            def work(job: logic.Job, allow: bool) -> str:
                logic.save_decrypted(
                    source,
                    target,
                    password,
                    replace=replace,
                    saving=saving,
                    job=job,
                    allow_high_cost=allow,
                )
                return f"Salvo em {target}."

        return self._with_leftovers(work, target.parent)

    @staticmethod
    def _with_leftovers(work, folder: Path) -> Callable[[logic.Job, bool], str]:
        """Avisa de sobras de uma queda anterior, que podem ter conteúdo decifrado."""

        def wrapped(job: logic.Job, allow: bool) -> str:
            found = logic.leftovers(folder)
            text = work(job, allow)
            if found:
                text += (
                    f"\nHá {len(found)} sobra(s) de operação interrompida em {folder}, com nome "
                    "iniciado por .parcial-. Podem ter conteúdo decifrado: se nada estiver em "
                    "andamento, apague-as."
                )
            return text

        return wrapped

    def _ask_target(self, name: str) -> Path | None:
        chosen = dialogs.ask_save_path(self, str(self.source.parent / name))
        return Path(chosen) if chosen else None

    def _run(self, work: Callable[[logic.Job, bool], str], allow_high_cost: bool = False) -> None:
        job = self.job = logic.Job()
        self._busy(True)
        self.status.clear()

        def failed(error: Exception) -> None:
            self._finished()
            if isinstance(error, HighCost) and not allow_high_cost:
                question = f"{error} O computador pode ficar lento. Continuar?"
                if dialogs.confirm(self, "Muita memória", question, "Continuar"):
                    self._run(work, allow_high_cost=True)
                return
            text = logic.explain(error)
            if text.startswith("Erro inesperado"):  # a exceção pode trazer dados do usuário
                _log.error("Falha inesperada: %s", type(error).__name__)
            level = "warn" if isinstance(error, logic.Cancelled) else "error"
            self.status.show_message(text, level)

        # A gravação inteira fica na thread: se a tela fechar, é ela que apaga o parcial.
        self.task = self.ctx.run_async(
            asyncio.to_thread(work, job, allow_high_cost), self._done, failed
        )

    def _done(self, text: str) -> None:
        self._finished()
        self._wipe()
        self.status.show_message(text, "warn" if "\n" in text else "ok")

    def _finished(self) -> None:
        self.job = None
        self._busy(False)

    def _busy(self, busy: bool) -> None:
        for widget in (self.source_card, self.password_card, self.run_button):
            widget.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        self.progress.setVisible(busy)
        if busy:
            self._show_progress()
            self._timer.start()
        else:
            self._timer.stop()

    def _show_progress(self) -> None:
        if self.job is None:
            return
        stage, fraction = self.job.state
        self.progress.setRange(0, 100 if fraction else 0)  # sem medida: barra em movimento
        self.progress.setValue(int(fraction * 100))
        self.progress.setFormat(f"{stage} %p%")
        if stage and not self.job.cancel.is_set():
            self.status.show_message(f"{stage}…", "busy")

    def cancel(self) -> None:
        if self.job is not None:
            self.job.cancel.set()
            self.cancel_button.setEnabled(False)
            self.status.show_message("Cancelando…", "busy")

    def _wipe(self) -> None:
        self.password.wipe()
        self.confirmation.wipe()
        self.understood.setChecked(False)
        self.password_status.clear()

    def shutdown(self) -> None:
        if self.job is not None:
            self.job.cancel.set()
        self._timer.stop()
        self._wipe()
        self.clipboard.clear_now()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(
            CryptoFilesPage, StandaloneContext("cripto_arquivos"), title="Criptografar arquivos"
        )
    )
