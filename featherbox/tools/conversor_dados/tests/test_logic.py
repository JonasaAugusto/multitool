import tomllib

import pytest

from .. import logic, writers
from ..logic import FORMATS, DataError, ReadOptions, WriteOptions, convert, guess_format

SAMPLES = {
    "json": '{"nome": "Ação 😀", "preco": 1.10, "id": 9007199254740993, "nada": null,'
    ' "tags": ["a", 1], "sub": {"vazio": {}, "um": ["x"]}}',
    "yaml": "# nota\nnome: Ação 😀\ndia: 2026-12-23\nnada: ~\nlista:\n"
    "- a: 1\n  b: .nan\n- {b: no}\n",
    "toml": '# nota\nt = "Ação 😀"\nd = 2026-12-23T10:00:00.1234567Z\nh = 07:32:00\nn = 0x1F\n'
    "[[item]]\na = 1.50\n[[item]]\na = inf\n",
    "csv": 'nome,código,conta\r\nAção 😀,0123,=1+1\r\n,"a,""b""",x\r\n',
    "xml": '<?xml version="1.0"?><!-- nota --><loja id="1"><item cor="azul">Ação 😀</item>'
    "<item>b</item><vazio/>texto</loja>",
}


def found(result):
    return {notice.code: (notice.loss, notice.count, notice.path) for notice in result.notices}


@pytest.mark.parametrize(
    ("name", "text", "fmt"),
    [
        ("dados.JSON", "", "json"),
        ("a.yml", "{}", "yaml"),
        ("C:\\pasta.xml\\a.tsv", "", "csv"),
        ("sem", ' \ufeff{"a": 1}', "json"),
        ("", "[1, 2]", "json"),
        ("", "[servidor]\nporta = 1", None),
        ("", "[[servidor]]", None),
        ("", "{a: 1}", None),
        ("a.txt", "<?xml version='1.0'?><a/>", "xml"),
        ("a.txt", "a < b", None),
        ("", "", None),
    ],
)
def test_guess_format(name, text, fmt):
    assert guess_format(name, text) == fmt


def test_notices_of_both_sides_come_grouped_with_losses_first():
    result = convert(SAMPLES["yaml"], "yaml", "toml")
    assert found(result) == {
        "comentario": (True, 1, ""),
        "nulo-omitido": (True, 1, "nada"),
        "texto-sem-aspas": (False, 1, "lista[1].b"),
    }
    assert [notice.loss for notice in result.notices] == [True, True, False]
    assert result.has_loss
    assert (result.source, result.target) == ("yaml", "toml")


def test_options_reach_the_reader_and_the_writer():
    result = convert(
        "a;b\n1;2\n", "csv", "json", ReadOptions(detect_types=True), WriteOptions(indent=0)
    )
    assert result.text == '[{"a": 1, "b": 2}]\n'
    assert not result.has_loss


def test_bytes_and_text_give_the_same_result():
    data = SAMPLES["json"]
    assert convert(data.encode("utf-16"), "json", "yaml") == convert(data, "json", "yaml")


def test_same_format_formats_the_data_with_the_same_notices():
    assert convert('{"b":1.10,"a":[]}', "json", "json").text == '{\n  "b": 1.10,\n  "a": []\n}\n'
    assert found(convert("a: 1 # nota", "yaml", "yaml")) == {"comentario": (True, 1, "")}


def test_unknown_target_is_a_programming_error():
    with pytest.raises(ValueError, match="formato"):
        convert("{}", "json", "ini")


def test_refusal_brings_the_reason():
    with pytest.raises(DataError, match="lista de objetos"):
        convert('{"a": 1}', "json", "csv")


# Conferência


@pytest.mark.parametrize("fmt", FORMATS)
def test_changed_digit_is_never_delivered(monkeypatch, fmt):
    render = writers.render
    monkeypatch.setattr(writers, "render", lambda *args: render(*args).replace("12345", "12346"))
    data = '[{"nome": "a", "valor": 12345}]'
    with pytest.raises(DataError, match=r"diferença em .*valor; nada foi gerado"):
        convert(data, "json", fmt)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"b": 1.10', '"b": 1.1000001'),
        ('"b": 1.10', '"b": "1.10"'),
        ('"b": 1.10', '"c": 1.10'),
        ('"d": 2', '"d": 2.0'),
        ('"d": 2', '"d": 2, "e": 3'),
        ("[true, null]", "[true]"),
        ("[true, null]", "[true, false]"),
        ('"b": 1.10, "d": 2', '"d": 2, "b": 1.10'),
        ("}", ""),
    ],
)
def test_any_change_in_the_text_is_noticed(monkeypatch, old, new):
    data = '{"a": [true, null], "b": 1.10, "d": 2}'
    assert convert(data, "json", "json", write=WriteOptions(indent=0)).text == data + "\n"
    render = writers.render
    monkeypatch.setattr(writers, "render", lambda *args: render(*args).replace(old, new))
    with pytest.raises(DataError, match="nada foi gerado"):
        convert(data, "json", "json", write=WriteOptions(indent=0))


def test_change_made_before_writing_without_a_notice_is_noticed(monkeypatch):
    monkeypatch.setattr(writers, "prepare", lambda *_: ({"a": "outro"}, ()))
    with pytest.raises(DataError, match="diferença em a; nada foi gerado"):
        convert('{"a": "x"}', "json", "yaml")


def test_same_moment_and_number_in_another_spelling_are_not_a_difference():
    data = "a: 2026-12-23T10:00:00.500Z\nb: 2026-12-23 10:00:00-00:00\nc: 1e3\nd: -0\n"
    result = convert(data, "yaml", "toml").text
    assert tomllib.loads(result)["a"].microsecond == 500_000
    assert convert(result, "toml", "yaml")


def test_result_larger_than_the_reading_limit_is_still_checked():
    data = "[" * 90 + ",".join(["1"] * 60_000) + "]" * 90
    result = convert(data, "json", "json")
    assert len(result.text) > 10_000_000
    with pytest.raises(DataError, match="limite de 20 MB"):
        convert(data, "json", "json", write=WriteOptions(indent=8))


def test_result_deeper_than_the_limit_is_refused_with_the_reason():
    data = "[" * 100 + "1" + "]" * 100
    with pytest.raises(DataError, match="níveis"):
        convert(data, "json", "xml")


def test_detect_format_refuses_doubt():
    assert logic.detect_format("a.yml", b"a: 1") == "yaml"
    assert logic.detect_format("", b'{"a": 1}') == "json"
    with pytest.raises(DataError, match="reconhecer o formato"):
        logic.detect_format("", b"a: 1")


def test_read_file_stops_at_the_limit(tmp_path):
    path = tmp_path / "a.csv"
    path.write_bytes(b"a\r\n1\r\n")
    assert logic.read_file(path) == b"a\r\n1\r\n"
    path.write_bytes(b"a" * (logic.MAX_BYTES + 1))
    with pytest.raises(DataError, match="5 MB"):
        logic.read_file(path)


def test_describe_separates_loss_from_form_and_shortens_huge_keys():
    loss = logic.convert('{"a": null, "b": 1}', "json", "toml").notices[0]
    assert logic.describe(loss).startswith("Perda: ")
    assert "vezes" not in logic.describe(loss) and logic.describe(loss).endswith(". Onde: a")
    notice = logic.Notice(False, "x", "Mudou", "k" * 10_000, 3)
    assert logic.describe(notice).startswith("Aviso: Mudou (3 vezes). Onde: kkk")
    assert len(logic.describe(notice)) < 400
