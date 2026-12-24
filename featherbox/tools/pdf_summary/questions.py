"""Perguntas sobre o documento, uma por pedido e sem histórico, sem Qt.

As páginas são escolhidas aqui, por palavras em comum com a pergunta. A resposta só vale para as
páginas enviadas, e ``Answer.message`` diz quais foram.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass

from featherbox_kit.ai import AIClient, AIResponseError, Usage, parse_json
from featherbox_kit.outgoing import Outgoing, Sending, sending

from .blocks import Frame, Piece, mask, sections
from .logic import SummaryError
from .pages import Document
from .proof import Point, Sent, check_point, place, read_points, reading_warnings

MAX_QUESTION = 1_000
MAX_PAGES = 12
PICK_CHARS = 120_000  # páginas enormes: a escolha automática para aqui
MAX_CHARS = 1_000_000  # por pedido; mais que isso não cabe no contexto da IA
MAX_POINTS = 40
_WORTH = 0.3  # parte da melhor nota que uma página precisa ter para entrar
_TOKEN = re.compile(r"[^\W_]+")
_COMMON = frozenset(
    """a ao aos aquela aquele aqui as ate cada com como da das de dela dele deles do documento dos e
    ela ele eles em entre era essa esse esta este eu existe foi for ha isso isto ja la lhe mais mas
    me mesmo meu minha muito na nao nas nem no nos num numa o onde os ou para pela pelas pelo pelos
    pode podem por porque qual quais quando quanto quanta quantos quantas que quem sao se seja sem
    ser sera seu seus so sobre sua suas tambem tem tenho ter texto teu um uma umas uns voce voces
    pagina paginas arquivo pdf diz dizer fala falar informa explique quero saber""".split()
)

_SYSTEM = """Você responde a uma pergunta sobre um documento, em português do Brasil.
{rules}
Use só o que está nas partes recebidas. Não deduza e não use conhecimento de fora. Se a resposta não
estiver ali, devolva "encontrado": false e "afirmacoes" vazia; não tente ajudar com outra coisa.
- "afirmacoes": a resposta em frases curtas, cada uma com um só fato.
- "citacoes": de onde a frase saiu. "pagina" é o N da marca em volta do trecho. "trecho" é cópia
  exata, de uma marca só, com pelo menos quatro palavras, e contém os números que a frase cita.
