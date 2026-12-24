"""Google Drive via OAuth de app instalado, só com o escopo drive.file.

O app enxerga apenas o que ele mesmo criou: a pasta "Featherbox Backup" e um único zip dentro
dela, atualizado sempre pelo mesmo ID (o Drive guarda as revisões anteriores por um tempo).
As bibliotecas do Google são importadas só quando o backup é usado.
"""

from __future__ import annotations

import contextlib
import io
import json
from collections.abc import Callable
from typing import Any

from loguru import logger

from featherbox.core.context import AppServices
from featherbox.core.credentials import CredentialError

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
FOLDER_NAME = "Featherbox Backup"
FILE_NAME = "featherbox-backup.zip"
FOLDER_MIME = "application/vnd.google-apps.folder"
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
REVOKE_URI = "https://oauth2.googleapis.com/revoke"
HTTP_TIMEOUT = 30
CONSENT_TIMEOUT = 300

_TOKEN = "google_token"
_FOLDER_ID = "drive.folder_id"
_FILE_ID = "drive.file_id"
MAX_DOWNLOAD = 100 * 1024 * 1024


class DriveError(Exception):
    """Mensagem segura para mostrar ao usuário."""


class NotConnectedError(DriveError):
    pass


class NotConfiguredError(DriveError):
    pass


class UnlinkedBackupError(DriveError):
    """O backup que está no Drive não foi enviado nem restaurado por este computador."""


