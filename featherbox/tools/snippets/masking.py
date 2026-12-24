"""Acha senhas passadas a comandos conhecidos, para trocá-las por marcadores no texto enviado à IA.

Só lê o texto: não executa nada e não muda o comando. Completa ``featherbox_kit.sensitive``, que
conhece formatos de segredo, com a posição da senha em cada comando (``mysql -pSENHA``). Na dúvida
em uma opção que recebe senha, mascara. Variável no lugar do valor não é segredo e fica visível.

Não é uma garantia: comando ou opção fora destas listas passa. A prévia do envio existe para isso.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from featherbox_kit.outgoing import Span, personal_spans
from featherbox_kit.sensitive import merge_spans, secret_spans

Found = tuple[int, int, str]  # início, fim e o que é, para mostrar à pessoa

_MAX_DEPTH = 3  # terminal dentro de terminal: cmd /c "bash -c '...'"
_QUOTES = {'"', "'"}
_MIN_REPEAT = 4  # um valor menor que isto não é procurado no resto do texto


# -- palavras com a posição de cada letra ----------------------------------------
@dataclass
class _Word:
    text: str
    at: list[tuple[int, int]]  # início e fim, no texto original, de cada caractere
    literal: bool = False  # aspas simples do PowerShell: "$x" ali não é variável
    mark: bool = False  # separador: | & ; ( ) ou fim de linha

    def span(self, start: int, end: int | None = None) -> tuple[int, int]:
        end = len(self.text) if end is None else end
        return self.at[start][0], self.at[end - 1][1]


def _words(
    text: str, at: list[tuple[int, int]], powershell: bool, nested: bool = False
) -> list[_Word]:
    escape = "`" if powershell else "^"
    # No cmd, ";" faz parte da palavra; dentro de aspas o texto costuma ser de outro terminal.
    marks = "|&;()" if powershell else "|&;" if nested else "|&"
    words: list[_Word] = []
    word: _Word | None = None
    quote = ""
    i, size = 0, len(text)
    while i < size:
        char, step = text[i], 1
        if char in (escape, "\\") and text[i + 1 : i + 2] == "\n":
            i += 2  # continuação de linha
            continue
        if (
            powershell
            and not quote
            and char == ","
            and {text[i - 1 : i], text[i + 1 : i + 2]} & _QUOTES
        ):
            word = None  # 'a','b' são dois valores; em a,b sem aspas a vírgula fica
            i += 1
            continue
        plain = False  # caractere comum, mesmo que pareça separador
        if quote:
            if char == quote and (not powershell or text[i + 1 : i + 2] != quote):
                quote, i = "", i + 1
                continue
            if char == quote or (char == "`" and powershell and quote == '"' and i + 1 < size):
                char, step = text[i + 1], 2
            elif char == "\\" and not powershell and text[i + 1 : i + 2] == '"':
                char, step = '"', 2
            elif char == "\n" and not powershell:
                quote = ""  # no cmd, a aspa não passa da linha
            plain = bool(quote)
        elif char == escape and i + 1 < size:
            char, step, plain = text[i + 1], 2, True
        elif char == "\\" and text[i + 1 : i + 2] == '"':
            char, step, plain = '"', 2, True
        elif char == '"' or (char == "'" and powershell):
            quote = char
            word = word or _Word("", [])
            if word not in words[-1:]:
                words.append(word)
            word.literal = word.literal or char == "'"
            i += 1
            continue
        if not plain and (char.isspace() or char in marks):
            word = None
            if char == "\n" or not char.isspace():
                words.append(_Word(char, [(at[i][0], at[i][1])], mark=True))
        else:
            if word is None:
                word = _Word("", [])
                words.append(word)
            word.text += char
            word.at.append((at[i][0], at[i + step - 1][1]))
        i += step
    return words


# -- nomes que indicam senha -----------------------------------------------------
_SECRET = "password|passwd|passphrase|senha|segredo|secret|token|credential|credentials|pwd|pass|pw"
_SECRET_KEY = "(?:api|access|private|secret|account|encryption|shared|auth|master)_?key"
_PART = re.compile(rf"(?:{_SECRET}|apikey)\d*")
_ENDS = re.compile(
    rf"(?:password|passwd|passphrase|senha|segredo|secret|token|storepass|keypass|pwd|{_SECRET_KEY})\d*$"
)
_KEY = re.compile(rf"(?:^|_){_SECRET_KEY}(?:_|\d*$)")
# "SENHA_ARQUIVO", "token-file": o valor diz onde ou como, e não qual é a senha.
_ABOUT = set(
    "file arquivo path caminho url uri dir length len policy expires expiry min max type count "
    "limit ttl timeout name nome id endpoint prompt change authentication stdin required req "
    "never store provider hint".split()
)
_WITHOUT = {"no", "without", "with", "sem", "ask", "bypass", "show", "use"}


def _parts(name: str) -> list[str]:
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name.strip("-/${}:"))
    return [part for part in re.split(r"[\W_]+", name.lower()) if part]


def _names_secret(name: str, *, option: bool = False) -> bool:
    parts = _parts(name)
    if not parts or parts[-1] in _ABOUT or parts == ["pwd"] and not option:
        return False
    if option:  # "--password" recebe valor; "--no-password" e "--with-token", não
        return parts[0] not in _WITHOUT and (
            bool(_PART.fullmatch(parts[-1])) or bool(_ENDS.search("_".join(parts)))
        )
    joined = "_".join(parts)
    return (
        any(_PART.fullmatch(part) for part in parts)
        or bool(_ENDS.search(joined))
        or bool(_KEY.search(joined))
    )


# -- valores ---------------------------------------------------------------------
_CMD_VARIABLE = re.compile(r"%~?\w+(?::[^%]*)?%|%~?[*\d]|![\w]+!|%%~?\w")
_PS_VARIABLE = re.compile(r"\$(?:\{[^}]*\}|(?:\w+:)?\w+(?:\.\w+|\[[^\]]*\])*|\(.*\)?)?", re.DOTALL)
_BLANK = re.compile(r"[*•.]+|<[^<>]*>|\{\{.*\}\}|null|none|true|false|@", re.IGNORECASE)


def _is_secret(value: str, powershell: bool, literal: bool = False) -> bool:
    if not value or _BLANK.fullmatch(value):
        return False
    if powershell:
        return literal or not _PS_VARIABLE.fullmatch(value)
    return not _CMD_VARIABLE.fullmatch(value)


# -- comandos --------------------------------------------------------------------
_CURL_TAKES = "ouUHbdXAeFTxmwcCKrtyYzPQDE"  # opções de uma letra do curl que recebem valor
_PS_WEB = {
    *("-uri", "-headers", "-body", "-method", "-outfile", "-usebasicparsing", "-useragent"),
    *("-infile", "-contenttype", "-websession", "-sessionvariable", "-timeoutsec", "-credential"),
}
_HEADER = re.compile(
    r"(?i)(?<![\w-])(?:(?:proxy-)?authorization|(?:set-)?cookie|[\w-]*(?:token|api-?key|secret))"
    r"[\"']?[ \t]*[:=][ \t]*[\"']?(?:(?:basic|bearer|token|digest|negotiate|apikey)[ \t]+)?"
    r"(?P<value>[^\r\n\"'`\\]+)"
)
# Opção de uma letra, ou de nome próprio, que recebe a senha junto ou na palavra seguinte.
_MYSQL = {name: ("-p",) for name in ("mysql", "mysqldump", "mysqladmin", "mysqlimport")}
_OPTIONS: dict[str, tuple[str, ...]] = {
    **_MYSQL,
    **{name: ("-p",) for name in ("mysqlshow", "mysqlcheck", "mariadb", "mariadb-dump")},
    **{name: ("-p",) for name in ("mongo", "mongosh", "mongodump", "mongorestore", "sshpass")},
    **{name: ("-p",) for name in ("psexec", "psexec64", "certutil", "winrs", "az")},
    **{name: ("-P",) for name in ("sqlcmd", "bcp", "osql", "isql", "zip", "unzip")},
    **{name: ("-pw",) for name in ("plink", "pscp", "psftp", "putty")},
    **{name: ("-a", "--pass") for name in ("redis-cli", "valkey-cli")},
    "smbclient": ("-U",),
    "openssl": ("-pass", "-passin", "-passout", "-k"),
    "signtool": ("/p",),
    "schtasks": ("/rp", "/p"),
    "tasklist": ("/p",),
    "taskkill": ("/p",),
    "systeminfo": ("/p",),
    "cmdkey": ("/pass", "-pass"),
    "setx": ("/p",),
}
_ONLY_JOINED = {  # sem valor junto, a opção pergunta a senha
    **{name: ("-hp", "-p") for name in ("7z", "7za", "7zz", "7zr", "7zg", "rar", "unrar")},
    "winrar": ("-hp", "-p"),
}
_LOGIN = {"docker", "podman", "nerdctl", "helm", "oras", "buildah", "skopeo", "crane"}
_CONFIG = {"npm", "yarn", "pnpm", "aws", "git", "gh", "gcloud", "poetry", "pip", "dotnet"}
_READS_PASSWORD = {"runas", "su", "passwd", "chpasswd", "net", "plink", "kinit", "cryptsetup"}
_TOOLS = {
    *_OPTIONS,
    *_ONLY_JOINED,
    *_LOGIN,
    *_CONFIG,
    *_READS_PASSWORD,
    *("netsh", "sqlplus", "sqlldr", "expdp", "impdp"),
    *("curl", "wget", "net1", "set", "setx", "sudo", "convertto-securestring"),
    *("set-item", "new-item", "set-content", "echo", "write-output", "printf"),
}
_SETX_TAKES = {"/s", "/u", "/p", "-s", "-u", "-p"}
_SAYS = {"echo", "write-output", "printf"}


def _tool(word: _Word) -> str:
    name = re.split(r"[\\/]", word.text.lstrip("@(").lower())[-1]
    name = re.sub(r"\.(?:exe|cmd|bat|com)$", "", name)
    return name if name in _TOOLS else ""


class _Scan:
    def __init__(self, words: list[_Word], powershell: bool, tool: str = "") -> None:
        self.words = words
        self.powershell = powershell
        self.outer = tool  # o programa a que estas opções pertencem: -ArgumentList "-u root ..."
        self.tools: list[str] = []  # o de cada palavra
        self.found: list[Found] = []

    def add(self, word: _Word, start: int, kind: str, end: int | None = None) -> bool:
        value = word.text[start:end]
        if not _is_secret(value, self.powershell, word.literal):
            return False
        self.found.append((*word.span(start, end), kind))
        return True

    def value(self, index: int) -> _Word | None:
        """A palavra seguinte, se puder ser o valor de uma opção."""
        word = self.words[index + 1] if index + 1 < len(self.words) else None
        return None if word is None or word.mark or not word.text else word

    def next_value(self, index: int, kind: str) -> None:
        word = self.value(index)
        if word is not None and not re.match(r"--?[A-Za-z]|/[A-Za-z]+(?::|$)", word.text):
            self.add(word, 0, kind)

    def after(self, index: int) -> list[_Word]:
        """O resto do comando que começa em ``index``."""
        rest = []
        for word in self.words[index + 1 :]:
            if word.mark:
                break
            rest.append(word)
        return rest

    def run(self) -> list[Found]:
        tool, start = self.outer, -1
        for index, word in enumerate(self.words):
            self.tools.append(tool)
            if word.mark:
                glued = word.text == "&" and self._glued(index)
                if not glued:  # "a=1&b=2" sem aspas ainda é o mesmo endereço
                    tool = ""
                continue
            name = _tool(word)
            if name == "set" and tool:  # "netsh ... set", "git config set"
                name = ""
            if name and not (tool in _SAYS or tool in ("set", "setx") or tool == name):
                tool, start = name, index
                self._command(tool, index)
                continue
            self._assignment(word, index)
            self._option(tool, word, index, start)
        return self.found

    def _glued(self, index: int) -> bool:
        if not 0 < index < len(self.words) - 1:
            return False
        before, mark, after = self.words[index - 1 : index + 2]
        if before.mark or after.mark or not before.at or not after.at:
            return False
        return before.at[-1][1] == mark.at[0][0] and mark.at[0][1] == after.at[0][0]

    # -- opções ------------------------------------------------------------------
    def _option(self, tool: str, word: _Word, index: int, start: int) -> None:
        text = word.text
        if tool in ("curl", "wget") and self._web(tool, text, word, index):
            return
        kind = f"senha em opção do {tool}" if tool else "senha em opção de comando"
        options = _OPTIONS.get(tool, ())
        if tool in _LOGIN and any(w.text == "login" for w in self.words[start + 1 : index]):
            options = ("-p",)
        if tool == "netsh" and re.match(r"key(?:material)?=", text, re.IGNORECASE):
            self.add(word, text.index("=") + 1, kind)
            return
        if options == ("-p",) and tool.startswith(("mysql", "mariadb")):
            text = re.sub(r"^-[vsBNtfCAr]+(?=p)", "-", text)  # "-vpSENHA"
        cut = len(word.text) - len(text)
        for option in options:
            same = text[: len(option)]
            if same == option or (option[0] == "/" and same.lower() == option):
                rest = text[len(option) :]
                if not rest:
                    self.next_value(index, kind)
                    return
                skip = 1 if rest[0] in ":=" else 0
                if len(option) == 2 or skip:  # "-pSENHA" ou "/pass:SENHA"
                    if tool in ("mysql", "az") and rest.lower().startswith("ort"):
                        return
                    self.add(word, cut + len(option) + skip, kind)
                    return
        for option in _ONLY_JOINED.get(tool, ()):
            if text.startswith(option):
                if text[len(option) :] != "-":
                    self.add(word, len(option), kind)
                return
        named = re.match(r"(--?|/)([A-Za-z][\w.-]*)(?:([:=])|$)", text)
        if named and _names_secret(named[2], option=True):
            if named[3]:
                self.add(word, named.end(), kind)
            else:
                self.next_value(index, kind)

    def _web(self, tool: str, text: str, word: _Word, index: int) -> bool:
        kind = f"senha em opção do {tool}"
        long = re.match(
            r"--(?:proxy-|http-|ftp-)?(?:user|pass|cookie|cert|oauth2-bearer)(=|$)", text
        )
        if long:
            target, start = (word, long.end()) if long[1] else (self.value(index), 0)
            option = text[: long.start(1)]
            self._account(
                target, start, kind, cookie=option == "--cookie", file=option.endswith("cert")
            )
            return True
        if tool != "curl" or text.lower() in _PS_WEB or not re.match(r"-[A-Za-z#]", text):
            return False
        for position, letter in enumerate(text[1:], 1):
            if letter not in _CURL_TAKES:
                if not letter.isalnum() and letter != "#":
                    break
                continue
            if letter in "uUbE":
                joined = len(text) > position + 1
                target, start = (word, position + 1) if joined else (self.value(index), 0)
                self._account(target, start, kind, cookie=letter == "b", file=letter == "E")
            return True
        return False

    def _account(
        self, word: _Word | None, start: int, kind: str, *, cookie: bool = False, file: bool = False
    ) -> None:
        """ "usuário:senha". O usuário vai junto, porque às vezes é ele o token."""
        if word is None:
            return
        text = word.text[start:]
        if cookie:
            if "=" in text:  # sem "=", é um arquivo de cookies
                self.add(word, start, "cookie")
            return
        user, colon, password = text.partition(":")
        if file:  # certificado[:senha]; "C:\..." não é senha
            found = re.search(r"(?<!^[A-Za-z]):(?![\\/])", text)
            if found:
                self.add(word, start + found.end(), kind)
            return
        if colon and password and not _is_secret(password, self.powershell, word.literal):
            return
        if not colon and not _is_secret(user, self.powershell, word.literal):
            return
        self.add(word, start, kind)

    # -- atribuições ---------------------------------------------------------------
    def _assignment(self, word: _Word, index: int) -> None:
        text, kind = word.text, "senha em variável ou parâmetro"
        for match in re.finditer(r"(?<![\w.$:{}-])[\w.$:{}/-]{1,80}=", text):
            name = match[0][:-1].rpartition(":")[2] if ":" in match[0] else match[0][:-1]
            if text[match.end() :].startswith(("=", "~")) or not _names_secret(name):
                continue
            rest = text[match.end() :]
            if not rest:
                self.next_value(index, kind)
                return
            if match.start() == 0:
                self.add(word, match.end(), kind)
                return
            stop = re.search(r"[;&\s\"']", rest)
            self.add(word, match.end(), kind, match.end() + stop.start() if stop else None)
        following = self.value(index)
        if following is not None and following.text[0] == "=" and _names_secret(text):
            if not re.fullmatch(r"\$?\{?[\w:.]+\}?", text) or following.text[:2] == "==":
                return
            if len(following.text) > 1:
                self.add(following, 1, kind)
            else:
                self.next_value(index + 1, kind)

    # -- comandos em que a posição diz o que é ---------------------------------------
    def _command(self, tool: str, index: int) -> None:
        rest = self.after(index)
        texts = [word.text for word in rest]
        kind = f"senha em comando {tool}"
        if tool in ("net", "net1") and texts:
            values = [word for word in rest[1:] if not word.text.startswith("/")]
            if texts[0].lower() == "use":
                place = re.compile(r"[A-Za-z]:|\*|\\\\.*|https?://.*|lpt\d:?", re.IGNORECASE)
                for word in values:
                    if not place.fullmatch(word.text):
                        self.add(word, 0, "senha em comando net use")
            elif texts[0].lower() in ("user", "users"):
                for word in values[1:]:
                    self.add(word, 0, "senha em comando net user")
        elif tool == "convertto-securestring":
            for word in rest:
                if word.literal or not re.match(r"-[A-Za-z]+$", word.text):
                    self.add(word, 0, kind)
        elif tool == "setx":
            values = []
            for before, word in zip(["", *texts], rest, strict=False):
                # /s, /u e /p levam um valor; /m, não
                if not re.match(r"[/-][A-Za-z]$", word.text) and before.lower() not in _SETX_TAKES:
                    values.append(word)
            if len(values) > 1 and _names_secret(values[0].text):
                self.add(values[1], 0, "senha em variável ou parâmetro")
        elif tool == "set" and not self.powershell and rest:
            self._set(rest)
        elif tool in ("set-item", "new-item", "set-content"):
            names = [n for n, text in enumerate(texts) if text.lower().startswith("env:")]
            if names and _names_secret(texts[names[0]][4:]):
                for word in rest[names[0] + 1 :]:
                    if not re.match(r"-[A-Za-z]+$", word.text):
                        self.add(word, 0, "senha em variável ou parâmetro")
        elif tool in ("sqlplus", "sqlldr", "expdp", "impdp"):
            for word in rest:  # usuário/senha@banco
                found = re.match(r"(?:userid=)?[\w$]+/(?=.)", word.text)
                if found:
                    stop = word.text.rfind("@")
                    self.add(word, found.end(), kind, stop if stop > found.end() else None)
        elif tool == "mysqladmin" and "password" in texts[:-1]:
            self.add(rest[texts.index("password") + 1], 0, kind)
        elif tool in _CONFIG and {"config", "configure", "set"} & set(texts):
            for name, word in zip(texts, rest[1:], strict=False):
                if name[:1] != "-" and "=" not in name and _names_secret(name.rpartition(":")[2]):
                    self.add(word, 0, kind)
        elif tool in _SAYS and rest:
            self._piped(rest, index + 1 + len(rest))
        self._piped_literal(tool, index)

    def _set(self, rest: list[_Word]) -> None:
        """No cmd, o valor de "set" vai até o fim do comando, com espaços e tudo."""
        name, equal, _ = rest[0].text.partition("=")
        if not equal or not _names_secret(name):
            return
        start = len(name) + 1
        if len(rest) == 1:
            self.add(rest[0], start, "senha em variável ou parâmetro")
            return
        begin = rest[0].at[start][0] if start < len(rest[0].at) else rest[1].at[0][0]
        self.found.append((begin, rest[-1].at[-1][1], "senha em variável ou parâmetro"))

    def _reads_password(self, index: int) -> bool:
        """O que vem depois do "|" recebe a senha pela entrada."""
        rest = self.after(index)
        if not self.words[index : index + 1] or self.words[index].text != "|" or not rest:
            return False
        tool, texts = _tool(rest[0]), [word.text for word in rest]
        if tool == "sudo":
            return "-S" in texts or any(_tool(word) in _READS_PASSWORD for word in rest[1:])
        flags = {"--password-stdin", "--with-token", "--stdin", "--pass-stdin"}
        return (
            tool in _READS_PASSWORD or tool == "convertto-securestring" or bool(flags & set(texts))
        )

    def _piped(self, rest: list[_Word], pipe: int) -> None:
        words = [word for word in rest if not re.fullmatch(r"-[neE]", word.text)]
        if words and self._reads_password(pipe) and words[0].at:
            if len(words) > 1 or len(words[0].text) > 1:  # "echo y |" só responde a pergunta
                self.found.append((words[0].at[0][0], words[-1].at[-1][1], "senha pela entrada"))

    def _piped_literal(self, tool: str, index: int) -> None:
        if index < 2 or not self._reads_password(index - 1):
            return
        word = self.words[index - 2]
        if not word.mark and (index == 2 or self.words[index - 3].mark):
            self.add(word, 0, "senha pela entrada")


# -- formatos que valem em qualquer lugar -------------------------------------------
_URL = re.compile(r"://(?P<user>[^\s/:@\"'<>]*):(?P<value>[^\s\"'<>|]+)@")
_URL_TOKEN = re.compile(r"://(?P<value>(?=[^\s/:@]*\d)[^\s/:@\"'<>]{16,})@")
_CALL = re.compile(
    r"(?i)(?:SetEnvironmentVariable\(\s*[\"'](?P<name>[^\"']+)[\"']"
    r"|(?:NetworkCredential|PSCredential)(?:\]::new)?[\"']?\s*(?:-ArgumentList\s*)?"
    r"\(?\s*[\"'][^\"'\r\n]*[\"'])\s*,\s*(?P<quote>[\"'])(?P<value>[^\r\n]*?)(?P=quote)"
)
_FIELD = re.compile(r"[\"'](?P<name>[\w.-]{2,60})\\?[\"']\s*:\s*\\?[\"'](?P<value>[^\"'\r\n\\]+)")


def _anywhere(text: str, powershell: bool) -> Iterator[Found]:
    for match in _HEADER.finditer(text):
        value = match["value"].rstrip()
        if match[0].lower().startswith(("authorization", "proxy", "cookie", "set-")) or (
            ":" in match[0] and "-" in match[0]
        ):
            if value and _is_secret(value, powershell):
                start = match.start("value")
                yield start, start + len(value), "cabeçalho de acesso ou cookie"
    for match in _URL.finditer(text):
        if _is_secret(match["value"], powershell) and not re.match(r"\d+/", match["value"]):
            yield *match.span("value"), "senha em URL"
    for match in _URL_TOKEN.finditer(text):
        yield *match.span("value"), "token em URL"
    for match in _CALL.finditer(text):
        if match["name"] is None or _names_secret(match["name"]):
            if _is_secret(match["value"], powershell, match["quote"] == "'"):
                yield *match.span("value"), "senha em variável ou parâmetro"
    for match in _FIELD.finditer(text):
        if _names_secret(match["name"]) and _is_secret(match["value"], powershell):
            yield *match.span("value"), "senha em variável ou parâmetro"


def _in_commands(
    text: str, at: list[tuple[int, int]], powershell: bool, depth: int = 0, tool: str = ""
) -> Iterator[Found]:
    words = _words(text, at, powershell, depth > 0)
    scan = _Scan(words, powershell, tool)
    yield from scan.run()
    if depth >= _MAX_DEPTH:
        return
    for word, owner in zip(words, scan.tools, strict=True):
        if not word.mark and any(char.isspace() for char in word.text):
            # Texto entre aspas pode ser outro comando, de outro terminal. Lê das duas formas.
            for other in (powershell, not powershell):
                inner = owner if word.text.startswith(("-", "/")) else ""
                yield from _in_commands(word.text, word.at, other, depth + 1, inner)


def _repeated(text: str, spans: list[Found]) -> Iterator[Found]:
    for value, kind in {text[start:end]: kind for start, end, kind in spans}.items():
        if len(value) < _MIN_REPEAT:
            continue
        for match in re.finditer(rf"(?<!\w){re.escape(value)}(?!\w)", text):
            yield *match.span(), kind


def command_secrets(shell: str, command: str) -> list[Found]:
    """Só o que as regras desta ferramenta acham, para somar ao que o kit já mascara."""
    powershell = shell == "powershell"
    at = [(index, index + 1) for index in range(len(command))]
    spans = [*_in_commands(command, at, powershell), *_anywhere(command, powershell)]
    spans = [span for span in spans if span[0] < span[1]]
    return merge_spans([*spans, *_repeated(command, spans)])


def all_secrets(shell: str, command: str) -> list[Found]:
    """O que é trocado no envio: os segredos que o kit reconhece e as senhas de comandos."""
    return merge_spans([*secret_spans(command), *command_secrets(shell, command)])


# -- dados pessoais ----------------------------------------------------------------
PERSONAL = {"EMAIL": "e-mail", "CPF": "CPF", "CNPJ": "CNPJ", "TELEFONE": "telefone"}
_AT = re.compile(r"@|\uff20|%40", re.IGNORECASE)
_VARIABLE = re.compile(r"%\w+%|!\w+!")
_PATTERN = re.compile(r"[wsd][+*]", re.IGNORECASE)  # o resto de "\w+@empresa.com"
_CONNECTS = {
    "ssh", "scp", "sftp", "rsync", "mosh", "plink", "pscp", "psftp", "ssh-copy-id",
}  # fmt: skip


def personal_data(shell: str, command: str) -> tuple[list[Span], list[str]]:
    """E-mail, CPF, CNPJ e telefone do comando, e os avisos de onde trocá-los esconde o que ele faz.

    Fica como está o que não é um dado: endereço com variável ("%USERNAME%@..."), parte de uma regex
    e "git@servidor". Há aviso no destino de uma conexão e no número sem pontuação, que pode ser um
    tamanho, um limite ou um identificador.
    """
    spans, warnings = [], []
    for span in personal_spans(command):
        if span.kind not in PERSONAL:
            continue
        value, before = command[span.start : span.end], command[: span.start]
        reason = ""
        if span.kind == "EMAIL":
            user = _AT.split(value)[0]
            if (
                user == "git"
                or not any(char.isalnum() for char in user)
                or _VARIABLE.search(user)
                or (shell == "powershell" and re.search(r"\$(?:\w+:)?$", before))
                or (before.endswith("\\") and _PATTERN.fullmatch(user))
            ):
                continue
            if _is_destination(before, command[span.end :]):
                reason = "que pode ser o destino de uma conexão"
        elif value.isdigit():
            reason = "sem pontuação, que pode ser um tamanho, um limite ou um identificador"
        spans.append(span)
        if reason:
            line = before.count("\n") + 1
            warnings.append(f"linha {line}: {PERSONAL[span.kind]} {reason}")
    return spans, list(dict.fromkeys(warnings))


def _is_destination(before: str, after: str) -> bool:
    if re.search(r"://[^\s/\"']*$", before) or re.match(r":[^\s\"']", after):
        return True
    part = re.split(r"[|;&\n]", before)[-1].split()
    program = re.split(r"[\\/]", part[0].strip("\"'"))[-1].lower() if part else ""
    return program.removesuffix(".exe") in _CONNECTS