Responda somente com um objeto JSON neste formato:
{{"encontrado": true, "afirmacoes": [{{"texto": "",
  "citacoes": [{{"pagina": 1, "trecho": ""}}]}}]}}"""


@dataclass(frozen=True)
class QuestionRequest:
    question: str
    document: Document  # HTML e texto já em partes
    pages: tuple[int, ...]  # as que vão no pedido
    messages: list[dict[str, str]]
    outgoing: Outgoing
    frame: Frame
    protected: tuple[Outgoing, ...]

    @property
    def label(self) -> str:
        """ "páginas 3, 14, 143", para mostrar junto da prévia."""
        return place(self.document.paged, self.pages)

    def preview(self) -> Sending:
        """O que ``answer`` vai enviar, a partir das mesmas mensagens."""
        return sending([self.messages], self.protected)


@dataclass(frozen=True)
class Answer:
    points: tuple[Point, ...]
    found: bool
    pages: tuple[int, ...]  # as que foram enviadas
    usage: Usage
    message: str  # o que dizer antes das afirmações
    warnings: tuple[str, ...] = ()
    model: str = ""


# -- escolha das páginas -------------------------------------------------------
def pick_pages(document: Document, question: str, limit: int = MAX_PAGES) -> tuple[int, ...]:
    """As páginas com mais palavras da pergunta, com peso maior para as raras, e as vizinhas.

    Vazio se nenhuma página tem alguma delas. A mesma pergunta escolhe sempre as mesmas páginas. Em
    HTML e texto, os números são os das partes de ``blocks.sections``.
    """
    wanted = _question_words(_checked(question))
    pages = {page.number: page.text for page in sections(document).pages if page.text.strip()}
    counts = {number: Counter(_stems(text)) for number, text in pages.items()}
    weights = {}
    for word in wanted:
        if having := sum(1 for count in counts.values() if word in count):
            weights[word] = math.log(1 + len(pages) / having)
    scores = {
        number: sum(w * (1 + math.log(count[word])) for word, w in weights.items() if count[word])
        for number, count in counts.items()
    }
    # Página que só tem as palavras comuns do documento não vai: custa e não responde.
    enough = max(scores.values(), default=0) * _WORTH
    ranked = [n for n, score in scores.items() if score > 0 and score >= enough]
    ranked.sort(key=lambda n: (-scores[n], n))
    best = ranked[: max(1, limit // 3)]
    near = [n for page in best for n in (page + 1, page - 1) if n in pages]
    chosen: list[int] = []
    size = 0
    for number in dict.fromkeys([*best, *near, *ranked]):
        if len(chosen) >= limit:
            break
        if chosen and size + len(pages[number]) > PICK_CHARS:
            continue
        chosen.append(number)
        size += len(pages[number])
    return tuple(sorted(chosen))


def all_pages(document: Document) -> tuple[int, ...]:
    """Todas as que têm texto, para perguntar ao documento inteiro."""
    return tuple(page.number for page in sections(document).pages if page.text.strip())


def _checked(question: str) -> str:
    question = " ".join(question.split())
    if not question:
        raise SummaryError("Escreva a pergunta.")
    if len(question) > MAX_QUESTION:
        raise SummaryError("Pergunta longa demais (máximo de 1.000 caracteres).")
    return question


def _question_words(question: str) -> set[str]:
    words = {_stem(word) for word in _words(question) if word not in _COMMON}
    if not words:
        raise SummaryError(
            "A pergunta só tem palavras comuns, que não apontam nenhuma página. Use palavras do "
            "assunto ou escolha as páginas."
        )
    return words


def _words(text: str) -> list[str]:
    text = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return [word for word in _TOKEN.findall(text.lower()) if len(word) > 1 or word.isdigit()]


def _stems(text: str) -> list[str]:
    return [_stem(word) for word in _words(text)]


def _stem(word: str) -> str:
    """Junta plural e flexões simples: "multas" e "multa", "prestações" e "prestação"."""
    if word.isdigit():
        return word
    word = word[:-1] if len(word) > 3 and word.endswith("s") else word
    return word[:-2] if len(word) > 7 else word


# -- pergunta ------------------------------------------------------------------
def prepare_question(
    document: Document,
    question: str,
    *,
    pages: Collection[int] | None = None,
    personal: bool = True,
) -> QuestionRequest:
    """Monta o pedido. Sem ``pages``, as páginas são as de ``pick_pages``."""
    question = _checked(question)
    document = sections(document)
    with_text = all_pages(document)
    if not with_text:
        raise SummaryError("O documento não tem texto para consultar.")
    if pages is None:
        pages = pick_pages(document, question)
        if not pages:
            raise SummaryError(
                "Nenhuma página tem as palavras da pergunta. Reformule, escolha as páginas ou "
                "envie o documento inteiro."
            )
    elif unknown := set(pages) - {page.number for page in document.pages}:
        raise SummaryError(f"O documento não tem a {place(document.paged, [min(unknown)])}.")
    chosen = tuple(number for number in with_text if number in pages)
    if not chosen:
        raise SummaryError("As páginas escolhidas não têm texto.")
    whole, head, masked = mask(document, question, personal=personal)
    # Uma página pode ficar vazia se era só a continuação de um segredo.
    chosen = tuple(number for number in chosen if masked[number].text.strip())
    if not chosen:
        raise SummaryError("As páginas escolhidas não têm texto.")
    if sum(len(masked[number].text) for number in chosen) > MAX_CHARS:
        raise SummaryError("São páginas demais para uma pergunta só. Escolha menos páginas.")
    frame = Frame.new(document.paged)
    pieces = [Piece(number, masked[number]) for number in chosen]
    messages = [
        {"role": "system", "content": _SYSTEM.format(rules=frame.rules)},
        {"role": "user", "content": f"Pergunta: {head.text}\n\n{frame.wrap(pieces)}"},
    ]
    protected = (head, *(piece.outgoing for piece in pieces))
    return QuestionRequest(question, document, chosen, messages, whole, frame, protected)


async def answer(client: AIClient, model: str | None, request: QuestionRequest) -> Answer:
    """Um pedido só. Em falha levanta ``AIError``; em ``error.usage`` está o que foi cobrado."""
    result = await client.chat(request.messages, model=model, json_mode=True)
    data = parse_json(result)
    raw = data.get("afirmacoes") if isinstance(data, dict) else None
    said = data.get("encontrado") if isinstance(data, dict) else None
    if not isinstance(raw, list) and said is not False:
        raise AIResponseError("A resposta da IA não veio no formato esperado.", usage=result.usage)
    items = read_points(raw, request.outgoing, request.frame)
    sent = Sent(request.document, request.pages)
    checked = [check_point(item, sent) for item in items[:MAX_POINTS]]
    points = tuple(point for point in checked if point is not None)
    found = said is not False and bool(points)
    notes = list(reading_warnings(request.document))
    if unread := len(items) - len(points):
        notes.append(f"Afirmações ilegíveis ou a mais: {unread}.")
    return Answer(
        points,
        found,
        request.pages,
        result.usage,
        _message(request, points, found),
        tuple(notes),
        result.model,
    )


def _message(request: QuestionRequest, points: tuple[Point, ...], found: bool) -> str:
    sent = place(request.document.paged, request.pages)
    others = len(all_pages(request.document)) > len(request.pages)
    rest = " O resto do documento não foi consultado." if others else ""
    if not found:
        word = "páginas enviadas" if request.document.paged else "partes enviadas"
        text = f"Não encontrei nas {word}: {sent.partition(' ')[2]}.{rest}"
        if points:
            text += " Mesmo assim, a IA escreveu o que está abaixo; confira."
        return text
    if not any(point.proven for point in points):
        return f"A IA respondeu, mas nada tem trecho que comprove. Foi enviado: {sent}.{rest}"
    return f"Resposta com base em: {sent}.{rest}"
