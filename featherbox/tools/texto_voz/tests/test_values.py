import random
import re
import time

import pytest

from ..rules import apply, scan
from ..values import RULES, feminine_noun


def read(text):
    return apply(text, scan(text, RULES))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("R$ 1.250,50", "mil duzentos e cinquenta reais e cinquenta centavos"),
        ("R$ 1.250,90", "mil duzentos e cinquenta reais e noventa centavos"),
        ("R$1.250,5", "mil duzentos e cinquenta reais e cinquenta centavos"),
        ("R$\u00a01.250,50", "mil duzentos e cinquenta reais e cinquenta centavos"),
        ("R$ 1", "um real"),
        ("R$ 0", "zero reais"),
        ("R$ 2,00", "dois reais"),
        ("R$ 0,01", "um centavo"),
        ("R$ 1.000.000,00", "um milhão de reais"),
        ("R$ 1.000.200", "um milhão e duzentos reais"),
        ("R$ 12 mil", "doze mil reais"),
        ("R$ 1 mil", "mil reais"),
        ("R$ 1 milhão", "um milhão de reais"),
        ("R$ 2,5 milhões", "dois vírgula cinco milhões de reais"),
        ("R$ 3 mi", "três milhões de reais"),
        ("R$ 5k", "cinco mil reais"),
        ("-R$ 30", "menos trinta reais"),
        ("R$ -30", "menos trinta reais"),
        ("US$ 10", "dez dólares"),
        ("€ 5,20", "cinco euros e vinte centavos"),
        ("10 €", "dez euros"),
        ("£ 2", "duas libras"),
        ("R$ 5,899", "cinco vírgula oitocentos e noventa e nove reais"),
        ("Custa R$ 10.", "Custa dez reais."),
        ("Custa R$ 10, à vista", "Custa dez reais, à vista"),
        ("R$", "R$"),
        ("R$ a combinar", "R$ a combinar"),
    ],
)
def test_money(text, expected):
    assert read(text) == expected


def test_change_keeps_position_and_original():
    text = "Pagou R$ 2,00 ontem"
    (change,) = scan(text, RULES)
    assert (change.kind, change.before, change.after) == ("dinheiro", "R$ 2,00", "dois reais")
    assert text[change.start : change.end] == "R$ 2,00"


