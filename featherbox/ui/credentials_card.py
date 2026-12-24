"""Cartão "Chaves e tokens": guarda, troca, copia e apaga sem nunca mostrar um valor guardado."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, Signal
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent, QKeyEvent, Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QLineEdit, QVBoxLayout, QWidget

from featherbox.core.context import AppServices
from featherbox.core.credentials import OTHER, SERVICES, Credential, CredentialError
from featherbox.ui import dialogs
from featherbox.ui.api import Card, StatusLabel, button, muted, row, subtitle
from featherbox_kit.qt.clipboard import SecretClipboard
from featherbox_kit.qt.password_field import PasswordField

MASK = "••••••••"
MAX_BYTES = 16 * 1024
COPY_SECONDS = 20
_UNUSED = "Só guardada. Nenhuma ferramenta do Featherbox usa esta chave por enquanto."
_SERVICES = {service.id: service for service in SERVICES}
_CLIENT = ("google_client_id", "google_client_secret")
_ALIASES = {"GOOGLE_API_KEY": "gemini_api_key"}  # nome que o próprio Google também usa


class InvalidValueError(ValueError):
    """A mensagem pode ser mostrada; nunca traz o valor."""


def clean_value(text: str) -> str:
    """Tira as sobras das pontas. O formato da chave não é conferido: muda sem aviso."""
    value = text.strip()
    if not value:
        raise InvalidValueError("Cole o valor antes de salvar.")
    if len(value.splitlines()) > 1 or "\0" in value:
        raise InvalidValueError(
            "O valor tem uma quebra de linha no meio. Copie-o de novo, inteiro."
        )
    if len(value.encode("utf-8", "replace")) > MAX_BYTES:
        raise InvalidValueError("O valor passa de 16 KB. Confira se copiou só a chave.")
    return value


def announce(widget: QWidget, text: str) -> None:
    """Lê ``text`` no leitor de tela sem mover o foco."""
    if text and QAccessible.isActive():
        QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(widget, text))


@dataclass(frozen=True)
class Field:
    id: str
    label: str
    secret: bool = True


class CredentialRow(QWidget):
    """Um serviço: estado, ações e, só enquanto se digita, os campos."""

    changed = Signal()

    def __init__(
        self,
        app: AppServices,
        copy: Callable[[str], None],
        title: str,
        hint: str,
        fields: Sequence[Field],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.app = app
        self.title = title
        self.fields = fields
        self.inputs: list[QLineEdit] = []
        self.stored = False
        self._copy = copy
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.setSpacing(6)
        name = muted(title)
        name.setProperty("role", "")
        font = name.font()
        font.setBold(True)
        name.setFont(font)
        layout.addWidget(name)
        layout.addWidget(muted(hint))
        self.state = StatusLabel()
        layout.addWidget(self.state)
        self.edit_button = button("Adicionar")
        self.edit_button.clicked.connect(self.edit)
        self.copy_buttons = [
            button("Copiar" if len(fields) == 1 else f"Copiar {field.label}") for field in fields
        ]
        for item, field in zip(self.copy_buttons, fields, strict=True):
            item.clicked.connect(lambda _=False, id=field.id: self.copy(id))
            item.setAccessibleName(f"{item.text()}: {title}")
        self.delete_button = button("Apagar", "danger")
        self.delete_button.setAccessibleName(f"Apagar: {title}")
        self.delete_button.clicked.connect(self.delete)
        layout.addLayout(row(self.edit_button, *self.copy_buttons, self.delete_button))
        self.editor = QWidget()
        self._editor_body = QVBoxLayout(self.editor)
        self._editor_body.setContentsMargins(0, 0, 0, 0)
        self.editor.hide()
        layout.addWidget(self.editor)
        self.message = StatusLabel()
        layout.addWidget(self.message)

    # -- estado -------------------------------------------------------------
    def refresh(self, items: dict[str, Credential], usable: bool) -> None:
        found = {field.id: self.app.resolve(field.id) for field in self.fields}
        unreadable = [f for f in self.fields if (i := items.get(f.id)) and not i.readable]
        in_app = [field.id for field in self.fields if found[field.id][1] == "app"]
        self.stored = bool(in_app or unreadable)
        text, level = self._describe(found, unreadable)
        self.state.show_message(text, level)
        self.edit_button.setText("Trocar" if self.stored else "Adicionar")
        self.edit_button.setAccessibleName(f"{self.edit_button.text()}: {self.title}")
        self.edit_button.setEnabled(usable)
        self.delete_button.setVisible(self.stored)
        self.delete_button.setEnabled(usable)
        for item, field in zip(self.copy_buttons, self.fields, strict=True):
            item.setVisible(field.id in in_app)

    def _describe(self, found: dict[str, tuple[str, str]], unreadable: list) -> tuple[str, str]:
        used = any(_SERVICES[f.id].used_by for f in self.fields if f.id in _SERVICES)
        prefix = "Em uso: " if used else ""
        both = len(self.fields) > 1
        missing = [field.label for field in self.fields if not found[field.id][0]]
        origins = {origin for value, origin in found.values() if value}
        if unreadable:
            text = "A guardada no app não pode ser lida neste computador. Digite-a de novo."
            if not missing:
                text += f" {prefix or 'Achada: '}a que veio {_place(origins, self.fields)}."
            return text, "warn"
        if len(missing) == len(self.fields):
            return ("Sem ID e segredo." if both else "Sem chave."), ""
        if missing:
            return f"Falta o {missing[0]} do cliente.", "warn"
        if len(origins) > 1:
            return (
                "O ID e o segredo vêm de lugares diferentes. Se o Google recusar, troque os dois "
                "aqui.",
                "warn",
            )
        if origins == {"app"}:
            what = "ID e segredo guardados no app." if both else "guardada no app."
        else:
            what = f"vem {_place(origins, self.fields)}."
        text = prefix + what
        text = text[0].upper() + text[1:]
        return (f"{MASK}  {text}" if origins == {"app"} else text), "ok"

    # -- ações --------------------------------------------------------------
    def edit(self) -> None:
        if self.inputs:
            self.inputs[0].setFocus()
            return
        self.message.clear()
        for field in self.fields:
            entry = PasswordField() if field.secret else QLineEdit()
            entry.setPlaceholderText(
                "Cole a chave" if len(self.fields) == 1 else f"Cole o {field.label}"
            )
            entry.setAccessibleName(f"{entry.placeholderText()}: {self.title}")
            entry.returnPressed.connect(self.save)
            entry.installEventFilter(self)
            self.inputs.append(entry)
            self._editor_body.addWidget(entry)
        self.save_button = button("Salvar", "primary")
        self.save_button.setAccessibleName(f"Salvar: {self.title}")
        self.save_button.clicked.connect(self.save)
        cancel = button("Cancelar")
        cancel.setAccessibleName(f"Cancelar: {self.title}")
        cancel.clicked.connect(self.close_editor)
        self._actions = QWidget()
        self._actions.setLayout(row(self.save_button, cancel))
        self._actions.layout().setContentsMargins(0, 0, 0, 0)
        self._editor_body.addWidget(self._actions)
        self.editor.show()
        self.inputs[0].setFocus()

    def eventFilter(self, watched, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() == Qt.Key.Key_Escape
        ):
            self.close_editor()
            return True
        return super().eventFilter(watched, event)

    def close_editor(self) -> None:
        """Esvazia e desfaz os campos: nada digitado fica na memória da tela."""
        if not self.inputs:
            return
        for entry in self.inputs:
            entry.setText("")
            entry.deleteLater()
        self.inputs = []
        self._actions.deleteLater()
        self.editor.hide()
        self.edit_button.setFocus()

    def save(self) -> None:
        try:
            values = {
                field.id: clean_value(entry.text())
                for field, entry in zip(self.fields, self.inputs, strict=True)
            }
        except InvalidValueError as error:
            self.say(str(error), "warn")
            return
        if self.stored and not dialogs.confirm(
            self,
            f"Trocar: {self.title}",
            "O valor guardado será substituído e não poderá ser recuperado.",
            "Trocar",
        ):
            return
        if self._attempt(lambda: self._store(values)):
            self.close_editor()
            self.say("Guardada, cifrada neste computador.", "ok")
            self.changed.emit()

    def _store(self, values: dict[str, str]) -> None:
        self.app.settings.set_secrets(values)

    def delete(self) -> None:
        if not dialogs.confirm(
            self,
            f"Apagar: {self.title}",
            "O valor guardado no app será apagado e não poderá ser recuperado.",
            "Apagar",
        ):
            return
        if self._attempt(self._remove):
            self.close_editor()
            self.say("Apagada do app.", "ok")
            self.edit_button.setFocus()  # o botão que tinha o foco some
            self.changed.emit()

    def _remove(self) -> None:
        for field in self.fields:
            self.app.settings.set_secret(field.id, None)

    def copy(self, id: str) -> None:
        if value := self.app.settings.get_secret(id):
            self._copy(value)
            self.say(
                f"Copiado. Sai da área de transferência em {COPY_SECONDS} segundos e não entra no "
                "histórico do Windows.",
                "ok",
            )
        else:
            self.say("O valor guardado não pôde ser lido.", "error")

    def _attempt(self, action: Callable[[], None]) -> bool:
        try:
            action()
        except CredentialError as error:
            self.say(str(error), "error")
            return False
        return True

    def say(self, text: str, level: str) -> None:
        self.message.show_message(text, level)
        announce(self, text)


def _place(origins: set[str], fields: Sequence[Field]) -> str:
    names = " e ".join(_SERVICES[field.id].env for field in fields if field.id in _SERVICES)
    return f"do ambiente ({names})" if "ambiente" in origins else f"do arquivo .env ({names})"


# -- importação do .env ---------------------------------------------------------
@dataclass(frozen=True)
class Found:
    """O que um .env oferece para um serviço. Os valores ficam fora do repr."""

    names: tuple[str, ...]
    title: str
    values: dict[str, str]

    def __repr__(self) -> str:
        return f"Found({', '.join(self.names)})"


def read_env(files: Sequence[Path]) -> tuple[list[Found], list[str]]:
    """Chaves conhecidas, do arquivo que vale mais para o que vale menos, e o que foi recusado."""
    from dotenv import dotenv_values

    known = {service.env: service.id for service in SERVICES if service.env} | _ALIASES
    values: dict[str, tuple[str, str]] = {}
    refused: list[str] = []
    for file in files:
        try:
            content = dotenv_values(file, interpolate=False, encoding="utf-8-sig")
        except (OSError, ValueError):
            refused.append("Um dos arquivos .env não pôde ser lido.")
            continue
        content = {name.upper(): value for name, value in content.items()}
        for name, id in known.items():
            if id in values or not (content.get(name) or "").strip():
                continue
            try:
                values[id] = (name, clean_value(content[name]))
            except InvalidValueError as error:
                refused.append(f"{name}: {error}")
    result = []
    for service in SERVICES:
        group = _CLIENT if service.id in _CLIENT else (service.id,)
        ids = [id for id in group if id in values]
        if ids and ids[0] == service.id:
            title = "Cliente do Google" if group is _CLIENT else service.name
            names = tuple(values[id][0] for id in ids)
            result.append(Found(names, title, {id: values[id][1] for id in ids}))
    return result, refused


class ImportDialog(QDialog):
    def __init__(self, app: AppServices, found: list[Found], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Importar do .env")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(subtitle("O que guardar no app?"))
        layout.addWidget(
            muted("Os valores são copiados para o arquivo cifrado. O .env não é alterado.")
        )
        self.choices: list[tuple[QCheckBox, Found]] = []
        for item in found:
            current = {id: app.settings.get_secret(id) for id in item.values}
            new = not any(current.values())
            same = current == item.values
            note = (
                "nova" if new else "igual à guardada" if same else "marque para trocar a guardada"
            )
            box = QCheckBox(f"{item.title}: {note}\n{' e '.join(item.names)}")
            box.setChecked(new)
            box.setEnabled(not same)
            box.toggled.connect(self._update)
            self.choices.append((box, item))
            layout.addWidget(box)
        self.accept_button = button("Importar", "primary")
        self.accept_button.clicked.connect(self.accept)
        cancel = button("Cancelar")
        cancel.clicked.connect(self.reject)
        layout.addLayout(row(self.accept_button, cancel))
        self._update()

    def _update(self) -> None:
        self.accept_button.setEnabled(any(box.isChecked() for box, _ in self.choices))

    def chosen(self) -> dict[str, str]:
        return {
            id: value
            for box, item in self.choices
            if box.isChecked()
            for id, value in item.values.items()
        }

    def ask(self) -> dict[str, str]:
        return self.chosen() if self.exec() == QDialog.DialogCode.Accepted else {}


# -- cartão -----------------------------------------------------------------------
class CredentialsCard(Card):
    changed = Signal()

    def __init__(self, app: AppServices, parent: QWidget | None = None, clipboard=None) -> None:
        super().__init__("Chaves e tokens", parent)
        self.app = app
        self.body.addWidget(
            muted(
                "Ficam cifradas neste computador e não entram no backup. Em outro computador, "
                "digite de novo. Nada é enviado sem uma ação sua."
            )
        )
        self.problem = StatusLabel()
        self.body.addWidget(self.problem)
        self.start_over_button = button("Começar um arquivo novo")
        self.start_over_button.clicked.connect(self.start_over)
        self.body.addWidget(self.start_over_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.clipboard = SecretClipboard(COPY_SECONDS, self, clipboard)
        self.clipboard.cleared.connect(self._cleared)

        self.rows: dict[str, CredentialRow] = {}
        self._add_row("deepseek_api_key", "Usada pelas ferramentas de IA.")
        self.test_button = button("Testar chave (envia uma mensagem curta)")
        self.test_button.clicked.connect(self.test_key)
        self.test_result = StatusLabel()
        self.body.addLayout(row(self.test_button))
        self.body.addWidget(self.test_result)
        for id in ("openai_api_key", "anthropic_api_key", "gemini_api_key", "openrouter_api_key"):
            self._add_row(id, _UNUSED)
        self._add(
            "google_client",
            "Cliente do Google",
            "Usado pelo backup no Google Drive. O ID e o segredo são trocados juntos.",
            (Field(_CLIENT[0], "ID", secret=False), Field(_CLIENT[1], "segredo")),
        )

        self._others = QVBoxLayout()
        self._others.setSpacing(10)
        self.body.addLayout(self._others)
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText("Nome da chave (ex.: Mistral)")
        self.new_name.setAccessibleName("Nome da outra chave")
        self.new_name.setMaxLength(80)
        self.new_value = PasswordField()
        self.new_value.setPlaceholderText("Cole a chave")
        self.new_value.setAccessibleName("Valor da outra chave")
        self.new_value.returnPressed.connect(self.add_other)
        self.add_button = button("Guardar outra chave")
        self.add_button.clicked.connect(self.add_other)
        title = muted("Outra")
        title.setProperty("role", "")
        font = title.font()
        font.setBold(True)
        title.setFont(font)
        for widget in (title, muted(_UNUSED), self.new_name, self.new_value):
            self.body.addWidget(widget)
        self.import_button = button("Importar do .env")
        self.import_button.clicked.connect(self.import_env)
        self.body.addLayout(row(self.add_button, self.import_button))
        self.message = StatusLabel()
        self.body.addWidget(self.message)
        self.automatic = muted("")
        self.body.addWidget(self.automatic)
        self.refresh()

    def _add_row(self, id: str, hint: str) -> None:
        self._add(id, _SERVICES[id].name, hint, (Field(id, "valor"),))

    def _add(self, key: str, title: str, hint: str, fields: Sequence[Field]) -> None:
        self.rows[key] = self._row(CredentialRow, title, hint, fields)
        self.body.addWidget(self.rows[key])

    def _row(self, kind, title: str, hint: str, fields: Sequence[Field]) -> CredentialRow:
        result = kind(self.app, self.clipboard.copy, title, hint, fields)
        result.changed.connect(self._changed)
        return result

    def _changed(self) -> None:
        self.refresh()
        self.changed.emit()

    # -- estado -------------------------------------------------------------
    def refresh(self) -> None:
        store = self.app.credentials
        try:
            items = {item.id: item for item in store.items()}
            problem = ""
        except CredentialError as error:
            items, problem = {}, str(error)
        replaceable = store.replaceable
        if replaceable and not problem:
            problem = "Nenhuma chave guardada pode ser lida neste computador. Nada foi apagado."
        if problem and replaceable:
            problem += " Você pode começar um arquivo novo: o atual fica guardado com outro nome."
        self.problem.show_message(problem, "error")
        self.start_over_button.setVisible(replaceable)
        usable = not problem or bool(items)
        self._sync_others([item for item in items.values() if item.service == OTHER])
        for widget in self.rows.values():
            widget.refresh(items, usable)
        for widget in (self.add_button, self.new_name, self.new_value, self.import_button):
            widget.setEnabled(usable)
        account = "conectada" if self.app.settings.get_secret("google_token") else "desconectada"
        password = "definida" if self.app.settings.get_secret("backup_key") else "não definida"
        self.automatic.setText(
            f"O app também guarda aqui a conta Google ({account}) e a senha de recuperação do "
            f"backup ({password}). As duas se mudam no cartão Backup, abaixo."
        )

    def _sync_others(self, items: list[Credential]) -> None:
        current = {item.id for item in items}
        for id in [key for key in self.rows if key.startswith(OTHER) and key not in current]:
            old = self.rows.pop(id)
            self._others.removeWidget(old)
            old.hide()
            old.deleteLater()
        for item in items:
            if item.id not in self.rows:
                title = item.label or "Outra (nome ilegível)"
                fields = (Field(item.id, "valor"),)
                self.rows[item.id] = self._row(_OtherRow, title, _UNUSED, fields)
                self._others.addWidget(self.rows[item.id])

    def say(self, text: str, level: str = "") -> None:
        self.message.show_message(text, level)
        announce(self, text)

    def _cleared(self) -> None:
        text = "A chave copiada já saiu da área de transferência."
        for item in self.rows.values():
            if item.message.text().startswith("Copiado."):
                item.message.show_message(text)

    # -- ações --------------------------------------------------------------
    def add_other(self) -> None:
        name = self.new_name.text().strip()
        if not name:
            self.say("Dê um nome à chave.", "warn")
            self.new_name.setFocus()
            return
        try:
            self.app.credentials.add_other(name, clean_value(self.new_value.text()))
        except InvalidValueError as error:
            self.say(str(error), "warn")
            self.new_value.setFocus()
            return
        except CredentialError as error:
            self.say(str(error), "error")
            return
        self.new_name.setText("")
        self.new_value.wipe()
        self.say(f"“{name}” guardada, cifrada neste computador.", "ok")
        self._changed()

    def start_over(self) -> None:
        if not dialogs.confirm(
            self,
            "Começar um arquivo novo",
            "O arquivo atual de chaves e tokens será guardado com outro nome, na mesma pasta, e o "
            "app começa um vazio. Depois, digite as chaves de novo, conecte a conta Google e "
            "defina a senha de recuperação do backup.",
            "Começar",
        ):
            return
        try:
            kept = self.app.credentials.start_over()
        except CredentialError as error:
            self.say(str(error), "error")
            return
        self.say(f"Arquivo novo criado. O anterior está guardado como {kept.name}.", "ok")
        self._changed()

    def import_env(self) -> None:
        found, refused = read_env(self.app.env_files)
        notes = (" " + " ".join(refused)) if refused else ""
        if not found:
            self.say(f"Nenhuma chave conhecida foi achada em um arquivo .env.{notes}", "warn")
            return
        values = ImportDialog(self.app, found, self).ask()
        if not values:
            self.say(f"Nada foi importado.{notes}")
            return
        try:
            self.app.settings.set_secrets(values)
        except CredentialError as error:
            self.say(str(error), "error")
            return
        self.say(
            f"Importado: {len(values)} valor(es). O .env continua no lugar. Se não precisar mais "
            f"dele, apague-o você mesmo.{notes}",
            "ok",
        )
        self._changed()

    def test_key(self) -> None:
        self.test_button.setEnabled(False)
        self.test_result.show_message("Testando…", "busy")

        async def ping():
            return await self.app.deepseek.chat(
                [{"role": "user", "content": "Responda apenas: ok"}],
                reasoning_effort="none",
                max_tokens=5,
            )

        def show(text: str, level: str) -> None:
            self.test_button.setEnabled(True)
            self.test_result.show_message(text, level)
            announce(self, text)

        self.app.run_async(
            ping(),
            lambda result: show(f"Funcionando (modelo {result.model}).", "ok"),
            lambda error: show(str(error), "error"),
        )

    def shutdown(self) -> None:
        """Nada digitado nem copiado sobra depois que o app fecha."""
        self.clipboard.clear_now()
        self.new_value.wipe()
        for item in self.rows.values():
            item.close_editor()


class _OtherRow(CredentialRow):
    """Chave de nome livre: só existe no armazém, sem ambiente nem .env."""

    def _store(self, values: dict[str, str]) -> None:
        for id, value in values.items():
            self.app.credentials.put(id, value)

    def _remove(self) -> None:
        for field in self.fields:
            self.app.credentials.delete(field.id)
