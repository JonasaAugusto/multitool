import time

import pytest

from .. import checks


@pytest.mark.parametrize(
    "before,after",
    [
        ("Cadê o relatório? Já pedi mil vezes!", "Oi! Consegue me mandar o relatório? Já pedi."),
        (
            "Você não mandou o relatório até agora. Preciso disso hoje às 15h.",
            "Oi, tudo bem? Ainda não recebi o relatório. Preciso dele hoje às 15:00, pode ser?",
        ),
        ("CADÊ O DINHEIRO? ME PAGA LOGO", "Oi! Pode me pagar, por favor?"),
        (
            "João, isso está uma bagunça. Arruma até sexta-feira.",
            "Oi, João! Isso ficou um pouco confuso. Consegue arrumar até sexta?",
        ),
        ("Quero duas cópias do contrato amanhã.", "Consegue 2 cópias do contrato amanhã?"),
        ("Que demora! Espero há 3 dias.", "Bom dia! Espero há três dias. Alguma novidade?"),
        ("Não concordo, é ridícula.", "Eu não concordo; acho que dá para melhorar."),
        ("Me liga agora.", "Se puder, me liga? Boa semana!"),
        ("São R$ 1.500,00 e não R$ 1.200,00.", "É R$ 1.500 e não R$ 1.200."),
        ("Manda https://x.com/a pra Ana já", "Você pode mandar https://x.com/a para a Ana?"),
        ("Se você não pagar, eu cancelo.", "Se você não pagar, vou precisar cancelar."),
        ("Isso não é comigo, fala com o RH", "O melhor é falar com o RH. Não é comigo."),
        ("Ficou péssimo, ninguém entendeu nada", "Ficou confuso e ninguém entendeu bem."),
        ("Atrasado, Carlos? Fica difícil.", "Carlos, notei um atraso. Fica difícil para mim."),
        ("Pago vinte e duas parcelas", "Vou pagar 22 parcelas"),
    ],
)
def test_change_of_tone_only_has_no_alert(before, after):
    assert checks.rewrite_alerts(before, after) == ()


@pytest.mark.parametrize(
    "before,after,expected",
    [
        ("Entrego às 15h", "Entrego às 16h", "Número: saiu 15h; entrou 16h"),
        ("O valor é mil reais", "O valor é cem reais", "saiu 1000; entrou 100"),
        ("Pago dois meses", "Pago três meses", "saiu 2; entrou 3"),
        ("Dia 10/02/2026", "Dia 11/02/2026", "saiu 10/02/2026; entrou 11/02/2026"),
        ("Pague 500 à Ana e 300 ao Beto", "Pague 300 à Ana e 500 ao Beto", "mudaram de ordem"),
        ("Veja https://a.com/x.", "Veja isso", "saiu https://a.com/x."),
        ("Escreva para ana@x.com", "Escreva para bia@x.com", "saiu ana@x.com; entrou bia@x.com"),
        ("Abra o plano.pdf", "Abra o arquivo", "saiu plano.pdf"),
        ("Não aceito", "Aceito", "tirou negação"),
        ("Ninguém aprovou", "Alguém aprovou", "tirou negação"),
        ("Vou com você", "Vou sem você", "acrescentou negação"),
        ("Não vou pagar, mas vou entregar", "Vou pagar, mas não vou entregar", "mudou de lugar"),
        ("Pago 500 reais", "Pago 500 dólares", "saiu reais; entrou dólares"),
        ("Fica R$ 20", "Fica US$ 20", "saiu reais; entrou dólares"),
        ("É 5%", "É 5", "saiu %"),
        ("Entrego em 5 dias", "Entrego em 5 semanas", "saiu dias; entrou semanas"),
        ("Uma semana basta", "Um mês basta", "saiu semanas; entrou meses"),
        ("Te vejo na segunda", "Te vejo na terça", "saiu segunda; entrou terça"),
        ("Entrego em março", "Entrego em maio", "saiu março; entrou maio"),
        ("Falei com a Ana", "Falei com a Carla", "Nome: saiu Ana; entrou Carla"),
        ("Preciso da nota", "Oi, Marcos! Preciso da nota", "Nome: entrou Marcos"),
        ("Pode usar.\nAna", "Pode usar.\nBia", "saiu Ana; entrou Bia"),
        ("Fale com o Sr. Silva", "Fale com ele", "saiu Silva"),
        ("Se atrasar, há multa", "Tudo certo", "saiu se / caso, multa"),
        ("Entrego até sexta", "Entrego sexta", "saiu até (prazo)"),
        ("Chego antes das 8h", "Chego depois das 8h", "saiu antes de; entrou depois de"),
        ("Entrego até 15h", "Entrego 15h", "saiu até (prazo)"),
        ("São 90 reais por mês", "São 90 reais por ano", "saiu por mês; entrou por ano"),
        ("Aceito se incluir o frete", "Aceito", "saiu se / caso"),
        ("O frete é por sua conta", "O frete é por minha conta", "entrou por minha conta"),
        ("Aceito, desde que assine", "Aceito", "saiu desde que"),
        ("Fale comigo", "Fale comigo. Garanto desconto", "entrou desconto, garantia"),
        ("detalhe " * 50, "resumo", "bem mais curta"),
        ("oi", "palavra " * 40, "bem mais longa"),
    ],
)
def test_change_of_fact_is_reported(before, after, expected):
    assert expected in "\n".join(checks.rewrite_alerts(before, after))


def test_long_list_is_cut_and_says_so():
    before = " ".join(str(number) for number in range(100, 112))
    assert "e mais 7" in checks.rewrite_alerts(before, "nada")[0]


def test_text_copied_from_the_style():
    style = "Fala, time! Passando para lembrar que o churrasco é no sábado, na casa do Beto."
    copied = "Oi! Passando para lembrar que o churrasco é no sábado."
    assert "churrasco" in checks.copied_from_style(copied, style, "oi")
    assert checks.copied_from_style(copied, style, copied) is None  # já estava na mensagem
    assert checks.copied_from_style("Fala, time! Passando para avisar.", style, "oi") is None


@pytest.mark.parametrize(
    "piece", ["a", "a.", "a-", "a@", "não ", "Ana, ", "1.", "até o ", "“", " "]
)
def test_hostile_text_is_quick(piece):
    text = piece * (8000 // len(piece))
    start = time.perf_counter()
    checks.rewrite_alerts(text, text + "x")
    checks.unquote_missing(text, text)
    checks.find_excerpt(text, text[:4000] + "?")
    assert time.perf_counter() - start < 5


@pytest.mark.parametrize(
    "before,after,expected",
    [
        ("Comprei a azul", "Comprei a vermelha", (("azul",), ("vermelha",))),
        ("CADÊ O DINHEIRO?", "Oi! Cadê o dinheiro?", ((), ())),
        ("Falei com a Ana no RH", "Falei com o Beto no TI", (("Ana", "RH"), ("Beto", "TI"))),
        ("Veja https://a.com/x 15", "Veja", ((), ())),  # link e número têm aviso próprio
        ("Quero o meu", "Quero o seu", (("meu",), ("seu",))),
        ("Ele pagou", "Ela pagou", (("Ele",), ("Ela",))),
    ],
)
def test_words_that_changed(before, after, expected):
    assert checks.content_words(before, after) == expected
