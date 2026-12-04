import asyncio
import io
import zipfile

import pytest

from featherbox.tools.qr_batch import logic, payloads
from featherbox.ui import dialogs

UUID = "123e4567-e12b-12d1-a456-426655440000"
# Exemplo publicado no Manual do BR Code / Pix do Banco Central.
BCB_EXAMPLE = (
    "00020126580014br.gov.bcb.pix0136123e4567-e12b-12d1-a456-426655440000"
    "5204000053039865802BR5913Fulano de Tal6008BRASILIA62070503***63041D3D"
)


def _parse(payload):
    fields, index = {}, 0
    while index < len(payload):
        code, size = payload[index : index + 2], int(payload[index + 2 : index + 4])
        fields[code] = payload[index + 4 : index + 4 + size]
        assert len(fields[code]) == size
        index += 4 + size
    return fields


def test_crc16_reference_values():
    assert payloads.crc16(b"123456789") == 0x29B1
    assert payloads.crc16(b"") == 0xFFFF


def test_pix_matches_central_bank_example():
    assert payloads.pix(UUID, "Fulano de Tal", "BRASILIA") == BCB_EXAMPLE


def test_pix_amount_txid_description_and_accents():
    code = payloads.pix(
        "Pix@Exemplo.com",
        "João da Conceição Araújo Filho",
        "São José dos Campos",
        amount="R$ 1.234,5",
        txid="PEDIDO42",
        description="Camisa nº 2",
    )
    fields = _parse(code)
    assert fields["54"] == "1234.50"
    assert fields["59"] == "Joao da Conceicao Araujo" and len(fields["59"]) <= 25
    assert fields["60"] == "Sao Jose dos Ca"
    assert _parse(fields["26"]) == {
        "00": "br.gov.bcb.pix",
        "01": "pix@exemplo.com",
        "02": "Camisa no 2",
    }
    assert _parse(fields["62"]) == {"05": "PEDIDO42"}
    assert code[-4:] == f"{payloads.crc16(code[:-4].encode()):04X}" and code.isascii()


@pytest.mark.parametrize(
    "key,kind,expected",
    [
        ("529.982.247-25", "auto", "52998224725"),
        ("52998224725", "cpf", "52998224725"),
        ("11.222.333/0001-81", "auto", "11222333000181"),
        ("12.ABC.345/01DE-35", "cnpj", "12ABC34501DE35"),
        ("+55 (11) 91234-5678", "auto", "+5511912345678"),
        ("11912345678", "telefone", "+5511912345678"),
        ("5511912345678", "telefone", "+5511912345678"),
        ("55912345678", "telefone", "+5555912345678"),  # DDD 55
        (UUID.upper(), "auto", UUID),
    ],
)
def test_pix_keys(key, kind, expected):
    assert payloads.pix_key(key, kind) == expected


@pytest.mark.parametrize(
    "key,kind",
    [
        ("", "auto"),
        ("11912345678", "auto"),  # ambíguo: CPF ou telefone
        ("52998224724", "cpf"),
        ("11111111111", "cpf"),
        ("11222333000180", "cnpj"),
        ("9999", "telefone"),
        ("sem-arroba", "email"),
        ("abc", "auto"),
        ("x", "outro"),
    ],
)
def test_pix_bad_keys(key, kind):
    with pytest.raises(payloads.PayloadError):
        payloads.pix_key(key, kind)


@pytest.mark.parametrize(
    "text,expected", [("", ""), ("10", "10.00"), ("0,01", "0.01"), ("2.5", "2.50")]
)
def test_amounts(text, expected):
    assert payloads.pix_amount(text) == expected


@pytest.mark.parametrize("text", ["0", "-1", "1.234", "1,234", "abc", "1e3", "99999999999"])
def test_bad_amounts(text):
    with pytest.raises(payloads.PayloadError):
        payloads.pix_amount(text)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"name": ""},
        {"city": " "},
        {"txid": "com espaço"},
        {"txid": "x" * 26},
        {"description": "y" * 80},
    ],
)
def test_pix_bad_fields(kwargs):
    values = {"key": UUID, "name": "Fulano", "city": "Cidade", **kwargs}
    with pytest.raises(payloads.PayloadError):
        payloads.pix(**values)


def test_wifi():
    assert payloads.wifi('Rede;"A"', r"s:e,n\ha1") == (r"WIFI:T:WPA;S:Rede\;\"A\";P:s\:e\,n\\ha1;;")
    assert payloads.wifi("Livre", security="nopass", hidden=True) == (
        "WIFI:T:nopass;S:Livre;H:true;;"
    )
    for args in (("", "12345678"), ("r", "curta"), ("r" * 33, "12345678"), ("r", "x", "nopass")):
        with pytest.raises(payloads.PayloadError):
            payloads.wifi(*args)


