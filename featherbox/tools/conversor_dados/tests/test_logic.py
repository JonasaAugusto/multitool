import pytest

from ..logic import DataError, ReadOptions, WriteOptions, convert, guess_format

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