class GoogleDrive:
    """api_factory permite substituir o cliente real do Drive nos testes."""

    def __init__(
        self,
        services: AppServices,
        api_factory: Callable[[Any], Any] | None = None,
        flow_factory: Callable[[dict, list[str]], Any] | None = None,
    ) -> None:
        self.app = services
        self._api_factory = api_factory or _build_api
        self._flow_factory = flow_factory or _build_flow
        self._downloaded: tuple[str, bytes] | None = None  # (ID, conteúdo) ainda não restaurado

    # -- conta --------------------------------------------------------------
    @property
    def is_configured(self) -> bool:
        return all(self._client())

    def _client(self) -> tuple[str, str]:
        """ID e segredo do cliente, guardados no app ou vindos do ambiente e do .env."""
        return (
            self.app.resolve("google_client_id")[0],
            self.app.resolve("google_client_secret")[0],
        )

    @property
    def is_connected(self) -> bool:
        return self.app.settings.get_secret(_TOKEN) is not None

    def _client_config(self) -> dict:
        client_id, client_secret = self._client()
        if not (client_id and client_secret):
            raise NotConfiguredError(
                "Informe o ID e o segredo do cliente Google em Configurações, em “Chaves e "
                "tokens”, ou defina GOOGLE_CLIENT_ID e GOOGLE_CLIENT_SECRET no .env e reabra o app "
                "(veja docs/BACKUP-GOOGLE.md)."
            )
        return {
            "installed": {
                "client_id": client_id,
                "client_secret": client_secret,
                "auth_uri": AUTH_URI,
                "token_uri": TOKEN_URI,
                "redirect_uris": ["http://localhost"],
            }
        }

    def connect(self) -> None:
        """Abre o navegador para o consentimento (loopback + PKCE). Bloqueante."""
        flow = self._flow_factory(self._client_config(), SCOPES)
        try:
            credentials = flow.run_local_server(
                host="127.0.0.1",
                port=0,
                open_browser=True,
                timeout_seconds=CONSENT_TIMEOUT,
                access_type="offline",
                prompt="consent",
                authorization_prompt_message="",
                success_message="Autorização concluída. Pode fechar esta aba e voltar ao app.",
            )
        except Exception as error:
            # Não registrar a exceção inteira: pode conter o código de autorização.
            logger.warning("Autorização Google não concluída ({})", type(error).__name__)
            raise DriveError("A autorização não foi concluída.") from error
        if not credentials.refresh_token:
            raise DriveError("O Google não devolveu um token de atualização. Tente de novo.")
        granted = getattr(credentials, "granted_scopes", None)
        if granted and not set(SCOPES) <= set(granted):
            raise DriveError("A permissão de acesso aos arquivos do app não foi concedida.")
        try:
            self._store(credentials)
        except CredentialError as error:
            raise DriveError(str(error)) from error

    def disconnect(self, revoke: Callable[[str], None] | None = None) -> None:
        stored = self.app.settings.get_secret(_TOKEN)
        if stored:
            token = json.loads(stored).get("refresh_token")
            if token:
                try:
                    (revoke or _revoke)(token)
                except Exception as error:
                    logger.warning("Não foi possível revogar no Google ({})", type(error).__name__)
        try:
            self.app.settings.set_secret(_TOKEN, None)
        except CredentialError as error:
            raise DriveError(str(error)) from error

    def _store(self, credentials: Any) -> None:
        # O client_secret não entra no token: é lido de novo a cada uso, do app ou do .env.
        data = {"refresh_token": credentials.refresh_token, "token": credentials.token}
        expiry = getattr(credentials, "expiry", None)
        if expiry:
            data["expiry"] = expiry.isoformat()
        self.app.settings.set_secret(_TOKEN, json.dumps(data))

    def _credentials(self) -> Any:
        stored = self.app.settings.get_secret(_TOKEN)
        if not stored:
            raise NotConnectedError("Conecte a conta Google em Configurações.")
        config = self._client_config()["installed"]
        from datetime import datetime

        from google.oauth2.credentials import Credentials

        data = json.loads(stored)
        expiry = data.get("expiry")
        return Credentials(
            token=data.get("token"),
            refresh_token=data["refresh_token"],
            token_uri=TOKEN_URI,
            client_id=config["client_id"],
            client_secret=config["client_secret"],
            scopes=SCOPES,
            expiry=datetime.fromisoformat(expiry) if expiry else None,
        )

    # -- arquivos -----------------------------------------------------------
    def upload(self, data: bytes, only_linked: bool = False) -> str:
        """Atualiza o zip pelo ID conhecido; cria pasta e arquivo apenas na primeira vez.

        only_linked (envio automático): não substitui um zip achado pelo nome, que pode ser o
        backup de outro computador ainda não restaurado aqui.
        """
        return self._call(lambda api: self._upload(api, data, only_linked))

    def download(self) -> bytes:
        return self._call(self._download)

    def mark_restored(self, data: bytes) -> None:
        """Restaurado o conteúdo baixado, este computador passa a atualizar aquele arquivo."""
        if self._downloaded and self._downloaded[1] == data:
            self.app.settings.set_state(_FILE_ID, self._downloaded[0])
            self._downloaded = None

    def _call(self, action: Callable[[Any], Any]) -> Any:
        credentials = self._credentials()
        try:
            api = self._api_factory(credentials)
            result = action(api)
        except DriveError:
            raise
        except Exception as error:
            raise self._translate(error) from error
        if getattr(credentials, "refresh_token", None):
            # O access token renovado é só economia: sem ele, o próximo uso pede outro.
            with contextlib.suppress(CredentialError):
                self._store(credentials)
        return result

    def _translate(self, error: Exception) -> DriveError:
        name = type(error).__name__
        logger.warning("Falha no Google Drive ({}, HTTP {})", name, _status(error))
        if name == "RefreshError" and "invalid_grant" in str(error):
            with contextlib.suppress(CredentialError):
                self.app.settings.set_secret(_TOKEN, None)
            return NotConnectedError(
                "O acesso ao Google expirou ou foi revogado. Conecte a conta novamente."
            )
        if _status(error) == 403:
            return DriveError(
                "O Google recusou o acesso. Verifique se a Drive API está ativada no projeto."
            )
        if _status(error):
            return DriveError(f"O Google Drive retornou erro {_status(error)}.")
        return DriveError("Não foi possível falar com o Google Drive. Verifique a conexão.")

    def _upload(self, api: Any, data: bytes, only_linked: bool) -> str:
        from googleapiclient.http import MediaIoBaseUpload

        def media():
            return MediaIoBaseUpload(io.BytesIO(data), mimetype="application/zip", resumable=False)

        file_id = self._find_file(api)
        if only_linked and file_id and file_id != self.app.settings.get_state(_FILE_ID):
            raise UnlinkedBackupError(
                "Já há um backup no Drive que este computador não enviou nem restaurou, e o "
                "envio automático não o substitui. Restaure-o ou clique em “Fazer backup agora” "
                "para substituí-lo."
            )
        if file_id:
            api.files().update(fileId=file_id, media_body=media(), fields="id").execute()
        else:
            folder_id = self._ensure_folder(api)
            created = (
                api.files()
                .create(
                    body={"name": FILE_NAME, "parents": [folder_id]},
                    media_body=media(),
                    fields="id",
                )
                .execute()
            )
            file_id = created["id"]
        self.app.settings.set_state(_FILE_ID, file_id)
        return file_id

    def _download(self, api: Any) -> bytes:
        file_id = self._find_file(api)
        if not file_id:
            raise DriveError(f'Nenhum backup encontrado na pasta "{FOLDER_NAME}".')
        info = api.files().get(fileId=file_id, fields="size").execute()
        if int(info.get("size", 0)) > MAX_DOWNLOAD:
            raise DriveError("O arquivo de backup é maior do que o esperado.")
        data = api.files().get_media(fileId=file_id).execute()
        self._downloaded = (file_id, data)
        return data

    def _alive(self, api: Any, file_id: str) -> bool:
        try:
            info = api.files().get(fileId=file_id, fields="id,trashed").execute()
        except Exception as error:
            if _status(error) == 404:
                return False
            raise
        return not info.get("trashed")

    def _search(self, api: Any, query: str) -> str | None:
        response = (
            api.files()
            .list(
                q=f"{query} and trashed = false",
                spaces="drive",
                orderBy="modifiedTime desc",
                fields="files(id)",
                pageSize=10,
            )
            .execute()
        )
        files = response.get("files", [])
        return files[0]["id"] if files else None

    def _find_file(self, api: Any) -> str | None:
        known = self.app.settings.get_state(_FILE_ID)
        if known and self._alive(api, known):
            return known
        # Computador novo ou arquivo apagado: procura entre os arquivos criados pelo app.
        return self._search(api, f"name = '{FILE_NAME}'")

    def _ensure_folder(self, api: Any) -> str:
        known = self.app.settings.get_state(_FOLDER_ID)
        if known and self._alive(api, known):
            return known
        folder_id = self._search(api, f"name = '{FOLDER_NAME}' and mimeType = '{FOLDER_MIME}'")
        if not folder_id:
            created = (
                api.files()
                .create(body={"name": FOLDER_NAME, "mimeType": FOLDER_MIME}, fields="id")
                .execute()
            )
            folder_id = created["id"]
        self.app.settings.set_state(_FOLDER_ID, folder_id)
        return folder_id


def _status(error: Exception) -> int | None:
    response = getattr(error, "resp", None)
    status = getattr(response, "status", None)
    return int(status) if status else None


def _build_flow(client_config: dict, scopes: list[str]) -> Any:
    from google_auth_oauthlib.flow import InstalledAppFlow

    return InstalledAppFlow.from_client_config(
        client_config, scopes, autogenerate_code_verifier=True
    )


def _build_api(credentials: Any) -> Any:
    import httplib2
    from google_auth_httplib2 import AuthorizedHttp
    from googleapiclient.discovery import build

    http = AuthorizedHttp(credentials, http=httplib2.Http(timeout=HTTP_TIMEOUT))
    return build("drive", "v3", http=http, cache_discovery=False, static_discovery=True)


def _revoke(token: str) -> None:
    import httpx

    httpx.post(REVOKE_URI, data={"token": token}, timeout=10).raise_for_status()