def test_vcard():
    card = payloads.vcard("Ana Maria Souza", company="A; B, C", note="l1\nl2")
    assert "N:Souza;Ana Maria;;;\r\n" in card
    assert "ORG:A\\; B\\, C\r\n" in card and "NOTE:l1\\nl2\r\n" in card
    assert "N:;Cher;;;" in payloads.vcard("Cher")
    for kwargs in ({"email": "x"}, {"phone": "abc"}, {"url": "a b"}):
        with pytest.raises(payloads.PayloadError):
            payloads.vcard("Ana", **kwargs)
    with pytest.raises(payloads.PayloadError):
        payloads.vcard("  ")


def test_render():
    assert logic.render("olá").startswith(b"\x89PNG")
    assert b"<svg" in logic.render("x", "svg")
    for args in (("x", "gif"), ("x" * 5000, "png")):
        with pytest.raises(payloads.PayloadError):
            logic.render(*args)


@pytest.mark.parametrize("kind", logic.KINDS)
def test_templates_generate_without_errors(tmp_path, kind):
    path = tmp_path / "modelo.csv"
    path.write_bytes(logic.template(kind))
    result = logic.batch(kind, logic.read_csv(path, kind))
    assert result.count == len(logic.read_csv(path, kind)) and not result.errors


def test_batch_with_errors_and_report(tmp_path):
    path = tmp_path / "pix.csv"
    path.write_bytes(
        (
            "Chave;Nome;Cidade;Valor;Arquivo\r\n"
            "pix@exemplo.com;José;São Paulo;5,00;=HYPERLINK(1)\r\n"
            "\r\n"
            "errada;José;São Paulo;;\r\n"
            "pix@exemplo.com;José;São Paulo;;=HYPERLINK(1)\r\n"
        ).encode("cp1252")
    )
    result = logic.batch("pix", logic.read_csv(path, "pix"), "svg")
    assert result.count == 2 and result.errors[0].startswith("linha 4:")
    with zipfile.ZipFile(io.BytesIO(result.data)) as archive:
        names = archive.namelist()
        report = archive.read("relatorio.csv").decode("utf-8-sig")
    assert names == ["001-_HYPERLINK(1).svg", "003-_HYPERLINK(1).svg", "relatorio.csv"]
    assert "pix_copia_e_cola" in report and "000201" in report and "Jose" in report


def test_wifi_report_has_no_password(tmp_path):
    path = tmp_path / "w.csv"
    path.write_text("ssid,senha\nCasa,segredo-123\n", "utf-8")
    result = logic.batch("wifi", logic.read_csv(path, "wifi"))
    with zipfile.ZipFile(io.BytesIO(result.data)) as archive:
        assert b"segredo" not in archive.read("relatorio.csv")


@pytest.mark.parametrize("content", [b"", b"ssid;senha\n", b"outra;coluna\n1;2\n", b"PK\x00\x01"])
def test_bad_csv(tmp_path, content):
    path = tmp_path / "x.csv"
    path.write_bytes(content)
    with pytest.raises(payloads.PayloadError):
        logic.read_csv(path, "wifi")


def test_page(qtbot, tool_context, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def wait():
        loop.run_until_complete(asyncio.wait([page.task]))
        loop.run_until_complete(asyncio.sleep(0))

    ctx = tool_context("qr_batch")
    page = ctx.app.registry.page_class("qr_batch")(ctx)
    qtbot.addWidget(page)
    page.generate()
    assert "SSID" in page.status.text() and ctx.app.trash.count_pending() == 0
    page.fields["wifi"]["ssid"].setText("Casa")
    page.fields["wifi"]["senha"].setText("segredo-123")
    page.generate()
    assert ctx.app.trash.count_pending() == 1 and page.code.toPlainText() == ""
    assert "Casa" not in page.save.artifact.name

    page.apply_params({"tipo": "pix", "valor": "9,90"})
    assert page.kind() == "pix" and not page.save.isEnabled()
    for column, text in (("chave", UUID), ("nome", "Fulano"), ("cidade", "Cidade")):
        page.fields["pix"][column].setText(text)
    page.format.setCurrentIndex(1)
    page.generate()
    assert "54049.90" in page.code.toPlainText() and not page.preview.pixmap().isNull()
    target = tmp_path / "pix.svg"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save.save() == target and b"<svg" in target.read_bytes()

    page.make_template()
    assert page.batch_save.artifact.name == "modelo-pix.csv"
    csv_file = tmp_path / "lote.csv"
    csv_file.write_bytes(logic.template("pix"))
    page.run_batch(csv_file)
    wait()
    assert page.batch_save.artifact.name.endswith(".zip")
    assert "2 código(s)" in page.batch_status.text()
    csv_file.write_text("nada\n1\n", "utf-8")
    page.run_batch(csv_file)
    wait()
    assert "Faltam colunas" in page.batch_status.text() and not page.batch_save.isEnabled()
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)
