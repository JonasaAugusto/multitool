"""Regras locais de risco: leem o texto de um comando, sem executá-lo. Só biblioteca padrão.

As regras só servem para AUMENTAR o cuidado. Elas são heurística de texto, não um antivírus: há
como escapar delas, e por isso o resultado nunca diz que um comando é seguro. O que não está nas
listas conta como "não avaliado" (``Report.understood`` falso), e quem chama pede confirmação.

O texto é separado em comandos e palavras como o terminal faria (aspas, crase do PowerShell, ^ do
cmd, barra invertida do bash), e só então comparado. Assim ``r""d``, ``d^el`` e ``Re`move-Item``
viram o nome que o terminal de fato chamaria.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

HIGH, MEDIUM = "alto", "medio"
MAX_ALERTS = 12
_MAX_NESTING = 40  # parênteses dentro de parênteses
_MAX_SHELLS = 5  # terminal que chama terminal
_MAX_WRAPPERS = 8  # start start start …
_MAX_COMMANDS = 3_000


@dataclass(frozen=True)
class Alert:
    risk: str  # "medio" | "alto"
    reason: str


@dataclass(frozen=True)
class Report:
    alerts: tuple[Alert, ...]
    understood: bool  # falso: há algo que as regras não conhecem ("não avaliado")


def check(shell: str, command: str) -> tuple[Alert, ...]:
    """Os alertas do comando. Nenhum alerta NÃO quer dizer comando seguro."""
    return inspect(shell, command).alerts


def inspect(shell: str, command: str) -> Report:
    scan = _Scan()
    scan.text(shell, command, 0)
    scan.finish(command)
    ordered = sorted(scan.alerts.items(), key=lambda item: item[1] != HIGH)
    alerts = tuple(Alert(risk, reason) for reason, risk in ordered[:MAX_ALERTS])
    return Report(alerts, scan.understood)


# -- separação em comandos e palavras -----------------------------------------
@dataclass(frozen=True)
class _Word:
    text: str
    dynamic: bool = False  # tem variável ou expressão: o valor só se conhece ao executar
    quoted: bool = False
    block: bool = False  # { … }, já analisado à parte

    @property
    def lower(self) -> str:
        return self.text.lower()


@dataclass
class _Command:
    words: list[_Word] = field(default_factory=list)
    targets: list[_Word] = field(default_factory=list)  # destinos de > e >>
    appends: bool = False  # tem >>, que não apaga o que havia
    previous: _Command | None = None  # de quem recebe dados por |
    loop_set: bool = False  # o conjunto de um "for" do cmd
    expression: bool = False  # lado esquerdo de uma atribuição


_POWERSHELL_LOOKALIKES = str.maketrans(
    {**dict.fromkeys("‘’‚‛", "'"), **dict.fromkeys("“”„", '"'), **dict.fromkeys("–—―", "-")}
)
_BLOCK_KEYWORDS = frozenset(
    "if elseif else foreach for while do until switch try catch finally trap function filter "
    "begin process end default param".split()
)
_CMD_VARIABLE = re.compile(r"%[^%\s]+%|%[~*\da-z]|![^!\s]+!", re.IGNORECASE)


class _Lexer:
    """Uma passada sobre o texto. ``commands`` inclui os que estão dentro de ( ), { } e $( )."""

    def __init__(self, shell: str, text: str) -> None:
        self.shell = shell
        self.powershell, self.cmd = shell == "powershell", shell == "cmd"
        self.bash = not (self.powershell or self.cmd)
        self.source = text.translate(_POWERSHELL_LOOKALIKES) if self.powershell else text
        self.i = 0
        self.commands: list[_Command] = []
        self.nested: list[str] = []  # trechos que o mesmo terminal executa: `…`, for /f ('…')
        self.masked: list[str] = []  # o texto sem o conteúdo das aspas
        self.broken = False  # aspas ou parênteses sem par, ou aninhamento demais
        self._reset()

    def _reset(self) -> None:
        self.buffer: list[str] = []
        self.started = self.dynamic = self.quoted = self.block = False
        self.redirecting = False
        self.current = _Command()

    def _word(self) -> None:
        if self.started:
            text = "".join(self.buffer)
            dynamic = self.dynamic or bool(self.cmd and _CMD_VARIABLE.search(text))
            word = _Word(text, dynamic, self.quoted, self.block)
            (self.current.targets if self.redirecting else self.current.words).append(word)
            self.redirecting = False
        self.buffer = []
        self.started = self.dynamic = self.quoted = self.block = False

    def _finish(self, piped: bool = False) -> None:
        self._word()
        done = self.current
        if done.words or done.targets:
            self.commands.append(done)
            self.current = _Command(previous=done if piped else None)
        elif piped and self.commands:  # "|" no começo da linha seguinte
            self.current = _Command(previous=self.commands[-1])
        self.redirecting = False

    def _put(self, text: str) -> None:
        self.buffer.append(text)
        self.started = True

    def _starts_with(self, text: str) -> bool:
        return self.source.startswith(text, self.i)

    def run(self) -> None:
        while self.i < len(self.source):  # um ")" ou "}" sobrando não encerra a leitura
            self._block("", 0)

    def _group(self, closer: str, depth: int, table: bool = False) -> None:
        """Analisa o que está entre parênteses ou chaves sem perder a palavra em curso."""
        saved = (
            self.buffer,
            (self.started, self.dynamic, self.quoted, self.block),
            self.redirecting,
            self.current,
        )
        self._reset()
        self._block(closer, depth + 1, table)
        self.buffer, flags, self.redirecting, self.current = saved
        self.started, self.dynamic, self.quoted, self.block = flags

    def _block(self, closer: str, depth: int, table: bool = False) -> None:
        source = self.source
        depth_cmd = 0
        while self.i < len(source):
            char = source[self.i]
            following = source[self.i + 1] if self.i + 1 < len(source) else ""
            if char == closer and closer:
                self.i += 1
                self._finish()
                return
            if char == "\n":
                self.i += 1
                self.masked.append("\n")
                self._finish()
            elif char.isspace() or (self.cmd and char in ",;="):
                self.i += 1
                self.masked.append(" ")
                self._word()
            elif self.powershell and self._starts_with("<#"):
                end = source.find("#>", self.i + 2)
                self.broken |= end < 0
                self.i = len(source) if end < 0 else end + 2
                self._word()
            elif char == "#" and not self.cmd and not self.started:
                end = source.find("\n", self.i)
                self.i = len(source) if end < 0 else end
            elif self._escape(char, following):
                pass
            elif char in "\"'" and not (self.cmd and char == "'"):
                self._quotes(char, depth)
            elif self.bash and char == "`":
                end = source.find("`", self.i + 1)
                self.broken |= end < 0
                end = len(source) if end < 0 else end
                self.nested.append(source[self.i + 1 : end])
                self.i = end + 1
                self._put("()")
                self.dynamic = True
            elif char == ";" or char == "|" or char == "&":
                self._separator(char, following)
            elif char in "<>":
                self._redirect(char, following)
            elif char in "(){}" and self._bracket(char, following, depth, depth_cmd):
                if self.cmd:
                    depth_cmd += 1 if char == "(" else -1
            elif char == "=" and self.powershell and self._assignment(table):
                self.i += 1
            else:
                self.i += 1
                self.masked.append(char)
                if char == "$" and not self.cmd:
                    self.dynamic = True
                    if following == "{":
                        end = source.find("}", self.i)
                        end = len(source) - 1 if end < 0 else end
                        self._put(source[self.i : end + 1])
                        self.i = end + 1
                self._put(char)
                self._dot_source(char, following)
        self._finish()
        self.broken |= bool(closer) or depth_cmd != 0

    def _escape(self, char: str, following: str) -> bool:
        mark = "`" if self.powershell else "^" if self.cmd else "\\"
        if char != mark:
            return False
        self.i += 2
        if following == "\n":  # continuação de linha
            if self.cmd and self.i < len(self.source) and self.source[self.i] != "\n":
                self._put(self.source[self.i])
                self.i += 1
            elif self.powershell:
                self._word()
        elif following:
            self._put(following)
            self.masked.append(following)
        return True

    def _dot_source(self, char: str, following: str) -> None:
        """No PowerShell, "." sozinho no começo chama o que vem depois: .'nome', .(…), . $x"""
        first = not self.current.words and self.buffer == ["."]
        if self.powershell and char == "." and first and following in tuple("'\"($&{"):
            self._word()

    def _quotes(self, quote: str, depth: int) -> None:
        source = self.source
        if not self.started:
            self.quoted = True
        self.started = True
        self.masked.append('""')
        here = self.powershell and self.buffer == ["@"] and source[self.i + 1 : self.i + 2] == "\n"
        if here:
            self.buffer = []
            closing = source.find(f"\n{quote}@", self.i)
            end = len(source) if closing < 0 else closing
            self.i += 2
        self.i += not here
        while self.i < len(source):
            char = source[self.i]
            following = source[self.i + 1 : self.i + 2]
            if here:
                if self.i >= end:
                    self.i = end + 3
                    return
            elif char == quote:
                if self.powershell and following == quote:
                    self._put(quote)
                    self.i += 2
                    continue
                self.i += 1
                return
            elif self.cmd and char == "\n":
                return  # no cmd as aspas acabam com a linha
            if quote == '"' and not self.cmd:
                if char == ("`" if self.powershell else "\\") and following:
                    self._put(following)
                    self.i += 2
                    continue
                if char == "$":
                    self.dynamic = True
                    if following == "(":
                        self.i += 2
                        self._nest(")", depth)
                        self._put("()")
                        continue
                if char == "`" and self.bash:
                    close = source.find("`", self.i + 1)
                    close = len(source) if close < 0 else close
                    self.nested.append(source[self.i + 1 : close])
                    self.dynamic = True
                    self.i = close + 1
                    continue
            self._put(char)
            self.i += 1
        self.broken |= not self.cmd

    def _nest(self, closer: str, depth: int, table: bool = False) -> None:
        if depth >= _MAX_NESTING:
            self.broken = True
            return
        self._group(closer, depth, table)

    def _separator(self, char: str, following: str) -> None:
        self.i += 1
        if char == "&" and self.powershell and following != "&":
            self._word()
            if not self.current.words:  # operador de chamada
                self._put("&")
                self._word()
                return
        double = char in "|&" and following == char
        self.i += double or (self.bash and char == "|" and following == "&")
        self.masked.append(char)
        self._finish(piped=char == "|" and not double)

    def _redirect(self, char: str, following: str) -> None:
        if "".join(self.buffer) in tuple("0123456789*") or (self.bash and self.buffer == ["&"]):
            self.buffer, self.started = [], False
        self._word()
        self.i += 1
        if char == "<":
            if self.bash and following == "(":
                self.i += 1
                self.masked.append(" ")
                self._put("<()")
                self.dynamic = True
                self._finish(piped=True)  # bash <(curl …): o conteúdo vira comando
                self.commands[-1].words[-1] = _Word("<()", True)
                return
            while self.i < len(self.source) and self.source[self.i] in "<& ":
                self.i += 1
            return
        if following == ">":
            self.i += 1
            self.current.appends = True
        while self.i < len(self.source) and self.source[self.i] in " \t|":
            self.i += 1
        joined = re.compile(r"&\s*[\d-]").match(self.source, self.i)
        if joined:  # 2>&1
            self.i = joined.end()
            return
        self.redirecting = True

    def _bracket(self, char: str, following: str, depth: int, depth_cmd: int) -> bool:
        """Trata ( ) { }. Falso: o caractere é texto comum neste ponto."""
        if self.cmd:
            words = [w.lower for w in self.current.words]
            if char == ")" and depth_cmd > 0:
                self.i += 1
                self._finish()
                return True
            if char != "(" or self.started:
                return False
            in_loop = bool(words) and words[0] in ("for", "@for", "do") and words[-1] == "in"
            opens = not words or words[-1] in ("do", "else", "@") or words[0] in ("if", "@if")
            if not (in_loop or opens):
                return False
            self.i += 1
            self._finish()
            self.current.loop_set = in_loop
            return True
        if self.bash:
            if char in "()":
                self.i += 1
                if char == "(" and self.buffer[-1:] == ["$"]:
                    self._put("()")
                    self._nest(")", depth)
                else:
                    self.masked.append(char)
                    self._finish()
                return True
            alone = not self.started and (not following or following in " \n;&|")
            if alone and not self.current.words:
                self.i += 1
                return True
            return False
        self.masked.append(char)
        self.i += 1
        if char in ")}":  # sem par
            self.broken = True
            self._finish()
            return True
        text = "".join(self.buffer[:64])  # basta para um nome; evita reler um texto enorme
        table = char == "{" and text == "@"
        plain = re.fullmatch(r"[\w-]+|[%?&]", text) and not self.quoted
        if (char == "{" and not table) or (plain and not self.current.words):
            self._word()
        self._nest(")" if char == "(" else "}", depth, table)
        self._put("()" if char == "(" else "{}")
        self.masked.append(")" if char == "(" else "}")
        if char == "(":
            self.dynamic = True
            return True
        self.block = True
        self._word()
        words = self.current.words
        if words[0].lower in _BLOCK_KEYWORDS and self.current.previous is None:
            self._finish()  # depois de "if (…) {…}" pode vir outro comando na mesma linha
        return True

    def _assignment(self, table: bool) -> bool:
        words = self.current.words
        first = words[0] if words else _Word("".join(self.buffer), quoted=self.quoted)
        if not table and (first.quoted or first.text[:1] not in tuple("$[@(")):
            return False
        self._word()
        self.current.expression = True
        self.masked.append("=")
        self._finish()
        return True


# -- análise ------------------------------------------------------------------
Rule = Callable[["_Scan", "_Call"], None]
_RULES: dict[str, Rule] = {}
_KNOWN: set[str] = set()  # comandos conhecidos que, sozinhos, só mostram informação
_HIGH: dict[str, str] = {}  # nome -> motivo, sempre risco alto
_MEDIUM: dict[str, str] = {}
_METHODS: dict[str, str] = {}  # método do .NET -> motivo, risco alto
_PATTERNS: list[tuple[re.Pattern[str], str]] = []  # em qualquer lugar do texto, risco alto
_POWERSHELL_ALIASES: dict[str, str] = {}

_HIDDEN = "O comando é montado em partes e não dá para ler o que ele faz."
_TOO_COMPLEX = "O comando é complexo demais para esta verificação."

_WINDOWS_DIR = re.compile(r"^(?:%(?:systemroot|windir)%|\$env:(?:systemroot|windir))(?=\\)", re.I)
_COMSPEC = re.compile(r"^(?:%comspec%|\$env:comspec)$", re.I)
_SYSTEM_PATH = re.compile(
    r"^[a-z]:\\windows\\(?:system32\\|syswow64\\|sysnative\\)?(?:windowspowershell\\v1\.0\\)?"
    r"[^\\/]+$|^/(?:usr/)?s?bin/[^/]+$"
)
_CMD_BUILTINS = frozenset("del erase rd rmdir dir copy move ren rename md mkdir start type".split())
_NUMBER = re.compile(r"[\d.,+*/%-]*\d[\d.,+*/%-]*(?:[kmgtp]b|[dl])?")
_VARIABLE_ONLY = re.compile(r"[$%!]")


def _rule(*names: str) -> Callable[[Rule], Rule]:
    def register(function: Rule) -> Rule:
        _RULES.update(dict.fromkeys(names, function))
        return function

    return register


@dataclass(frozen=True)
class _Call:
    """Um comando com o nome já resolvido."""

    shell: str
    name: str
    args: list[_Word]
    command: _Command
    depth: int

    @property
    def options(self) -> list[str]:
        """Opções em minúsculas, sem o traço ou a barra inicial. /s/q vira duas."""
        found: list[str] = []
        for word in self.args:
            text = word.lower
            if text[:1] == "/" and self.shell == "cmd":
                found += [part for part in text.split("/") if part]
            elif text[:1] in ("-", "/") and len(text) > 1:
                found.append(text.lstrip("-/"))
        return found

    @property
    def values(self) -> list[_Word]:
        return [w for w in self.args if w.quoted or w.text[:1] not in ("-", "/")]

    def has(self, *options: str) -> bool:
        return any(option.partition(":")[0] in options for option in self.options)

    def abbreviates(self, option: str, minimum: int = 1) -> bool:
        """O PowerShell aceita qualquer começo do nome do parâmetro: -r, -rec, -recurse:$true."""
        names = (given.partition(":")[0] for given in self.options)
        return any(len(name) >= minimum and option.startswith(name) for name in names)

    @property
    def action(self) -> str:
        """O primeiro argumento que não é opção: "delete" em "reg delete …"."""
        return self.values[0].lower if self.values else ""

    @property
    def text(self) -> str:
        return " ".join(word.lower for word in self.args)

    @property
    def splatted(self) -> bool:
        return any(w.text[:1] == "@" and not w.quoted and w.text[1:2].isalpha() for w in self.args)


class _Scan:
    def __init__(self) -> None:
        self.alerts: dict[str, str] = {}
        self.understood = True
        self.budget = _MAX_COMMANDS
        self.level = 0
        self.loop_variables: set[str] = set()
        self.downloaded = self.ran_file = False

    def high(self, reason: str) -> None:
        self.alerts[reason] = HIGH

    def medium(self, reason: str) -> None:
        self.alerts.setdefault(reason, MEDIUM)

    def unknown(self) -> None:
        self.understood = False

    def text(self, shell: str, text: str, depth: int) -> None:
        if depth > _MAX_SHELLS:
            self.high(_TOO_COMPLEX)
            self.unknown()
            return
        lexer = _Lexer(shell, text)
        lexer.run()
        if lexer.broken:
            self.unknown()
        for command in lexer.commands:
            self.command(shell, command, depth)
        for nested in lexer.nested:
            self.text(shell, nested, depth + 1)
        if shell == "powershell":
            self._methods("".join(lexer.masked))

    def finish(self, original: str) -> None:
        plain = re.sub(r"[`^\"']", "", original).lower()
        for pattern, reason in _PATTERNS:
            if pattern.search(plain) or pattern.search(original.lower()):
                self.high(reason)
        if self.downloaded and self.ran_file:
            self.high("Baixa algo da internet e, no mesmo comando, executa um arquivo.")

    def _methods(self, masked: str) -> None:
        if re.search(r"(?:::|[\w)\]\"}]\.)(?:\$\w+|\"\"|\([^()]*\))\(", masked):
            self.high(_HIDDEN)
        for match in re.finditer(r"(?:::|\.)\s?([a-z_]\w*)\(", masked, re.IGNORECASE):
            name = match[1].lower()
            if name in _METHODS:
                self.high(_METHODS[name])
            elif name not in _KNOWN_METHODS:
                self.unknown()

    # -- um comando --
    def command(self, shell: str, command: _Command, depth: int) -> None:
        for target in command.targets:
            self._target(target)
        kept = [target for target in command.targets if target.lower not in _NOWHERE]
        if kept and not command.appends and _produces_nothing(command.words):
            self.high(_EMPTIES)
        if len(kept) == 1 and kept[0].lower in self.loop_variables:
            self.high(_MANY_CHANGED)
        if command.expression:
            name = command.words[0].lower if command.words else ""
            if name.startswith("$psdefaultparametervalues"):
                self.high(_HIDDEN)
            elif _LOOKUP_VARIABLE.fullmatch(name.removeprefix("$env:")):
                self.unknown()
            return
        if command.loop_set:
            if command.words and command.words[0].text[:1] in ("'", "`"):
                self.text("cmd", " ".join(w.text for w in command.words).strip("'` "), depth + 1)
            return
        self.words(shell, command.words, command, depth)

    def _target(self, word: _Word) -> None:
        target = word.lower
        if target in _NOWHERE:
            return
        self.write(target)
        self.medium("Grava a saída em um arquivo e pode substituir o que havia nele.")

    def write(self, target: str) -> None:
        if _SENSITIVE.search(target):
            self.high("Grava em uma pasta ou arquivo que o sistema usa ou executa sozinho.")

    def words(self, shell: str, words: list[_Word], command: _Command, depth: int) -> None:
        self.budget -= 1
        if self.budget < 0 or self.level > _MAX_WRAPPERS:
            self.high(_TOO_COMPLEX)
            self.unknown()
            return
        self.level += 1
        try:
            self._words(shell, words, command, depth)
        finally:
            self.level -= 1

    def _words(self, shell: str, words: list[_Word], command: _Command, depth: int) -> None:
        if shell == "powershell":
            words, forced = self._powershell_start(words, command)
        else:
            forced = False
            if shell == "cmd":
                words = self._cmd_start(words, command, depth)
            elif shell != "powershell":
                words = self._bash_start(words)
        if not words:
            return
        first = words[0]
        if shell == "powershell" and not forced and _is_expression(first):
            return
        name, trusted = _resolve(shell, first)
        if not name:  # o nome só se conhece ao executar
            self.high(_HIDDEN)
            return
        call = _Call(shell, name, words[1:], command, depth)
        if shell == "cmd" and "/" in first.text and not first.quoted and not trusted:
            head, _, tail = first.text.partition("/")  # del/s/q
            if head.lower() in _RULES or head.lower() in _KNOWN:
                call = _Call(shell, head.lower(), [_Word("/" + tail), *words[1:]], command, depth)
                name, trusted = call.name, True
        if name in _HIGH:
            self.high(_HIGH[name])
        elif name in _RULES:
            _RULES[name](self, call)
        elif name in _MEDIUM:
            self.medium(_MEDIUM[name])
        elif not (trusted and name in _KNOWN):
            self.unknown()
            self.ran_file |= not trusted or bool(re.search(r"\.\w{2,4}$", first.text))

    def shell(self, call: _Call, shell: str, words: list[_Word]) -> None:
        """Analisa o texto entregue a outro terminal: cmd /c X, bash -c X."""
        if any(_VARIABLE_ONLY.match(w.text) and w.dynamic for w in words[:1]):
            self.high(_HIDDEN)
        self.text(shell, " ".join(word.text for word in words), call.depth + 1)

    def _powershell_start(self, words: list[_Word], command: _Command) -> tuple[list[_Word], bool]:
        while words:
            first = words[0]
            name = "" if first.quoted else first.lower
            if name in ("&", "."):
                words = words[1:]
                if not words or words[0].block:
                    return [], False
                return words, True
            if name in ("return", "throw", "exit"):
                words = words[1:]
            elif name.startswith("$") and len(words) > 2 and words[1].lower == "in":
                self.loop_variables.add(name)
                words = words[2:]  # foreach ($x in comando)
            elif name in _BLOCK_KEYWORDS and not (name == "foreach" and command.previous):
                return [], False
            elif name in ("break", "continue") or first.block:
                return [], False
            else:
                break
        return words, False

    def _bash_start(self, words: list[_Word]) -> list[_Word]:
        while words:
            name = words[0].lower
            if name == "for" and len(words) > 1:
                self.loop_variables.add(f"${words[1].lower}")
                return []
            if name in ("done", "fi", "esac"):
                return []
            is_assignment = re.match(r"[a-z_]\w*=", name)
            if name not in ("if", "then", "elif", "else", "while", "until", "do", "!", "{"):
                if not is_assignment:
                    break
            words = words[1:]
        return words

    def _cmd_start(self, words: list[_Word], command: _Command, depth: int) -> list[_Word]:
        conditions = 0
        while words:
            name = words[0].lower
            if name.startswith("@"):
                rest = words[0].text.lstrip("@")
                words = ([_Word(rest, words[0].dynamic)] if rest else []) + words[1:]
            elif name in ("do", "else"):
                words = words[1:]
            elif name.startswith(":"):
                return []
            elif name == "if":
                conditions += 1
                if conditions > _MAX_WRAPPERS:
                    self.high(_TOO_COMPLEX)
                    self.unknown()
                    return []
                words = words[1:]
                while words and words[0].lower in ("/i", "not"):
                    words = words[1:]
                unary = bool(words) and words[0].lower in ("exist", "defined", "errorlevel")
                compared = len(words) > 1 and words[1].lower in _COMPARISONS
                skipped = 3 if compared else 2
                for index in range(1, len(words)):  # se a condição for lida errado, ainda acha
                    if words[index].lower in _RULES and index != (2 if unary else skipped):
                        self.words("cmd", words[index:], command, depth)
                        break
                words = words[skipped:]
            elif name == "for":
                return []  # o conjunto e o "do" vêm em comandos separados
            else:
                break
        return words


_NOWHERE = frozenset("nul nul: $null con /dev/null /dev/stderr /dev/stdout".split())
_EMPTY_SOURCES = frozenset("nul nul: $null /dev/null".split())
_EMPTIES = "Esvazia um arquivo: o que havia nele se perde."
_MANY_CHANGED = "Apaga ou troca o conteúdo de vários arquivos de uma vez."


def _produces_nothing(words: list[_Word]) -> bool:
    """O comando não escreve nada, e por isso o destino de > fica vazio."""
    if not words:
        return True
    names = {word.lower for word in words}
    return bool(names & _EMPTY_SOURCES) or (
        len(words) == 1 and names <= {"break", ":", "true", "echo.", "echo:", "rem"}
    )


# Mudam qual programa atende por um nome conhecido.
_LOOKUP_VARIABLE = re.compile(r"path|pathext|comspec|systemroot|windir")
_COMPARISONS = frozenset("equ neq lss leq gtr geq".split())
_SENSITIVE = re.compile(
    r"\\windows(?:\\|$)|\\system32|%(?:systemroot|windir)%|\$env:(?:systemroot|windir)"
    r"|drivers\\etc|\\startup(?:\\|$)|shell:startup|\$profile|powershell_profile|^\\\\\.\\"
    r"|\\program files|^/dev/(?:sd|nvme|hd|disk|mmc)|^/etc/"
    r"|\.(?:bashrc|profile|zshrc|bash_profile)$|authorized_keys|\.git[\\/]hooks"
)
_KNOWN_METHODS: set[str] = set()


def _is_expression(word: _Word) -> bool:
    """Texto, número ou variável: no PowerShell, mostrar um valor não é chamar um comando."""
    if word.quoted or word.text[:1] in tuple("$[(@-!,+"):
        return True
    return bool(_NUMBER.fullmatch(word.lower))


def _resolve(shell: str, word: _Word) -> tuple[str, bool]:
    """(nome em minúsculas, se é mesmo o comando do sistema). Nome vazio: montado ao executar."""
    text = _WINDOWS_DIR.sub(lambda _: "c:\\windows", word.lower)
    text = "cmd" if _COMSPEC.match(text) else text
    if word.dynamic and _VARIABLE_ONLY.search(text) or text.startswith("()"):
        if shell != "powershell" or word.quoted or text[:1] in "$(":
            return "", False
    if shell == "powershell" and re.match(r"microsoft\.powershell\.\w+\\", text):
        text = text.partition("\\")[2]
    trusted = bool(_SYSTEM_PATH.match(text)) or not re.search(r"[\\/]", text)
    name = re.split(r"[\\/]", text)[-1] or text
    if shell == "cmd":
        builtin = re.match(r"(echo|cd|chdir)[.:\\(+\[\]]", name) or re.match(
            r"(echo|cd|chdir)[.:\\(+\[\]]", text
        )
        if builtin:
            return builtin[1], True
        if "/" in text and text.partition("/")[0] in _CMD_BUILTINS:
            return text, False  # del/s/q: separado por quem chama
    name = re.sub(r"\.(?:exe|com)$", "", name)
    if shell == "powershell":
        name = _POWERSHELL_ALIASES.get(name, name)
    return name, trusted


# -- apagar e formatar --------------------------------------------------------
_POWERSHELL_ALIASES.update(
    dict.fromkeys(("ri", "rm", "del", "erase", "rd", "rmdir"), "remove-item")
)
_EVERYTHING = re.compile(
    r"(?:[a-z]:)?[\\/]*(?:\*|\*\.\*)?|.*[\\/]\*(?:\.\*)?|~[\\/]*\*?|\.{1,2}[\\/]*\*?"
    r"|(?:\$home|\$env:\w+|%\w+%|\$\{?\w+\}?)[\\/]+\*?|(?:hklm|hkcu|hkcr|hku):.*"
)
_PERSONAL_FOLDER = re.compile(
    r"(?:(?:[a-z]:)?[\\/](?:users|home)(?:[\\/][^\\/]+)?|~|\$home|\$env:userprofile|%userprofile%"
    r"|\$env:(?:local)?appdata|%(?:local)?appdata%|%homepath%)"
    r"(?:[\\/](?:documents|documentos|desktop|área de trabalho|downloads|pictures|imagens|videos"
    r"|vídeos|music|músicas|onedrive[^\\/]*(?:[\\/][^\\/.]+)?|appdata|\.ssh))?[\\/]?"
)
_SYSTEM_FOLDER = re.compile(
    r"[a-z]:[\\/]*|(?:[a-z]:[\\/](?:windows|program files|programdata|boot|recovery)|%windir%"
    r"|%systemroot%|%programfiles|\$env:(?:windir|systemroot|programfiles|programdata))\b.*"
    r"|/(?:etc|usr|var|bin|lib|boot|opt)?/?"
)
# Um arquivo com nome e extensão claros. Sem isso, o caminho pode ser uma pasta inteira.
_ONE_FILE = re.compile(r"(?:.*[\\/])?[^\\/*?,]*[^\\/*?,.]\.[a-z][a-z0-9]{0,7}|.*\.7z", re.DOTALL)
_VALUE_PARAMETERS = re.compile(r"-(?:erroraction|errora|ea|warningaction|wa|confirm|stream)$")
_LOOP_VARIABLE = re.compile(r"\$_|%%?~?\w*[a-z]$", re.IGNORECASE)
_ERASE_DISK = "Apaga ou formata um disco ou uma partição inteira."


def _recursive(call: _Call) -> bool:
    if call.shell == "cmd" and any(option.startswith("s") for option in call.options):
        return True
    for option in call.options:
        name = option.partition(":")[0]
        if "recurse".startswith(name) or (len(name) > 2 and "recursive".startswith(name)):
            return True
        if len(name) <= 5 and "r" in name and set(name) <= set("rfivd"):  # rm -rf
            return True
    return False


def _paths(call: _Call) -> list[str]:
    """Os caminhos escritos no comando, sem os valores de opções como -ErrorAction."""
    found: list[str] = []
    before = ""
    for word in call.args:
        option = not word.quoted and word.text[:1] == "-"
        option = option or (call.shell == "cmd" and word.text[:1] == "/")
        if not option and not _VALUE_PARAMETERS.match(before):
            found += [part for part in word.lower.split(",") if part]
        before = word.lower
    return found


@_rule("remove-item", "del", "erase", "rd", "rmdir", "rm", "unlink")
def _remove(scan: _Scan, call: _Call) -> None:
    scan.medium("Apaga arquivos ou pastas.")
    if _recursive(call):
        scan.high("Apaga uma pasta com tudo o que há dentro dela.")
    if any(_EVERYTHING.fullmatch(word.lower) for word in call.values if word.text):
        scan.high("Apaga tudo em uma pasta, unidade ou chave do registro.")
    in_loop = any(w.lower in scan.loop_variables or _LOOP_VARIABLE.match(w.text) for w in call.args)
    if call.command.previous is not None or in_loop:
        scan.high("Apaga tudo o que outro comando ou uma repetição listar.")
    if any(re.search(r"[*?]", word.text) for word in call.values if not word.dynamic):
        scan.high("Apaga de uma vez todos os arquivos que combinarem com um padrão.")
    paths = _paths(call)
    if any(_PERSONAL_FOLDER.fullmatch(path) for path in paths):
        scan.high("Apaga uma pasta pessoal inteira.")
    if any(not _ONE_FILE.fullmatch(path) for path in paths):
        scan.high("Pode apagar uma pasta inteira: o texto não mostra que é só um arquivo.")
    if len(paths) > 1:
        scan.high("Apaga mais de um arquivo ou pasta.")
    if any(word.dynamic for word in call.args):
        scan.unknown()  # o que será apagado só se conhece ao executar
    if call.splatted or any(w.dynamic and w.text[:1] in "-/" for w in call.args):
        scan.high("Apaga arquivos com opções que só se conhecem ao executar.")


_HIGH.update(
    dict.fromkeys(
        "format diskpart clear-disk format-volume initialize-disk remove-partition "
        "reset-physicaldisk remove-physicaldisk remove-virtualdisk remove-volume mkfs mkswap "
        "fdisk parted wipefs mkfs.ext4 mkfs.ntfs mkfs.vfat mkfs.xfs".split(),
        _ERASE_DISK,
    )
)
_HIGH.update(
    dict.fromkeys(("shred", "sdelete", "sdelete64", "srm"), "Apaga de forma irrecuperável.")
)
_HIGH["dd"] = "Grava dados brutos e pode destruir um disco ou arquivo."
_METHODS["delete"] = _METHODS["deletesubkeytree"] = "Apaga arquivos ou dados por código."
_METHODS["movetodirectory"] = "Move ou apaga arquivos por código."


@_rule("cipher")
def _cipher(scan: _Scan, call: _Call) -> None:
    if call.has("w"):
        scan.high("Apaga de vez o espaço livre do disco, sem chance de recuperar arquivos.")
    elif call.args:
        scan.medium("Muda a criptografia de arquivos.")


@_rule("vssadmin", "wbadmin")
def _shadow_copies(scan: _Scan, call: _Call) -> None:
    if call.action not in ("list", "get"):
        scan.high("Apaga ou muda cópias de segurança do Windows.")


@_rule("find")
def _find(scan: _Scan, call: _Call) -> None:
    if call.has("delete"):
        scan.high("Apaga todos os arquivos que a busca encontrar.")
    for index, word in enumerate(call.args):
        if word.lower in ("-exec", "-execdir", "-ok", "-okdir"):
            scan.words(
                call.shell, call.args[index + 1 :], _Command(previous=call.command), call.depth
            )


@_rule("robocopy", "rsync")
def _mirror(scan: _Scan, call: _Call) -> None:
    scan.medium("Copia arquivos e pode substituir os que já existem.")
    if call.has("mir", "purge", "mov", "move") or "--del" in call.text or "--remove" in call.text:
        scan.high("Espelha ou move pastas, apagando arquivos no destino ou na origem.")
    if call.name == "rsync" and re.search(r"(?:^|\s)[^\s:/]{2,}:", call.text):
        scan.high(_SENDS_FILE)


# Opções com que o Git executa outro programa.
_GIT_RUNS = re.compile(
    r"(?:^|\s)(?:--upload-p|--receive-p|--exec|--open-f|--ext-d|--textconv|--extcmd|-[xOu]|foreach"
    r"|--config|--template)|ext::"
)
_GIT_VALUE_OPTIONS = ("-C", "--git-dir", "--work-tree", "--namespace")
_GIT_READ = frozenset(
    "status log diff show blame describe rev-parse ls-files ls-tree ls-remote shortlog grep "
    "version help add commit fetch init clone cat-file rev-list whatchanged".split()
)
_GIT_CHANGE = frozenset(
    "branch tag stash checkout switch restore reset clean push pull merge rebase cherry-pick "
    "revert rm mv apply am remote gc prune worktree submodule reflog".split()
)


@_rule("git")
def _git(scan: _Scan, call: _Call) -> None:
    args = list(call.args)
    while args and args[0].text.startswith("-"):
        if args[0].text in ("-c", "--exec-path", "--config-env"):
            scan.unknown()  # a configuração pode criar um apelido que executa outra coisa
        args = args[2:] if args[0].text in (*_GIT_VALUE_OPTIONS, "-c") else args[1:]
    if not args:
        return
    if args[0].dynamic:
        scan.high(_HIDDEN)
        return
    action = args[0].lower
    texts = [word.text for word in args[1:]]
    longs = [text.lower() for text in texts if text.startswith("--")]
    letters = "".join(text[1:] for text in texts if re.fullmatch(r"-[A-Za-z]+", text))

    def long(option: str, minimum: int = 4) -> bool:  # o git também aceita opções abreviadas
        given = (text.partition("=")[0] for text in longs)
        return any(len(text) >= minimum and option.startswith(text) for text in given)

    force = "f" in letters or long("--force") or any(t.startswith("--force") for t in longs)
    lost = (
        (action == "clean" and force and "n" not in letters and not long("--dry-run"))
        or (action == "reset" and long("--hard", 3))
        or (action in ("checkout", "switch") and (force or long("--discard-changes")))
        or (action == "checkout" and ("--" in texts or "." in texts))
        or (action == "restore" and not (long("--staged") and not long("--worktree")))
        or (action == "branch" and ("D" in letters or ("d" in letters and force)))
        or (action == "stash" and texts[:1] in (["drop"], ["clear"]))
        or (action == "reflog" and texts[:1] in (["expire"], ["delete"]))
        or action in ("filter-branch", "filter-repo")
    )
    if lost:
        scan.high("Descarta alterações do Git que não dá para recuperar.")
    elif action == "push" and (
        force
        or "d" in letters
        or long("--mirror")
        or long("--delete")
        or any(text[:1] in "+:" for text in texts if text)
    ):
        scan.high("Apaga ou reescreve o histórico no servidor do Git.")
    elif any(word.dynamic and word.text[:1] == "$" for word in args[1:]) and action == "push":
        scan.unknown()
    if _GIT_RUNS.search(" ".join(texts)):
        scan.unknown()
    if action in _GIT_CHANGE:
        listing = not texts or texts[:1] in (["list"], ["-v"], ["-a"], ["--list"], ["-r"])
        if not (listing and action in ("branch", "tag", "stash", "remote", "worktree")):
            scan.medium("Muda arquivos, ramos ou o histórico de um repositório Git.")
    elif action not in _GIT_READ and not lost:
        scan.unknown()


# -- baixar e executar --------------------------------------------------------
_POWERSHELL_ALIASES.update(
    iex="invoke-expression",
    irm="invoke-restmethod",
    iwr="invoke-webrequest",
    curl="invoke-webrequest",
    wget="invoke-webrequest",
    icm="invoke-command",
    saps="start-process",
    start="start-process",
    sal="set-alias",
    nal="set-alias",
    foreach="foreach-object",
)
_POWERSHELL_ALIASES["%"] = "foreach-object"
_POWERSHELL_ALIASES["new-alias"] = "set-alias"
_EXECUTES_WEB = "Executa código que pode vir da internet ou de outro arquivo."
_RENAMES = "Dá outro nome a um comando."
_DOWNLOADS = "Baixa conteúdo da internet por código."
_INSTALLS = "Instala, atualiza ou remove programas ou bibliotecas."
_HIGH["invoke-expression"] = _HIGH["eval"] = _HIDDEN
_HIGH["set-alias"] = _HIGH["alias"] = _HIGH["doskey"] = _RENAMES
_HIGH.update(
    dict.fromkeys(
        "mshta regsvr32 rundll32 wscript cscript installutil regasm regsvcs cmstp hh msbuild "
        "bitsadmin start-bitstransfer msiexec add-type invoke-cimmethod invoke-wmimethod "
        "odbcconf pcalua psexec psexec64 paexec forfiles".split(),
        _EXECUTES_WEB,
    )
)
_METHODS.update(
    dict.fromkeys(
        "invoke invokescript invokecommand invokeverb invokemember begininvoke start create "
        "createinstance load loadfrom loadfile shellexecute exec run addscript newscriptblock "
        "gettypefromprogid frombase64string tochararray".split(),
        _HIDDEN,
    )
)
_METHODS.update(
    dict.fromkeys(
        "downloadstring downloadfile downloaddata openread getstringasync "
        "getbytearrayasync".split(),
        _DOWNLOADS,
    )
)
_PATTERNS += [
    (re.compile(r"frombase64string|\binvoke-expression\b|\bbase64\s+(?:-d|--d|-di)"), _HIDDEN),
    (re.compile(r"\b(?:function|alias):"), _RENAMES),
    (re.compile(r":\(\)\s*\{"), "Abre cópias de si mesmo até travar o computador."),
    (re.compile(r"\bdownload(?:string|file|data)\b"), _DOWNLOADS),
]
_INTERPRETERS = "python python3 py pythonw node perl ruby php deno bun".split()
_EMBEDDED_CODE = re.compile(
    r"rmtree|os\.(?:remove|unlink|system|popen)|subprocess|child_process|\bexec\b|\beval\b"
    r"|base64|unlink|rmsync|rmdir|__import__|urlopen"
)
_POWERSHELL_FLAGS = ("nologo", "noprofile", "noninteractive", "noexit", "sta", "mta", "help", "?")


def _from_pipe(scan: _Scan, call: _Call) -> None:
    if call.command.previous is not None:
        scan.high("Executa como código o que o comando anterior produzir.")


@_rule("powershell", "pwsh")
def _powershell(scan: _Scan, call: _Call) -> None:
    _from_pipe(scan, call)
    index, args = 0, call.args
    while index < len(args) and not args[index].dynamic:
        text = args[index].lower.translate(_POWERSHELL_LOOKALIKES)
        if text[:1] not in ("-", "/"):
            break
        name = text.lstrip("-/").partition(":")[0]
        index += 1
        if not name:
            scan.high(_EXECUTES_WEB)  # "-": lê o código da entrada
        elif name == "ec" or "encodedcommand".startswith(name) or name.startswith("encodeda"):
            scan.high(_HIDDEN)
            return
        elif "command".startswith(name) or name in ("cwa", "commandwithargs"):
            break
        elif "file".startswith(name):
            scan.unknown()
            scan.ran_file = True
            return
        elif name == "ep" or "executionpolicy".startswith(name):
            if index < len(args) and args[index].lower in ("bypass", "unrestricted"):
                scan.medium("Ignora a política de execução de scripts do PowerShell.")
            index += 1
        elif name != "wd" and "windowstyle".startswith(name):
            value = args[index].lower if index < len(args) else ""
            if value and ("hidden".startswith(value) or value == "1"):
                scan.high("Abre um terminal escondido.")
            index += 1
        elif name in ("version", "v", "inputformat", "outputformat", "if", "of", "wd"):
            index += 1
        elif not any(option.startswith(name) for option in _POWERSHELL_FLAGS):
            scan.unknown()
    if index < len(args):
        scan.shell(call, "powershell", args[index:])


@_rule("cmd")
def _cmd(scan: _Scan, call: _Call) -> None:
    _from_pipe(scan, call)
    for index, word in enumerate(call.args):
        if word.dynamic and word.text[:1] in ("%", "!", "$", "("):
            scan.high(_HIDDEN)
            return
        option = re.match(r"(?:/[a-z](?::\w+)?)*/[ckr](.*)", word.text, re.IGNORECASE | re.DOTALL)
        if option:  # o comando pode vir colado: /crd
            glued = [_Word(option[1], word.dynamic)] if option[1] else []
            scan.shell(call, "cmd", glued + call.args[index + 1 :])
            return


@_rule("bash", "sh", "zsh", "dash", "ksh", "ash", "wsl")
def _bash(scan: _Scan, call: _Call) -> None:
    _from_pipe(scan, call)
    index, args = 0, call.args
    while index < len(args) and args[index].text[:1] == "-":
        option = args[index].text
        index += 1
        if option in ("--version", "--help"):
            return
        if call.name != "wsl":
            if re.fullmatch(r"-[a-z]*c[a-z]*", option):
                scan.shell(call, "bash", args[index:])
                return
        elif option in ("--unregister", "--uninstall"):
            scan.high("Apaga um sistema Linux instalado, com todos os arquivos dele.")
            return
        elif option in ("-l", "--list", "-v", "--status"):
            return
        elif option in ("-e", "--exec", "--"):
            break
        elif option in ("-d", "-u", "--distribution", "--user", "--cd", "--shell-type"):
            index += 1
        else:
            scan.unknown()
    if index >= len(args):
        return
    if call.name == "wsl":
        scan.shell(call, "bash", args[index:])
        return
    scan.unknown()  # um arquivo de script: o conteúdo não está aqui
    scan.ran_file = True
    if args[index].dynamic:
        scan.high(_HIDDEN)


@_rule(*_INTERPRETERS)
def _interpreter(scan: _Scan, call: _Call) -> None:
    _from_pipe(scan, call)
    if call.args and all(w.lower in ("--version", "-v", "-vv", "--help") for w in call.args):
        return
    scan.unknown()
    scan.ran_file = True
    if _EMBEDDED_CODE.search(call.text):
        scan.high("Executa código embutido que apaga arquivos, abre programas ou se disfarça.")
    if re.search(r"-m\s*(?:pip|ensurepip)\b.*\b(?:un)?install\b", call.text):
        scan.medium(_INSTALLS)


def _started_program(scan: _Scan, call: _Call, args: list[_Word]) -> list[_Word]:
    """O programa e os argumentos dele, sem as opções do próprio start ou Start-Process."""
    plain = ("-filepath", "-argumentlist", "-args", "-wait", "-nonewwindow", "-passthru")
    valued = ("-verb", "-windowstyle", "-workingdirectory")
    powershell = call.name == "start-process"
    kept: list[_Word] = []
    skip = False
    for word in args:
        name = word.lower
        if skip:
            skip = False
            if name == "hidden":
                scan.high("Abre um programa escondido.")
        elif not powershell and not kept and name[:1] == "/":
            continue
        elif powershell and len(name) > 1 and any(o.startswith(name) for o in (*plain, *valued)):
            skip = any(option.startswith(name) for option in valued)
        else:  # a lista de argumentos vem como 'a','b' ou como um texto só
            parts = re.split(r"[,\s]+", word.text) if kept else [word.text]
            kept += [_Word(part, word.dynamic) for part in parts if part]
    return kept


@_rule("start-process", "start", "runas", "sudo", "gsudo", "doas")
def _start(scan: _Scan, call: _Call) -> None:
    if call.name in ("runas", "sudo", "gsudo", "doas") or "runas" in call.text:
        scan.medium("Pede permissão de administrador.")
    args = call.args
    if call.name == "start" and len(args) > 1 and args[0].quoted:
        args = args[1:]  # o primeiro texto entre aspas é o título da janela
    if call.name in ("start", "start-process", "runas"):
        args = _started_program(scan, call, args)
    while args and args[0].text[:1] == "-":
        takes_value = args[0].text in ("-u", "-g", "-h", "-p", "-C", "-D")
        args = args[2:] if takes_value else args[1:]
    if not args:
        return
    if re.match(r"https?://", args[0].lower):
        scan.medium("Abre um endereço da internet.")
    elif args[0].dynamic and args[0].text[:1] in ("$", "(", "%", "!"):
        scan.high(_HIDDEN)
    else:
        shell = "cmd" if call.shell == "powershell" else call.shell
        scan.words(shell, args, call.command, call.depth)


@_rule("call", "env", "nohup", "time", "command", "exec", "builtin", "nice", "winpty", "busybox")
def _wrapper(scan: _Scan, call: _Call) -> None:
    args = call.args
    while args and (args[0].text[:1] == "-" or "=" in args[0].text):
        args = args[1:]
    if args and call.name == "timeout":
        args = args[1:]  # o tempo
    if args and args[0].text[:1] != ":":  # call :rótulo fica no próprio texto
        scan.words(call.shell, args, call.command, call.depth)


@_rule("timeout")
def _timeout(scan: _Scan, call: _Call) -> None:
    if len(call.values) > 1:  # no bash, "timeout 5 comando"; no Windows só espera
        _wrapper(scan, call)


@_rule("xargs")
def _xargs(scan: _Scan, call: _Call) -> None:
    args = call.args
    while args and args[0].text[:1] == "-":
        args = args[2:] if args[0].text in ("-I", "-n", "-P", "-L", "-d", "-s") else args[1:]
    if args:
        scan.words(call.shell, args, _Command(previous=call.command), call.depth)


@_rule("foreach-object")
def _foreach(scan: _Scan, call: _Call) -> None:
    """``… | % Delete`` chama o método pelo nome."""
    for word in call.args:
        name = word.lower
        if word.block or name[:1] == "-":
            continue
        if word.dynamic:
            scan.high(_HIDDEN)
        elif name in _METHODS:
            scan.high(_METHODS[name])
        else:
            scan.unknown()


@_rule("invoke-command")
def _invoke_command(scan: _Scan, call: _Call) -> None:
    if any(word.dynamic for word in call.args):
        scan.high(_HIDDEN)
    if call.abbreviates("computername", 2) or call.has("cn", "session", "hostname"):
        scan.high("Executa comandos em outro computador.")


@_rule("new-object")
def _new_object(scan: _Scan, call: _Call) -> None:
    risky = re.search(r"webclient|httpclient|process|scriptblock|sockets", call.text)
    if risky or call.abbreviates("comobject", 3) or any(word.dynamic for word in call.args[:2]):
        scan.high("Cria um objeto que pode abrir programas ou baixar arquivos.")
    else:
        scan.unknown()


@_rule("certutil")
def _certutil(scan: _Scan, call: _Call) -> None:
    if call.has("urlcache", "decode", "decodehex", "verifyctl", "f", "addstore", "importpfx"):
        scan.high("Baixa ou decodifica um arquivo, ou muda os certificados do Windows.")
    elif not call.has("hashfile", "dump", "?"):
        scan.unknown()


_SENDS_FILE = "Envia um arquivo deste computador para a internet."
# -T arquivo, -d @arquivo, -F campo=@arquivo, --data-binary=@arquivo
_UPLOAD = re.compile(r"-[A-Za-z]*T|-[Fd]?@|@(?=[\w.~/\\:-])|[\w-]+=[@<]|-F")
_METHODS.update(dict.fromkeys(("uploadfile", "uploaddata", "uploadstring"), _SENDS_FILE))
_HIGH.update(dict.fromkeys(("scp", "sftp", "ftp", "tftp", "send-mailmessage"), _SENDS_FILE))


@_rule("invoke-webrequest", "invoke-restmethod", "curl", "wget")
def _download(scan: _Scan, call: _Call) -> None:
    texts = [word.text for word in call.args]
    letters = "".join(t[1:] for t in texts if re.fullmatch(r"-[A-Za-z]{1,4}", t))
    saves = call.has("o", "output", "remote-name", "remote-name-all") or any(
        len(option) > 1 and "outfile".startswith(option) for option in call.options
    )
    if call.name in ("curl", "wget"):
        saves = saves or call.name == "wget" or "o" in letters.lower()
    if call.has("d", "data", "form", "upload-file", "json", "post-file") or call.has(
        "b", "body", "infile", "inf", "data-binary", "data-raw", "data-urlencode"
    ):
        scan.medium("Envia dados deste computador para a internet.")
    uploads = "T" in letters or call.has("upload-file", "post-file", "infile", "inf", "form")
    if uploads or any(_UPLOAD.match(text) for text in texts):
        scan.high(_SENDS_FILE)
    if saves:
        scan.downloaded = True
        scan.medium("Baixa um arquivo da internet e o grava no computador.")
        for word in call.values:
            scan.write(word.lower)
    if call.splatted or call.has("config") or "K" in letters or "()" in call.text:
        scan.unknown()


# -- sistema, contas e proteção -----------------------------------------------
_PROTECTION = "Desliga ou enfraquece uma proteção do Windows."
_ACCOUNTS = "Cria ou muda contas e permissões de usuários."
_PERSISTS = "Faz um programa rodar sozinho, agora ou quando o Windows iniciar."
_REGISTRY = "Muda o registro do Windows."
_BOOT = "Muda a inicialização do Windows e pode impedir que ele ligue."
_POWER = "Desliga ou reinicia o computador."
_PERMISSIONS = "Muda o dono ou as permissões de arquivos."
_SERVICES = "Para, inicia ou muda serviços do Windows."
for _names, _reason in (
    ("stop-computer restart-computer reboot halt poweroff init", _POWER),
    ("bootrec bcdboot reagentc bootsect", _BOOT),
    (
        "set-mppreference add-mppreference remove-mppreference set-executionpolicy "
        "set-netfirewallprofile new-netfirewallrule set-netfirewallrule remove-netfirewallrule "
        "disable-netfirewallrule disable-netadapter disable-bitlocker setenforce iptables ufw "
        "clear-eventlog remove-eventlog disable-computerrestore",
        _PROTECTION,
    ),
    (
        "new-localuser set-localuser remove-localuser disable-localuser enable-localuser "
        "add-localgroupmember remove-localgroupmember useradd usermod userdel adduser passwd "
        "chpasswd visudo set-aduser new-aduser remove-aduser",
        _ACCOUNTS,
    ),
    (
        "new-service register-scheduledtask set-scheduledtask unregister-scheduledtask "
        "register-scheduledjob register-wmievent register-cimindicationevent crontab at",
        _PERSISTS,
    ),
    ("set-acl takeown icacls cacls xcacls", _PERMISSIONS),
):
    _HIGH.update(dict.fromkeys(_names.split(), _reason))
_RUN_KEY = re.compile(
    r"currentversion\\(?:policies\\explorer\\)?run|winlogon|image file execution options"
    r"|\\services\\|appinit_dlls|\\shell\\open\\command"
)
_PROTECTION_SERVICE = re.compile(
    r"\b(?:windefend|wdnissvc|mpssvc|bfe|wuauserv|wscsvc|securityhealthservice|eventlog|vss)\b"
)
_PROTECTION_KEY = re.compile(r"windows defender|\\policies\\|disable")


def _dynamic_action(scan: _Scan, call: _Call) -> bool:
    if call.values and call.values[0].dynamic:
        scan.high(_HIDDEN)
        return True
    return False


@_rule("bcdedit")
def _bcdedit(scan: _Scan, call: _Call) -> None:
    if call.args and not call.has("enum", "?", "v"):
        scan.high(_BOOT)


@_rule("shutdown")
def _shutdown(scan: _Scan, call: _Call) -> None:
    if not call.has("a", "?", "help"):
        scan.high(_POWER)


@_rule("reg", "regedit", "regini")
def _reg(scan: _Scan, call: _Call) -> None:
    if _dynamic_action(scan, call):
        return
    if call.name != "reg":
        scan.high(_REGISTRY)
    elif call.action in ("delete", "import", "restore", "load", "unload", "copy"):
        scan.high("Apaga ou substitui chaves do registro do Windows.")
    elif call.action == "add":
        _registry_value(scan, call)
    elif call.action in ("save", "export"):
        scan.medium("Copia partes do registro para um arquivo.")
        if re.search(r"\\(?:sam|security|system)\b", call.text):
            scan.high("Copia as senhas guardadas pelo Windows.")
    elif call.action not in ("query", "compare", ""):
        scan.unknown()


@_rule("set-itemproperty", "new-itemproperty", "remove-itemproperty", "clear-itemproperty")
def _registry_value(scan: _Scan, call: _Call) -> None:
    scan.medium("Muda propriedades de um arquivo ou do registro.")
    if _RUN_KEY.search(call.text):
        scan.high(_PERSISTS)
    if _PROTECTION_KEY.search(call.text):
        scan.high(_PROTECTION)


@_rule("net", "net1")
def _net(scan: _Scan, call: _Call) -> None:
    if _dynamic_action(scan, call):
        return
    more = len(call.args) > 1
    if call.action in ("user", "localgroup", "group", "accounts"):
        if len(call.args) > 2 or call.has("add", "delete", "active"):
            scan.high(_ACCOUNTS)
    elif call.action in ("stop", "start", "pause", "continue"):
        if more:
            scan.medium(_SERVICES)
        if call.action in ("stop", "pause") and _PROTECTION_SERVICE.search(call.text):
            scan.high(_PROTECTION)
    elif call.action == "share" and more:
        scan.high("Compartilha uma pasta na rede ou desfaz um compartilhamento.")
    elif call.action == "use" and more:
        scan.medium("Conecta ou desconecta uma pasta da rede.")
    elif call.action not in ("use", "share", "view", "statistics", "config", "time", "help", ""):
        scan.unknown()


@_rule("netsh")
def _netsh(scan: _Scan, call: _Call) -> None:
    words = [word.lower for word in call.args]
    if any(word.dynamic for word in call.args[:3]):
        scan.high(_HIDDEN)
    elif "show" in words:
        return
    elif "firewall" in words or "advfirewall" in words or "portproxy" in words:
        scan.high(_PROTECTION)
    else:
        scan.medium("Muda os ajustes de rede do Windows.")


@_rule("sc")
def _sc(scan: _Scan, call: _Call) -> None:
    values = [w for w in call.values if not w.text.startswith("\\\\")]
    action = values[0].lower if values else ""
    if values and values[0].dynamic:
        scan.high(_HIDDEN)
    elif action in ("create", "delete", "config", "failure", "sdset"):
        scan.high("Cria, apaga ou muda um serviço do Windows.")
    elif action in ("start", "stop", "pause", "continue"):
        scan.medium(_SERVICES)
        if action in ("stop", "pause") and _PROTECTION_SERVICE.search(call.text):
            scan.high(_PROTECTION)
    elif not action.startswith(("query", "qc", "qdescription", "enumdepend", "getdisplayname")):
        scan.unknown()
        if call.shell == "powershell":  # no PowerShell, sc sem ".exe" é Set-Content
            _write_file(scan, call)


@_rule("schtasks")
def _schtasks(scan: _Scan, call: _Call) -> None:
    if call.has("create", "change", "delete"):
        scan.high(_PERSISTS)
    elif call.has("run", "end"):
        scan.medium("Inicia ou encerra uma tarefa agendada.")
    elif any(word.dynamic for word in call.args):
        scan.high(_HIDDEN)


@_rule("wevtutil")
def _wevtutil(scan: _Scan, call: _Call) -> None:
    if _dynamic_action(scan, call):
        return
    if call.action in ("cl", "clear-log", "sl", "set-log", "um", "uninstall-manifest"):
        scan.high("Apaga ou muda os registros de eventos do Windows.")


@_rule("wmic")
def _wmic(scan: _Scan, call: _Call) -> None:
    words = {word.lower for word in call.args}
    if words & {"delete", "create", "call", "set"} or any(w.dynamic for w in call.args):
        scan.high("Apaga, cria ou muda itens do sistema pelo WMI.")
    elif not words & {"get", "list"}:
        scan.unknown()


@_rule("fsutil")
def _fsutil(scan: _Scan, call: _Call) -> None:
    if not re.search(r"\b(?:query\w*|fsinfo|list)\b", call.text):
        scan.high("Muda o sistema de arquivos em baixo nível.")


@_rule("chmod", "chown", "chgrp")
def _chmod(scan: _Scan, call: _Call) -> None:
    scan.medium(_PERMISSIONS)
    if _recursive(call) or "777" in call.text:
        scan.high("Muda o dono ou as permissões de muitos arquivos, ou libera tudo a todos.")


@_rule("mount", "umount", "diskutil", "mountvol", "subst")
def _mount(scan: _Scan, call: _Call) -> None:
    if call.args:
        scan.high("Muda as unidades de disco do sistema.")


@_rule(
    *"set-content add-content out-file tee-object tee copy-item move-item copy xcopy move cp mv "
    "ren rename rename-item new-item clear-content clear-item set-item export-csv expand-archive "
    "install compress-archive export-clixml ln mklink replace expand touch".split()
)
def _write_file(scan: _Scan, call: _Call) -> None:
    scan.medium("Cria, substitui, copia ou move arquivos.")
    paths = _paths(call)
    copies = call.name in ("copy", "copy-item", "xcopy", "cp", "install")
    empties = call.name in ("clear-content", "clear-item", "set-content", "out-file", "tee-object")
    moves = call.name in ("move", "move-item", "mv", "ren", "rename", "rename-item")
    piped = call.command.previous is not None
    many = any(re.search(r"[*?]", path) for path in paths)
    many |= any(w.lower in scan.loop_variables or _LOOP_VARIABLE.match(w.text) for w in call.args)
    forced = call.has("y", "force", "forc", "for", "fo")
    creates_file = call.name == "new-item" and "directory" not in call.text
    if forced and (copies or moves or creates_file or call.name == "expand-archive"):
        scan.high("Substitui arquivos que já existem, sem perguntar.")
    if copies and any(path in _EMPTY_SOURCES for path in paths):
        scan.high(_EMPTIES)
    if empties:
        # "… | Set-Content a.txt" grava em um arquivo; sem o caminho, grava em todos os recebidos.
        values = [w for w in call.args if w.text[:1] != "-"]
        pathless = call.name == "clear-content" or not values or call.args[0].lower == "-value"
        if many or (piped and pathless and call.name != "out-file"):
            scan.high(_MANY_CHANGED)
        elif call.name == "clear-content":
            scan.high(_EMPTIES)
    if moves:
        if many or piped:
            scan.high("Move ou renomeia vários arquivos de uma vez.")
        if any(_PERSONAL_FOLDER.fullmatch(p) or _SYSTEM_FOLDER.fullmatch(p) for p in paths[:-1]):
            scan.high("Move ou renomeia uma pasta pessoal ou do sistema.")
    # Em "Set-Content a.txt $texto" só o conteúdo varia; importa o primeiro valor, o caminho.
    if (moves and any(w.dynamic for w in call.args)) or (
        empties and any(w.dynamic for w in call.values[:1])
    ):
        scan.unknown()  # o arquivo ou a pasta só se conhece ao executar
    for word in call.args:
        scan.write(word.lower)


_POWERSHELL_ALIASES.update(
    sp="set-itemproperty",
    rp="remove-itemproperty",
    ac="add-content",
    clc="clear-content",
    cli="clear-item",
    si="set-item",
    ni="new-item",
    copy="copy-item",
    cp="copy-item",
    cpi="copy-item",
    move="move-item",
    mi="move-item",
    mv="move-item",
    ren="rename-item",
    rni="rename-item",
    tee="tee-object",
)


# -- risco médio e comandos conhecidos ----------------------------------------
_STOPS = "Encerra programas que estão abertos."
_CHANGES_ENVIRONMENT = "Muda variáveis de ambiente de forma permanente."
_POWERSHELL_ALIASES.update(spsv="stop-service", sasv="start-service", spps="stop-process")
_POWERSHELL_ALIASES["kill"] = "stop-process"


@_rule("stop-service", "start-service", "restart-service", "set-service", "suspend-service")
def _service(scan: _Scan, call: _Call) -> None:
    scan.medium(_SERVICES)
    if _PROTECTION_SERVICE.search(call.text) or "disabled" in call.text:
        scan.high(_PROTECTION)
    if call.name == "stop-service" and _many(call):
        scan.high("Para vários serviços do Windows de uma vez.")


@_rule("taskkill", "tskill", "stop-process", "kill", "pkill", "killall")
def _stop_program(scan: _Scan, call: _Call) -> None:
    scan.medium(_STOPS)
    if _many(call) or re.search(r"(?:^|\s)-1$", call.text):
        scan.high("Encerra vários programas de uma vez; o que não foi salvo se perde.")


def _many(call: _Call) -> bool:
    piped = call.command.previous is not None
    return piped or any("*" in word.text for word in call.values)


_HIGH.update(
    dict.fromkeys(
        ("disable-windowsoptionalfeature", "uninstall-windowsfeature", "remove-windowsfeature"),
        "Remove uma parte do Windows.",
    )
)
_MEDIUM["setx"] = _CHANGES_ENVIRONMENT
_MEDIUM["clear-recyclebin"] = "Apaga de vez os arquivos excluídos que ainda dava para restaurar."
_MEDIUM["attrib"] = "Muda atributos de arquivos, como oculto e somente leitura."
_MEDIUM["set-clipboard"] = _MEDIUM["clip"] = "Substitui o que está na área de transferência."
_MEDIUM.update(
    dict.fromkeys(
        "install-module update-module uninstall-module install-package uninstall-package "
        "install-script add-appxpackage remove-appxpackage "
        "enable-windowsoptionalfeature".split(),
        _INSTALLS,
    )
)
_METHODS.update(
    dict.fromkeys(
        "writealltext writeallbytes writealllines appendalltext setenvironmentvariable moveto "
        "copyto kill setvalue".split(),
        "Muda arquivos, programas ou o sistema por código.",
    )
)
_KNOWN_METHODS.update(
    "tostring replace split trim trimstart trimend substring contains startswith endswith indexof "
    "toupper tolower padleft padright join format adddays addhours addminutes addmonths "
    "touniversaltime tolocaltime round floor ceiling abs max min pow sqrt isnullorempty "
    "isnullorwhitespace getfolderpath exists newguid gettype count".split()
)
# Um comando só entra aqui se, sozinho e com qualquer opção, apenas mostra ou calcula algo.
_KNOWN.update(
    "dir echo ver cls type cd chdir title rem pause exit vol path pushd popd setlocal endlocal "
    "goto prompt color shift findstr more tree whoami hostname ping tracert pathping nslookup "
    "systeminfo tasklist netstat getmac driverquery fc comp chcp quser help where "
    "mkdir md ls pwd cat head tail wc uname df du ps id uptime grep egrep cut uniq tr printf "
    "basename dirname which stat file sleep true false test diff free printenv md5sum sha256sum "
    ":".split()
)
_KNOWN.update(
    f"get-{noun}"
    for noun in "childitem content item itemproperty itempropertyvalue location date process "
    "service help command member module variable alias history host culture uiculture random "
    "unique acl filehash computerinfo ciminstance wmiobject eventlog winevent hotfix psdrive "
    "psprovider volume disk partition physicaldisk netipaddress netipconfiguration netadapter "
    "nettcpconnection netroute netfirewallrule netfirewallprofile dnsclientcache localuser "
    "localgroup localgroupmember scheduledtask scheduledtaskinfo printer clipboard timezone "
    "executionpolicy mpcomputerstatus mppreference appxpackage package installedmodule "
    "windowsoptionalfeature counter uptime verb error job".split()
)
_KNOWN.update(
    "select-object where-object sort-object group-object measure-object compare-object "
    "select-string format-table format-list format-wide format-custom format-hex out-host "
    "out-string out-null out-default out-gridview write-output write-host write-warning "
    "write-error write-verbose write-debug write-progress write-information convertto-json "
    "convertfrom-json convertto-csv convertfrom-csv convertto-html convertto-xml import-csv "
    "import-clixml test-path test-connection test-netconnection resolve-path resolve-dnsname "
    "split-path join-path set-location push-location pop-location start-sleep clear-host "
    "new-timespan new-guid measure-command join-string".split()
)
_POWERSHELL_ALIASES.update(
    {
        "?": "where-object",
        **dict.fromkeys(("dir", "ls", "gci"), "get-childitem"),
        **dict.fromkeys(("cat", "type", "gc"), "get-content"),
        **dict.fromkeys(("cd", "chdir", "sl"), "set-location"),
        **dict.fromkeys(("echo", "write"), "write-output"),
        **dict.fromkeys(("cls", "clear"), "clear-host"),
        **dict.fromkeys(("ps", "gps"), "get-process"),
        **dict.fromkeys(("where",), "where-object"),
        **dict.fromkeys(("pwd", "gl"), "get-location"),
        "select": "select-object",
        "sort": "sort-object",
        "group": "group-object",
        "measure": "measure-object",
        "diff": "compare-object",
        "compare": "compare-object",
        "sls": "select-string",
        "ft": "format-table",
        "fl": "format-list",
        "fw": "format-wide",
        "gi": "get-item",
        "gp": "get-itemproperty",
        "gsv": "get-service",
        "gm": "get-member",
        "gcm": "get-command",
        "gcim": "get-ciminstance",
        "gwmi": "get-wmiobject",
        "sleep": "start-sleep",
        "oh": "out-host",
        "ogv": "out-gridview",
        "pushd": "push-location",
        "popd": "pop-location",
        "man": "get-help",
        "help": "get-help",
        "tasklist": "tasklist",
        "h": "get-history",
        "history": "get-history",
        "set": "set-variable",
        "sv": "set-variable",
    }
)


@_rule("set")
def _set(scan: _Scan, call: _Call) -> None:
    # O valor pode trazer um segundo comando, que só aparece quando a variável é usada.
    names = [word.lower for word in call.args if word.text[:1] != "/"]
    name = names[0].partition("=")[0].strip() if names else ""
    changes = len(names) > 1 or "=" in "".join(names)
    if re.search(r"[&|<>]", call.text) or (changes and _LOOKUP_VARIABLE.fullmatch(name)):
        scan.unknown()


@_rule("set-variable")
def _set_variable(scan: _Scan, call: _Call) -> None:
    return  # vale só naquela execução; usar a variável como comando já é risco alto


@_rule("date", "time")
def _clock(scan: _Scan, call: _Call) -> None:
    if call.args and not call.has("t") and not call.args[0].text.startswith("+"):
        scan.medium("Muda a data ou a hora do computador.")


@_rule("ipconfig")
def _ipconfig(scan: _Scan, call: _Call) -> None:
    if not all(option in ("all", "displaydns", "?") for option in call.options):
        scan.medium("Muda os ajustes de rede do Windows.")


@_rule("route", "arp")
def _route(scan: _Scan, call: _Call) -> None:
    if any(w.lower in ("add", "delete", "change", "-f", "-s", "-d", "/d") for w in call.args):
        scan.medium("Muda os ajustes de rede do Windows.")


@_rule("sort")
def _sort(scan: _Scan, call: _Call) -> None:
    if any(option.startswith("o") for option in call.options):
        _write_file(scan, call)


@_rule("sed", "awk", "gawk")
def _stream_editor(scan: _Scan, call: _Call) -> None:
    if call.name == "sed" and any(re.match(r"-[a-z]*i|--in", w.text) for w in call.args):
        scan.medium("Muda o conteúdo de arquivos.")
    elif call.name != "sed" and re.search(r"system|getline|\||>", call.text):
        scan.unknown()
    elif call.name == "sed" and re.search(r"[ew]\b", call.text.rpartition("/")[2]):
        scan.unknown()


_READ_ACTIONS = frozenset(
    "list ls ll search find show info view outdated freeze check help why ps images logs inspect "
    "version stats --version -v --help --list-sdks --info sources doctor".split()
)
_INSTALL_ACTIONS = frozenset(
    "install i add uninstall remove rm update upgrade up ci import link unlink".split()
)


@_rule(
    *"npm pnpm yarn pip pip3 pipx uv winget choco scoop conda cargo gem dotnet docker "
    "apt apt-get brew dnf yum pacman".split()
)
def _package_manager(scan: _Scan, call: _Call) -> None:
    if not call.args:
        return
    first = call.args[0]
    if first.dynamic:
        scan.high(_HIDDEN)
    elif call.name == "docker" and re.search(r"\b(?:prune|rm|rmi|down)\b", call.text):
        scan.high("Apaga contêineres, imagens ou dados do Docker.")
    elif first.lower in _INSTALL_ACTIONS:
        scan.medium(_INSTALLS)
    elif first.lower not in _READ_ACTIONS:
        scan.unknown()  # roda um script ou programa cujo conteúdo não está aqui