DATE = "vinte e três de dezembro de dois mil e vinte e seis"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("23/12/2026", DATE),
        ("2026-12-23", DATE),
        ("23.12.2026", DATE),
        ("23-12-2026", DATE),
        ("23/12/26", "vinte e três de dezembro de vinte e seis"),
        ("01/05/1999", "primeiro de maio de mil novecentos e noventa e nove"),
        ("1º/05/2026", "primeiro de maio de dois mil e vinte e seis"),
        ("29/02/2028", "vinte e nove de fevereiro de dois mil e vinte e oito"),
        ("12/2026", "dezembro de dois mil e vinte e seis"),
        ("Edital nº 12/2026", None),
        ("nota 10/10", "nota dez barra dez"),
        ("05/06", "cinco de junho"),
        ("31/02/2026", "trinta e um barra zero dois barra dois mil e vinte e seis"),
        ("12/23/2026", "doze barra vinte e três barra dois mil e vinte e seis"),
        ("23/12/0999", "vinte e três barra doze barra zero nove nove nove"),
        ("1/2", "um meio"),
        ("3/4", "três quartos"),
        ("1 1/2", "um e um meio"),
        ("½", "um meio"),
        ("5/12", "cinco barra doze"),
        ("24/7", "vinte e quatro horas por dia, sete dias por semana"),
        ("1,2,3", "um, dois, três"),
    ],
)
def test_dates_and_fractions(text, expected):
    if expected is None:
        assert "doze barra dois mil e vinte e seis" in read(text)
    else:
        assert read(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("às 14h30", "às catorze e trinta"),
        ("às 14:30", "às catorze e trinta"),
        ("Das 9h15", "Das nove e quinze"),
        ("a partir das 9h15", "a partir das nove e quinze"),
        ("à 1h30", "à uma e trinta"),
        ("às 14h", "às catorze horas"),
        ("às 14:00", "às catorze horas"),
        ("às 8h05", "às oito e cinco"),
        ("21h", "vinte e uma horas"),
        ("0h", "zero hora"),
        ("48h", "quarenta e oito horas"),
        ("14hs", "catorze horas"),
        ("2h30", "duas horas e trinta minutos"),
        ("2h 5min", "duas horas e cinco minutos"),
        ("2h30min10s", "duas horas, trinta minutos e dez segundos"),
        ("25min30s", "vinte e cinco minutos e trinta segundos"),
        ("1h01", "uma hora e um minuto"),
        ("1h", "uma hora"),
        ("14:30:05", "catorze horas, trinta minutos e cinco segundos"),
        ("25:99", "vinte e cinco, noventa e nove"),
        ("2:1", "dois a um"),
        ("10h-12h", "dez horas a doze horas"),
        ("10h – 12h30", "dez horas a doze horas e trinta minutos"),
        ("14:00-15:30", "catorze horas a quinze horas e trinta minutos"),
        ("1-2h", "uma a duas horas"),
    ],
)
def test_times(text, expected):
    assert read(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12,5%", "doze vírgula cinco por cento"),
        ("100 %", "cem por cento"),
        ("-3%", "menos três por cento"),
        ("5%-10%", "cinco por cento a dez por cento"),
        ("1 km", "um quilômetro"),
        ("1,5 km", "um vírgula cinco quilômetro"),
        ("80 km/h", "oitenta quilômetros por hora"),
        ("10 m²", "dez metros quadrados"),
        ("10 m2", "dez metros quadrados"),
        ("-3 °C", "menos três graus Celsius"),
        ("30ºC", "trinta graus Celsius"),
        ("40°", "quarenta graus"),
        ("16 GB", "dezesseis gigabytes"),
        ("220 V", "duzentos e vinte volts"),
        ("200 g", "duzentos gramas"),
        ("2 t", "duas toneladas"),
        ("2,5 t", "duas vírgula cinco toneladas"),
        ("200 mil t", "duzentas mil toneladas"),
        ("1/2 kg", "um meio quilo"),
        ("3/4 kg", "três quartos de quilo"),
        ("30 min", "trinta minutos"),
        ("R$ 5,50/kg", "cinco reais e cinquenta centavos por quilo"),
        ("em 2x de R$ 50", "em duas vezes de cinquenta reais"),
    ],
)
def test_measures(text, expected):
    assert read(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1º", "primeiro"),
        ("2ª", "segunda"),
        ("1.000º", "milésimo"),
        ("6ª-feira", "sexta-feira"),
        ("1° lugar", "primeiro lugar"),
        ("§ 3º", "parágrafo terceiro"),
        ("§ único", "parágrafo único"),
        ("art. 5º", "artigo quinto"),
        ("Art. 5º, § 2º", "Artigo quinto, parágrafo segundo"),
        ("século XXI", "século vinte e um"),
        ("séculos V e XX", "séculos quinto e vinte"),
        ("Dom Pedro II", "Dom Pedro segundo"),
        ("Pedro I", "Pedro primeiro"),
        ("Elizabeth II", "Elizabeth segunda"),
        ("João XXIII", "João vinte e três"),
        ("João Paulo II", "João Paulo segundo"),
        ("Papa João V. Silva", "Papa João V. Silva"),
        ("capítulo IV", "capítulo quatro"),
        ("CAPÍTULO IV", "CAPÍTULO quatro"),
        ("II Guerra Mundial", "Segunda Guerra Mundial"),
        ("I", "I"),
        ("MIL", "MIL"),
        ("vitamina C", "vitamina C"),
        ("tipo C", "tipo C"),
        ("capítulo IIII", "capítulo IIII"),
    ],
)
def test_ordinals_and_romans(text, expected):
    assert read(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(11) 5555-0136", "onze, cinco cinco cinco cinco, zero um três meia"),
        ("(11) 5555 0136", "onze, cinco cinco cinco cinco, zero um três meia"),
        (
            "+55 11 95555-0136",
            "mais cinquenta e cinco, onze, nove cinco cinco cinco cinco, zero um três meia",
        ),
        ("5555-0136", "cinco cinco cinco cinco, zero um três meia"),
        ("0800 123 4567", "zero oitocentos, um dois três, quatro cinco meia sete"),
        ("01310-100", "zero um três um zero, um zero zero"),
        ("123.456.789-09", "um dois três, quatro cinco seis, sete oito nove, zero nove"),
        (
            "12.345.678/0001-95",
            "um dois, três quatro cinco, seis sete oito, zero zero zero um, nove cinco",
        ),
        ("CPF 12345678909", "CPF um dois três quatro cinco seis sete oito nove zero nove"),
        (
            "0001234-56.2026.8.26.0100",
            "zero zero zero um dois três quatro, cinco seis, dois zero dois seis, oito, dois seis, "
            "zero um zero zero",
        ),
        ("12-34-56", "um dois, três quatro, cinco seis"),
    ],
)
def test_phones_and_documents(text, expected):
    assert read(text) == expected


@pytest.mark.parametrize(
    "word",
    "pessoas casas mulheres mães vezes noites partes viagem viagens cidade cidades opção opções "
    "sessões revista horas fotos".split(),
)
def test_feminine_noun(word):
    assert feminine_noun(word) and feminine_noun(word.upper())


