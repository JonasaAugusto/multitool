"""Autoteste de fumaça, usado para validar o executável gerado.

    Featherbox.exe --autoteste <pasta-de-saida>

Usa uma pasta de dados temporária (nunca os dados reais), percorre as telas sem exibir a janela,
exercita as bibliotecas das ferramentas com arquivos gerados na hora, usa apenas um servidor HTTP
local e grava relatorio.json e capturas de tela na pasta indicada. O que faltou testar aparece no
relatório em "nao_testados", com o motivo: não reprova, mas também não conta como aprovado.

Modelos reais (opcionais, nada é baixado): FEATHERBOX_TESTE_MODELO (pasta do modelo da busca) e
FEATHERBOX_TEST_WHISPER_MODEL com FEATHERBOX_TEST_WHISPER_AUDIO (transcrição na CPU). Os das
ferramentas com processo separado estão em selftest_processos.py.
FEATHERBOX_TESTE_YOUTUBE (link de um vídeo) baixa o áudio de verdade, pela internet.
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import sys
import tempfile
import threading
import wave
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Nada disto pode ser importado antes de o usuário abrir a ferramenta ou o recurso que precisa.
HEAVY_MODULES = (
    # núcleo, sob demanda
    "httpx",
    "requests",
    "httplib2",
    "googleapiclient",
    "google_auth_oauthlib",
    "qt_material",
    "numpy",
    "onnxruntime",
    "sentencepiece",
    # ferramentas
    "apscheduler",
    "segno",
    "PIL",
    "pypdf",
    "pypdfium2",
    "docx",
    "lxml",
    "reportlab",
    "markdown_it",
    "tinytag",
    "rapidocr",
    "cv2",
    "shapely",
    "pyclipper",
    "omegaconf",
    "ctranslate2",
    "tokenizers",
    "yt_dlp",
    "yt_dlp_ejs",
    "tldextract",
    "confusable_homoglyphs",
    "yaml",
    "tomli_w",
    "jwt",
    "pptx",
    "xlsxwriter",
)


class Partial(str):
    """Detalhe de uma etapa que passou sem testar tudo: ``untested`` diz o que faltou e por quê."""

    untested: dict[str, str]

    def __new__(cls, detail: str, untested: dict[str, str]):
        self = super().__new__(cls, detail)
        self.untested = untested
        return self


def memory_mb() -> dict[str, float]:
    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t)
            for name in (
                "peak_working_set",
                "working_set",
                "peak_paged",
                "paged",
                "peak_nonpaged",
                "nonpaged",
                "pagefile",
                "peak_pagefile",
                "private",
            )
        ]

    kernel32 = ctypes.WinDLL("kernel32")
    psapi = ctypes.WinDLL("psapi")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    counters = Counters(cb=ctypes.sizeof(Counters))
    psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    return {
        "working_set": round(counters.working_set / 1048576, 1),
        "privada": round(counters.private / 1048576, 1),
    }


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


def _probe_whisper(queue, options) -> None:
    """Roda no processo filho: carrega as bibliotecas nativas da transcrição, sem modelo."""
    try:
        import ctranslate2
        import tokenizers

        from featherbox_kit.transcription import engine

        engine.mel_filters(128)
        kinds = sorted(ctranslate2.get_supported_compute_types("cpu"))
        queue.put(
            (
                "done",
                f"ctranslate2 {ctranslate2.__version__} (CPU: {', '.join(kinds)}), "
                f"tokenizers {tokenizers.__version__}",
            )
        )
    except Exception as error:
        queue.put(("error", f"{type(error).__name__}: {error}"))


def _images_and_ocr(work: Path) -> str:
    from PIL import Image, ImageDraw, ImageFont

    from featherbox.tools.color_palette import logic as palette
    from featherbox.tools.diff_compare import logic as diff
    from featherbox.tools.favicon_maker import logic as favicon
    from featherbox.tools.favicon_maker.ui import render_svg
    from featherbox.tools.image_batch import logic as batch
    from featherbox.tools.ocr import logic as ocr

    picture = work / "texto.png"
    image = Image.new("RGB", (900, 240), "white")
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    font = ImageFont.truetype(str(fonts / "arial.ttf"), 52)
    ImageDraw.Draw(image).text((40, 90), "Autoteste de leitura 2026", font=font, fill="black")
    image.save(picture)

    text = ocr.to_text(ocr.extract([picture]))
    assert "Autoteste" in text and "2026" in text, f"OCR leu: {text!r}"
    assert palette.extract(picture, 2).swatches
    _, data = batch.process(picture, batch.Options(resize="percent", percent=50, text="marca"))
    assert data
    other = work / "outra.png"
    Image.new("RGB", (900, 240), "white").save(other)
    diff.image_diff(picture, other)
    drawing = work / "logo.svg"
    drawing.write_bytes(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
        b'<rect width="64" height="64" fill="#336699"/></svg>'
    )
    icons = favicon.generate(render_svg(drawing))
    assert "favicon.ico" in icons.files
    return f"OCR, paleta, lote, diff e favicons ({len(icons.files)} ícones)"


def _documents(work: Path) -> str:
    from featherbox.tools.conversor import logic as converter
    from featherbox.tools.file_metadata import logic as metadata
    from featherbox.tools.pdf_split_merge import logic as pdf
    from featherbox.tools.qr_batch import logic as qr
    from featherbox.tools.qr_batch import payloads

    markdown = work / "nota.md"
    markdown.write_text("# Autoteste\n\nAcentuação e **negrito**.\n\n- item\n", "utf-8")
    steps = []

    def convert(source: Path, target: str, label: str) -> Path:
        folder = work / label
        folder.mkdir()
        result = converter.run(converter.Job((source,), target), folder).path
        assert result.stat().st_size > 0, label
        steps.append(label)
        return result

    docx = convert(markdown, "docx", "md-docx")
    from_docx = convert(docx, "pdf", "docx-pdf")
    text = convert(from_docx, "txt", "pdf-txt").read_text("utf-8")
    assert "Acentua" in text, f"PDF sem o texto esperado: {text[:80]!r}"
    page = convert(from_docx, "png", "pdf-png")
    if page.suffix == ".png":
        convert(page, "pdf", "png-pdf")
    joined = pdf.merge([pdf.inspect(from_docx), pdf.inspect(from_docx)])
    assert joined.pages >= 2
    merged = work / joined.name
    merged.write_bytes(joined.data)

    sound = work / "tom.wav"
    with wave.open(str(sound), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(bytes(16000))
    for source in (sound, merged, work / "texto.png"):
        assert metadata.extract(source).sections
    code = payloads.pix("pix@exemplo.com", "Fulano de Tal", "Brasilia", amount="10,50")
    assert qr.render(code, "png")
    return f"conversões {', '.join(steps)}; juntar PDF; metadados; QR PIX"


def _security(work: Path) -> str:
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
    from PIL import Image

    from featherbox.tools.cofre_senhas import logic as vault
    from featherbox.tools.cripto_arquivos import logic as crypto
    from featherbox.tools.limpa_metadados import logic as metadata
    from featherbox.tools.link_suspeito import logic as link
    from featherbox_kit.data import MemoryData

    kdf = Argon2id(
        salt=b"\x02" * 16,
        length=32,
        iterations=3,
        lanes=4,
        memory_cost=32,
        ad=b"\x04" * 12,
        secret=b"\x03" * 8,
    )
    expected = "0d640df58d78766c08c037a34a8b53c9d01ef0452d75b65eb52520e96b01e659"
    assert kdf.derive(b"\x01" * 32).hex() == expected, "Argon2id difere da RFC 9106"

    password = "senha-do-autoteste"
    data = MemoryData()
    safe = vault.Vault(data)
    safe.create(password)
    safe.add(vault.Entry("", "Item do autoteste", password="guardada-no-autoteste"))
    safe.lock()
    assert "autoteste" not in str(data.items(vault.RECORDS)), "o cofre gravou texto legível"
    safe = vault.Vault(data)
    safe.unlock(password)
    assert [entry.password for entry in safe.entries()] == ["guardada-no-autoteste"]
    safe.lock()

    plain, sealed, opened = work / "nota.txt", work / "nota.txt.age", work / "aberta.txt"
    plain.write_text("Conteúdo do autoteste", "utf-8")
    crypto.save_encrypted(plain, sealed, password)
    assert sealed.read_bytes().startswith(b"age-encryption.org/v1\n")
    crypto.save_decrypted(sealed, opened, password)
    assert opened.read_bytes() == plain.read_bytes()

    photo, clean = work / "foto.jpg", work / "limpa.jpg"
    exif = Image.Exif()
    exif[0x013B] = "Autora do autoteste"
    Image.new("RGB", (32, 24), "red").save(photo, exif=exif)
    assert metadata.clean(photo, clean).removed
    assert b"Autora" in photo.read_bytes() and b"Autora" not in clean.read_bytes()

    # O domínio usa a lista de sufixos; a letra cirílica, a tabela de caracteres parecidos.
    found = link.analyze_link("http://banco.com.br.exemplo.co.uk/entrar")
    assert found.domain == "exemplo.co.uk", found.domain
    lookalike = link.analyze_link("https://p\u0430ypal.com/")
    assert lookalike.verdict != link.NOTHING, "letra parecida não foi notada"
    return "Argon2id, cofre, arquivo age, foto sem metadados e análise de link"


def _dev_and_utilities(work: Path) -> str:
    import base64
    import io

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from PIL import Image

    from featherbox.tools.captura_tela import logic as capture
    from featherbox.tools.captura_tela import render
    from featherbox.tools.conversor_dados import logic as data
    from featherbox.tools.conversor_dados import worker
    from featherbox.tools.espaco_disco import logic as disk
    from featherbox.tools.leitor_jwt import logic as jwt
    from featherbox.tools.tokens_custo import logic as tokens
    from featherbox.tools.tokens_custo.prices import PriceTable, Usage, estimate_cost

    def part(content: bytes) -> str:
        return base64.urlsafe_b64encode(content).rstrip(b"=").decode()

    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    signed = f"{part(b'{"alg":"RS256"}')}.{part(b'{"sub":"autoteste"}')}"
    signature = private.sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256())
    token = f"{signed}.{part(signature)}"
    assert jwt.decode(token).payload == {"sub": "autoteste"}
    assert jwt.verify(token, "RS256", public.decode()).status is jwt.Status.VALID
    forged = f"{signed}.{part(bytes(256))}"
    assert jwt.verify(forged, "RS256", public.decode()).status is jwt.Status.INVALID

    source = '{"nome": "Autoteste", "itens": [1, 2]}'
    for target in ("yaml", "toml", "xml"):
        # Em outro processo, como na tela: no executável, ele também precisa abrir.
        task = worker.Task(source, "json", target, data.ReadOptions(), data.WriteOptions())
        assert "Autoteste" in worker.convert(task, threading.Event()).text, target

    prices = PriceTable.load()  # precos.toml precisa ter ido para o executável
    model = prices.models()[0]
    count = tokens.count("Texto do autoteste", model, None)
    assert count.tokens > 0 and not count.exact, "sem vocabulário, a contagem é estimada"
    assert estimate_cost(prices, model, Usage(count.tokens)), f"sem preço para {model}"

    (work / "grande.bin").write_bytes(bytes(50_000))
    report = disk.scan(work, disk.Progress(), threading.Event())
    assert report.root.logical >= 50_000 and not report.error_count

    redaction = capture.Redaction(capture.Rect(10, 10, 20, 20))
    covered = render.encode(render.render(Image.new("RGB", (60, 40), "red"), [redaction]), "png")
    with Image.open(io.BytesIO(covered), formats=("PNG",)) as image:
        assert image.getpixel((15, 15)) == (0, 0, 0) and image.getpixel((5, 5)) == (255, 0, 0)
    return f"JWT RS256, JSON para 3 formatos, {len(prices.models())} preços, disco e tarja"


def _media(work: Path) -> str:
    import numpy as np
    import rapidocr

    from featherbox.tools.ampliar_imagem import tiles
    from featherbox.tools.queimar_legenda import logic as subtitle
    from featherbox.tools.reduzir_ruido import dsp
    from featherbox_kit import inference

    def network(block):  # no lugar do modelo: repete cada ponto
        return block.repeat(tiles.SCALE, axis=2).repeat(tiles.SCALE, axis=3)

    picture = np.arange(90 * 70 * 3, dtype=np.uint8).reshape(70, 90, 3)
    big = tiles.upscale(picture, network, 4, tile=48, overlap=8)
    assert np.array_equal(big, picture.repeat(4, axis=0).repeat(4, axis=1)), "emenda na ampliação"

    # Um passo que devolve o quadro recebido, com o atraso que o modelo teria.
    sound = np.sin(np.arange(2 * dsp.RATE) / 20).astype(np.float32) / 2
    waiting = [np.zeros((1, 1, dsp.BINS, 2), np.float32)] * (dsp.DELAY // dsp.HOP)
    position, treated = 0, []

    def read(count: int):
        nonlocal position
        position += count
        return sound[position - count : position]

    def step(frame, state):
        waiting.append(frame.copy())
        return waiting.pop(0), state

    dsp.enhance(read, treated.append, sound.size, step, np.zeros(1), lambda _fraction: None)
    difference = np.abs(np.concatenate(treated) - sound)[dsp.WINDOW : -dsp.WINDOW].max()
    assert difference < 1e-3, f"o som mudou de lugar ou de forma: {difference}"

    text = work / "legenda.srt"
    text.write_bytes("1\n00:00:00,000 --> 00:00:01,000\nAção e coração\n".encode("cp1252"))
    lines = subtitle.read_subtitle(text)
    assert "Ação e coração" in lines.text, "acentos da legenda antiga"
    fonts = Path(subtitle.__file__).with_name("fontes")  # precisam ter ido para o executável
    assert (fonts / "NotoSans-Regular.ttf").stat().st_size == 621_572, "fonte da legenda"
    assert "SIL Open Font License" in (fonts / "OFL.txt").read_text("utf-8"), "licença da fonte"

    # Só prova que o modelo abre do jeito que as duas ferramentas abrem os seus.
    model = min(
        Path(rapidocr.__file__).parent.rglob("*.onnx"), key=lambda file: file.stat().st_size
    )
    assert inference.open_session(model, threads=1).get_inputs(), "sessão do ONNX Runtime"
    video = _video(work, lines)
    detail = f"ampliação e som com redes falsas, legenda, fonte e modelo; {video}"
    return Partial(detail, getattr(video, "untested", {}))


def _video(work: Path, lines) -> str:
    from featherbox.tools.cortar_video import logic as cutter
    from featherbox.tools.queimar_legenda import logic as subtitle
    from featherbox_kit import media

    try:
        tools = media.find_tools()
    except media.MediaError:
        reason = "sem ffmpeg"
        return Partial(
            f"corte e queima pulados: {reason}", {"cortar_video": reason, "queimar_legenda": reason}
        )
    source, piece, burned = work / "video.mp4", work / "corte.mp4", work / "legendado.mp4"
    made = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=3", "-g", "10", "-pix_fmt", "yuv420p"]
    media.run(tools, [*made, str(source)])
    opened = cutter.open_source(source, tools=tools)
    cutter.cut(opened, cutter.plan(opened, 1, 2), piece, tools=tools)
    length = media.probe(tools, piece).duration
    assert 0.8 <= length <= 1.2, f"o corte saiu com {length} s"
    try:
        subtitle.check_support(tools)
    except subtitle.BurnError:
        reason = "ffmpeg sem libass"
        return Partial(f"1 s cortado; queima pulada: {reason}", {"queimar_legenda": reason})
    subtitle.burn(source, lines, subtitle.Style(), burned, work, tools=tools)
    assert media.probe(tools, burned).video, "vídeo legendado sem imagem"
    return "1 s cortado e uma legenda queimada"


def _ai(work: Path) -> str:
    """A parte local das ferramentas de IA: nada é enviado."""
    import io
    from datetime import UTC, datetime

    from pptx import Presentation

    from featherbox import selftest_processos
    from featherbox.tools.fake_data.generator import build_records
    from featherbox.tools.fake_data.schema import parse_schema
    from featherbox.tools.pitch_outline import logic as pitch
    from featherbox.tools.pitch_outline import slides

    # Regex comum e regex sem fim, em outro processo: no executável, ele também precisa abrir.
    regex = selftest_processos.PROOFS["regex_sql_review"](work, None)

    outline = pitch.from_markdown("# Autoteste\n\n## Ação\n\n- Olá, mundo\n")
    content = slides.to_pptx(outline, now=datetime.now(UTC))
    # Reaberto: o modelo do python-pptx precisa ter ido para o executável.
    pages = Presentation(io.BytesIO(content)).slides
    shown = "\n".join(s.text_frame.text for page in pages for s in page.shapes if s.has_text_frame)
    assert "Ação" in shown and "Olá, mundo" in shown, "os slides voltaram sem o texto"

    fields = [{"nome": "nome", "tipo": "nome"}, {"nome": "cidade", "tipo": "cidade"}]
    schema = parse_schema({"quantidade": 1000, "campos": fields})
    records = build_records(schema, 7)
    assert len(records) == 1000 and records == build_records(schema, 7), "a semente não repetiu"
    return f"{regex}; {len(pages)} slides; {len(records)} registros"


def _readings(work: Path) -> str:
    """PDF lido e desenhado, nomes trocados e desfeitos e uma legenda: sem rede nem microfone."""
    import io

    from PIL import Image
    from reportlab.pdfgen import canvas

    from featherbox.tools.ata_reuniao import saved
    from featherbox.tools.pdf_summary import pages
    from featherbox.tools.renomear_lote import apply, journal, plan
    from featherbox_kit.data import MemoryData

    file = io.BytesIO()
    drawing = canvas.Canvas(file, pagesize=(300, 200))
    drawing.drawString(40, 100, "Prazo de 15 dias")
    drawing.save()
    data = file.getvalue()
    # Em outro processo: no executável, ele também precisa abrir.
    document = pages.read_pdf(data, "autoteste.pdf")
    assert "Prazo de 15 dias" in document.pages[0].text, "o PDF voltou sem o texto"
    picture = Image.open(io.BytesIO(pages.render_page(data, 1)[0]), formats=("PNG",)).convert("L")
    dark, light = picture.getextrema()
    assert dark < 100 and light > 200, "a página saiu em branco"

    folder = work / "nomes"
    folder.mkdir()
    cycle = {"a.txt": "b.txt", "b.txt": "c.txt", "c.txt": "a.txt"}
    for name in cycle:
        (folder / name).write_text(name, "utf-8")

    def names() -> dict[str, str]:
        return {path.name: path.read_text("utf-8") for path in folder.iterdir()}

    before, book = names(), journal.Journal(MemoryData())
    items, _ = plan.collect([folder])
    apply.rename(plan.build(items, {folder / old: new for old, new in cycle.items()}), book)
    assert names() == {new: old for old, new in cycle.items()}, "os nomes não giraram"
    assert apply.undo(book.last(), book).complete and names() == before, "não voltou ao começo"

    subtitle = work / "reuniao.vtt"
    subtitle.write_text(
        "WEBVTT\n\n00:05.000 --> 00:09.500\n<v Ana>Decisão: fechar na sexta.</v>\n", "utf-8"
    )
    (line,) = saved.read_file(subtitle).lines
    assert line.start == 5 and "Decisão: fechar na sexta." in line.text, line
    return f"PDF lido e desenhado em {picture.size}; 3 nomes em ciclo e de volta; legenda lida"


def _transcription(work: Path) -> str:
    from featherbox.tools.transcricao import logic
    from featherbox_kit.transcription import runner

    detail = runner.run_process(_probe_whisper, {}, lambda *_: None, threading.Event())
    model = os.environ.get("FEATHERBOX_TEST_WHISPER_MODEL")
    audio = os.environ.get("FEATHERBOX_TEST_WHISPER_AUDIO")
    if not (model and audio):
        reason = "FEATHERBOX_TEST_WHISPER_MODEL e FEATHERBOX_TEST_WHISPER_AUDIO não definidas"
        return Partial(f"{detail}; modelo real não testado", {"modelo real": reason})
    from featherbox.tools.conversor import media

    ffmpeg = media.find_program("ffmpeg")
    assert ffmpeg, "ffmpeg não encontrado"
    result = logic.transcribe(Path(audio), Path(model), ffmpeg=ffmpeg, language="pt")
    text = logic.to_text(result.segments).strip()
    assert text, "transcrição vazia"
    converted = work / "audio"
    converted.mkdir()
    from featherbox.tools.conversor import logic as converter

    mp3 = converter.run(converter.Job((Path(audio),), "mp3"), converted).path
    assert mp3.stat().st_size > 0
    return f"{detail}; large-v3 na CPU: {text[:160]!r}; ffmpeg gerou mp3"


def _youtube(work: Path) -> str:
    import yt_dlp
    from yt_dlp_ejs.yt import solver

    assert solver.core() and solver.lib(), "scripts do yt-dlp-ejs ausentes"
    with yt_dlp.YoutubeDL({"quiet": True, "cachedir": False}) as client:
        assert client.get_info_extractor("Youtube")
    detail = f"yt-dlp {yt_dlp.version.__version__}"
    url = os.environ.get("FEATHERBOX_TESTE_YOUTUBE")
    if not url:
        reason = "FEATHERBOX_TESTE_YOUTUBE não definida"
        return Partial(f"{detail}; download real não testado", {"download real": reason})
    from featherbox.tools.youtube import logic

    outcome = logic.run(logic.Job(url, logic.AUDIO), work)
    return f"{detail}; baixou {outcome.name} ({outcome.path.stat().st_size // 1024} KB)"


def _separate_processes(work: Path) -> dict:
    from featherbox import selftest_processos

    return process_step(selftest_processos.run(work))


def process_step(results: dict[str, dict]) -> dict:
    """Etapa dos processos separados. Só reprova o que foi testado e falhou."""
    failed = [tool_id for tool_id, found in results.items() if found["testado"] and not found["ok"]]
    untested = {i: found["detalhe"] for i, found in results.items() if not found["testado"]}
    passed = len(results) - len(failed) - len(untested)
    detail = f"{passed} aprovada(s), {len(failed)} reprovada(s), {len(untested)} não testada(s)"
    if failed:
        detail += f"; reprovadas: {', '.join(failed)}"
    return {
        "ok": bool(results) and not failed,
        "detalhe": Partial(detail, untested),
        "ferramentas": results,
    }


def run(output: str = "") -> int:
    out = Path(output or tempfile.mkdtemp(prefix="featherbox-autoteste-")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"ok": False, "etapas": {}, "nao_testados": {}, "memoria_mb": {}}
    try:
        with tempfile.TemporaryDirectory(prefix="fb-dados-", ignore_cleanup_errors=True) as data:
            _run(Path(data), out, report)
    except Exception as error:
        report["erro"] = f"{type(error).__name__}: {error}"
    report["ok"] = "erro" not in report and all(
        step.get("ok") for step in report["etapas"].values()
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    (out / "relatorio.json").write_text(text, "utf-8")
    if sys.stdout:
        print(text)
    return 0 if report["ok"] else 1


def _run(data: Path, out: Path, report: dict) -> None:
    from PySide6.QtCore import Qt

    from featherbox.app import Shell, create_qt_app
    from featherbox.core.context import create_services
    from featherbox.core.env import EnvConfig
    from featherbox.core.events import set_dispatcher
    from featherbox.core.log import setup_logging

    app = create_qt_app()
    setup_logging(data / "logs", console=False)
    env = EnvConfig(_env_file=None, google_client_id="x", google_client_secret="y")
    services = create_services(data, env=env)

    import qasync

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    set_dispatcher(loop.call_soon_threadsafe)
    shell = Shell(app, services, asyncio.Event())
    shell.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    try:
        with loop:
            loop.run_until_complete(_steps(shell, out, report))
            shell.finalize()
    finally:
        set_dispatcher(None)


async def _steps(shell, out: Path, report: dict) -> None:
    from PySide6.QtCore import Qt

    window, services = shell.window, shell.services

    async def settle(seconds: float = 0.3) -> None:
        await asyncio.sleep(seconds)

    def shot(name: str, widget=None) -> None:
        (widget or window).grab().save(str(out / f"{name}.png"))

    async def step(name: str, action) -> None:
        try:
            found = await action()
            result = found if isinstance(found, dict) else {"ok": True, "detalhe": found}
        except Exception as error:
            result = {"ok": False, "detalhe": f"{type(error).__name__}: {error}"}
        report["etapas"][name] = result
        for item, reason in getattr(result["detalhe"], "untested", {}).items():
            report["nao_testados"][f"{name}: {item}"] = reason

    shell.start()
    await settle(1.0)
    report["memoria_mb"]["inicial"] = memory_mb()
    report["carregados_no_inicio"] = [m for m in HEAVY_MODULES if m in sys.modules]

    async def lazy():
        assert not report["carregados_no_inicio"], report["carregados_no_inicio"]
        return "nenhuma dependência pesada no início"

    async def login():
        assert window.is_locked
        page = window.login_page
        assert page.steps.currentWidget() is page.choice
        shot("01-login")
        page.with_password.click()
        page.new_password.setText("Senha-de-teste-123")
        page.new_again.setText("Senha-de-teste-123")
        page.create_button.click()
        await settle()
        shot("01b-codigo")
        page.finish_button.click()
        assert not window.is_locked and services.login.enabled
        return "senha criada e app aberto"

    async def home():
        await settle()
        shot("02-inicio")
        assert not services.registry.errors, services.registry.errors
        return list(services.registry.manifests)

    async def tools():
        failed = []
        for tool_id in services.registry.manifests:
            window.open_tool(tool_id)
            await settle(0.1)
            if f"tool:{tool_id}" not in window.pages:
                failed.append(tool_id)
        assert not failed, f"não abriram: {failed}"
        return len(services.registry.manifests)

    async def qr():
        page = window.open_tool("qr_code", {"texto": "https://example.com"})
        page.generate()
        await settle()
        shot("03-qr")
        assert services.trash.count_pending() >= 1
        return "gerado no staging"

    async def search():
        page = window.open_home()
        page.search.setText("gerar qr code")
        await settle()
        shot("02b-busca")
        assert "qr_code" in page.visible_ids()
        missing = services.search.missing_modules()
        assert not missing, f"bibliotecas da busca ausentes: {missing}"
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        import sentencepiece  # noqa: F401

        page.search.clear()
        return "busca textual e bibliotecas do modelo local presentes"

    async def trash():
        from featherbox.ui.preview import PreviewDialog

        window.open_trash()
        await settle()
        shot("04-lixeira")
        artifact = services.trash.list_pending()[0]
        dialog = PreviewDialog(services.trash, artifact, window)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        dialog.show()
        await settle()
        shot("05-visualizar", dialog)
        dialog.close()
        saved = services.trash.save_to(artifact.id, out / "qr-salvo.png")
        assert saved.is_file()
        return "visualizado e salvo"

    async def ping():
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            page = window.open_tool("ping")
            url = page.service.add_target(f"http://127.0.0.1:{server.server_address[1]}/")
            page.service.set_active(True)
            for _ in range(100):
                await settle(0.1)
                history = page.service.history.get(url)
                if history and history.last:
                    break
            assert history and history.last.ok, "sem resposta do servidor local"
            await settle()
            shot("06-ping")
            signal = services.hub.signals["ping"].text
            page.service.set_active(False)
            assert not services.hub.signals
            return signal
        finally:
            server.shutdown()
            server.server_close()

    async def settings():
        window.open_settings()
        await settle()
        shot("07-configuracoes")
        window.sidebar.set_expanded(False)
        window.open_home()
        await settle()
        shot("08-recolhida")
        window.sidebar.set_expanded(True)
        for style, mode in (("fluent", "light"), ("material", "dark"), ("material", "light")):
            services.settings.update(theme_style=style, theme_mode=mode)
            window.open_home()
            await settle(0.5)
            shot(f"09-tema-{style}-{mode}")
        services.settings.update(theme_style="fluent", theme_mode="dark")
        return "4 temas aplicados"

    async def close_dialog():
        from featherbox.ui.close_dialog import CloseDialog

        dialog = CloseDialog(["Ping ligado"], True, window)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        dialog.show()
        await settle()
        shot("10-fechar", dialog)
        dialog.close()
        return "ok"

    async def backup():
        manager = shell.auto.manager
        manager.set_password("senha-do-autoteste", n=2**14)
        data = manager.export()
        return f"{manager.restore(data, 'senha-do-autoteste')} registro(s) restaurado(s)"

    async def google():
        from featherbox.services import gdrive

        drive = gdrive.GoogleDrive(services)
        gdrive._build_flow(drive._client_config(), gdrive.SCOPES)
        services.settings.set_secret("google_token", json.dumps({"refresh_token": "falso"}))
        gdrive._build_api(drive._credentials()).files()
        services.settings.set_secret("google_token", None)
        return "bibliotecas e descoberta local do Drive v3 carregadas"

    async def certificates():
        import ssl

        import truststore

        context = ssl.create_default_context()
        assert isinstance(context, truststore.SSLContext), "certificados do sistema inativos"
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        return "HTTPS verificado pelo repositório do Windows"

    def local(action):
        async def run_action():
            with tempfile.TemporaryDirectory(prefix="fb-teste-", ignore_cleanup_errors=True) as d:
                return await asyncio.to_thread(action, Path(d))

        return run_action

    def images_and_documents(work: Path) -> str:
        return f"{_images_and_ocr(work)}; {_documents(work)}"

    async def youtube():
        detail = await local(_youtube)()
        origin = window.open_tool("youtube")
        assert origin.ctx.can_send("audio"), "nenhuma ferramenta recebe o som"
        assert not origin.sound_button.isHidden(), "botão de transcrever ausente"
        sound = services.paths.temp / "som.wav"
        with wave.open(str(sound), "wb") as file:
            file.setparams((1, 2, 8000, 0, "NONE", ""))
            file.writeframes(bytes(1600))
        origin.ctx.send_file("audio", sound, "som.wav")
        receiver = services.file_receiver("audio", "youtube")
        page = window.pages[f"tool:{receiver}"].widget()
        assert window.stack.currentWidget() is window.pages[f"tool:{receiver}"]
        assert page.source == sound and page.task is None
        return Partial(
            f"{detail}; som entregue a {receiver}, sem iniciar nada",
            getattr(detail, "untested", {}),
        )

    async def semantic():
        folder = os.environ.get("FEATHERBOX_TESTE_MODELO")
        if not folder:
            reason = "FEATHERBOX_TESTE_MODELO não definida"
            return Partial("modelo real não testado", {"modelo real": reason})

        def encode() -> str:
            from featherbox.core import search_model

            encoder = search_model.Encoder(Path(folder))
            query, near, far = encoder.encode(
                [
                    "query: transcrever uma gravação",
                    "passage: transcrição de áudio",
                    "passage: gerar favicon",
                ]
            )
            score = [sum(a * b for a, b in zip(query, v, strict=True)) for v in (near, far)]
            assert score[0] > score[1], score
            return f"modelo da busca: similaridade {score[0]:.2f} contra {score[1]:.2f}"

        return await asyncio.to_thread(encode)

    async def vss():
        loaded = services.db.load_vss()
        score = services.db.execute("SELECT list_cosine_similarity([1.0, 0.0], [1.0, 0.0])")[0][0]
        assert score == 1.0
        assert loaded or not getattr(sys, "frozen", False), "vss ausente no executável"
        if loaded:
            return "vss carregada sem rede"
        reason = "vss não incluída (opcional no código-fonte)"
        return Partial(reason, {"extensão": reason})

    for name, action in (
        ("carregamento_preguicoso", lazy),
        ("login", login),
        ("inicio", home),
        ("ferramentas", tools),
        ("busca", search),
        ("qr", qr),
        ("lixeira", trash),
        ("ping", ping),
        ("configuracoes_e_temas", settings),
        ("fechar", close_dialog),
        ("backup", backup),
        ("google", google),
        ("vss", vss),
        ("certificados", certificates),
        ("imagens_e_documentos", local(images_and_documents)),
        ("seguranca", local(_security)),
        ("dev_e_utilitarios", local(_dev_and_utilities)),
        ("midia", local(_media)),
        ("ia", local(_ai)),
        ("documentos", local(_readings)),
        ("transcricao", local(_transcription)),
        ("processos_separados", local(_separate_processes)),
        ("youtube", youtube),
        ("busca_semantica", semantic),
    ):
        await step(name, action)
    report["memoria_mb"]["apos_percorrer"] = memory_mb()