@pytest.mark.parametrize(
    "word",
    "dia dias problema problemas sistemas programas temas mapas planetas gramas corações "
    "motoristas reais livros para".split(),
)
def test_masculine_noun(word):
    assert not feminine_noun(word)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2 pessoas", "duas pessoas"),
        ("200 casas", "duzentas casas"),
        ("2 dias", "dois dias"),
        ("2 problemas", "dois problemas"),
        ("2 mapas", "dois mapas"),
        ("21 mulheres", "vinte e uma mulheres"),
        ("1 casa", "uma casa"),
        ("2 a 3 pessoas", "duas a três pessoas"),
        ("1-2 vezes", "uma a duas vezes"),
        ("2 mil pessoas", "duas mil pessoas"),
        ("2 milhões de pessoas", "dois milhões de pessoas"),
        ("página 2 da lista", "página dois da lista"),
        ("2 para cada", "dois para cada"),
        ("às 2 da tarde", "às duas da tarde"),
        ("às 2 horas", "às duas horas"),
    ],
)
def test_agreement(text, expected):
    assert read(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.250", "mil duzentos e cinquenta"),
        ("3,14", "três vírgula catorze"),
        ("3.14", "três ponto catorze"),
        ("1,250.50", "um vírgula duzentos e cinquenta ponto cinquenta"),
        ("v2.10.3", "versão dois ponto dez ponto três"),
        ("192.168.0.1", "cento e noventa e dois ponto cento e sessenta e oito ponto zero ponto um"),
        (
            "192.168.100.200",
            "cento e noventa e dois ponto cento e sessenta e oito ponto cem ponto duzentos",
        ),
        ("Lei 8.078/90", "Lei oito mil e setenta e oito barra noventa"),
        ("2020-2026", "dois mil e vinte a dois mil e vinte e seis"),
        ("007", "zero zero sete"),
        ("-5", "menos cinco"),
        ("1 mil", "mil"),
        ("art. 10", "artigo dez"),
        ("nº 7", "número sete"),
        ("5G", "cinco G"),
        ("H2O", "H dois O"),
        ("COVID-19", "COVID-dezenove"),
        ("1½", "um e um meio"),
        ("5²", "cinco ao quadrado"),
        ("10x15 cm", "dez por quinze centímetros"),
        ("10 x 15 x 20 cm", "dez por quinze por vinte centímetros"),
        ("5-10 km", "cinco a dez quilômetros"),
        ("5-10%", "cinco a dez por cento"),
        ("R$ 10\n20", "dez reais\nvinte"),
        ("1" * 16, " ".join(["um"] * 16)),
        ("٣ laranjas", "٣ laranjas"),
        ("sem número algum: ção ® 漢字 🙂", "sem número algum: ção ® 漢字 🙂"),
        ("", ""),
    ],
)
def test_numbers(text, expected):
    assert read(text) == expected


PARAGRAPH = (
    "Em 23/12/2026, às 14h30, 2 pessoas pagaram R$ 1.250,50, com 12,5% de desconto.\n"
    "O prazo vai de 05/01 a 31/01/2027; a loja (sala 21, 3º andar) abre das 9h às 18h."
)


def test_whole_paragraph():
    assert read(PARAGRAPH) == (
        "Em vinte e três de dezembro de dois mil e vinte e seis, às catorze e trinta, duas pessoas "
        "pagaram mil duzentos e cinquenta reais e cinquenta centavos, com doze vírgula cinco por "
        "cento de desconto.\n"
        "O prazo vai de cinco de janeiro a trinta e um de janeiro de dois mil e vinte e sete; "
        "a loja (sala vinte e um, terceiro andar) abre das nove horas às dezoito horas."
    )


def test_reading_the_result_again_changes_nothing():
    assert scan(read(PARAGRAPH), RULES) == []


def test_no_digit_is_left_and_other_text_never_disappears():
    generator = random.Random(9)
    pieces = [
        "1", "23", "004", "2026", "1.250", "R$ ", "%", "/", ":", "-", ",", ".", "h", " ", "\n", "º",
        "kg", "(", ")", "às ", "XII", "x", "½", "€", "@", "<b>", "ção", "§", "²", "+55 ", "9" * 17,
    ]  # fmt: skip
    for _ in range(3000):
        text = "".join(generator.choices(pieces, k=generator.randint(1, 12)))
        changes = scan(text, RULES)
        spoken = apply(text, changes)
        assert not re.search("[0-9]", spoken), text
        assert all(change.after.strip() for change in changes), text
        for kept in ("@", "<b>", "ção", "\n"):
            assert spoken.count(kept) == text.count(kept), text


@pytest.mark.parametrize(
    "piece", ["1.", "R$ ", "9", "9 ", "1,", "1-", "12:30:", "1/", "XVI ", "R$ 1.", "a", "10h ", "("]
)
def test_hostile_text_does_not_hang(piece):
    text = (piece * 200_000)[:200_000]
    start = time.perf_counter()
    apply(text, scan(text, RULES))
    assert time.perf_counter() - start < 5
