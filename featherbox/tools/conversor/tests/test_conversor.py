"""Conversões reais sobre arquivos gerados no próprio teste. Áudio e vídeo exigem ffmpeg."""

import asyncio
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from featherbox.tools.conversor import formats, logic, media

FFMPEG = media.find_program("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg não instalado")

MARKDOWN = """# Relatório de ações

Texto com **negrito**, *itálico*, `código` e [um link](https://example.com/a).

- primeiro item
- segundo item
  - subitem

1. um
2. dois

> citação

```
x = 1 < 2 & "a"
```

| Nome | Preço |
|------|-------|
| Pão  | R$ 1,50 |

<b>marcação crua</b> e <img src="http://127.0.0.1:9/x.png">
"""


def run(tmp_path, sources, target, **options):
    workdir = tmp_path / f"trabalho-{len(list(tmp_path.iterdir()))}"
    workdir.mkdir()
    return logic.run(logic.Job(tuple(sources), target, **options), workdir)


def image(path: Path, size=(640, 480), mode="RGB", fmt=None, noisy=False):
    from PIL import Image

    if noisy:
        picture = Image.effect_noise(size, 60).convert(mode)
    else:
        picture = Image.new(mode, size, (200, 30, 30, 120)[: len(mode)] if mode != "L" else 90)
    picture.save(path, fmt)
    return path


# -- formatos ------------------------------------------------------------------
@pytest.mark.parametrize(
    "term,expected",
    [
        ("Foto", "imagem"),
        ("áudio", "audio"),
        (".JPEG", "jpg"),
        ("Word", "docx"),
        ("mp4", "mp4"),
        ("PDF", "pdf"),
        ("planilha", ""),
        (None, ""),
        (3, ""),
    ],
)
def test_normalize_term(term, expected):
    assert formats.normalize_term(term) == expected


def test_targets():
    assert "pdf" in formats.targets_for("jpg")
    assert "mp3" in formats.targets_for("mp4")
    assert "mp3" not in formats.targets_for("mp3")
    assert formats.targets_for("wav", "compactar")[0] == "mp3"
    assert formats.targets_for("png", "compactar")[0] == "png"
    assert formats.targets_for("txt", "compactar") == ("zip",)
    assert formats.targets_for("exe") == ()
    assert "pdf" in formats.common_targets(["jpg", "png"], "converter")
    assert "png" in formats.common_targets(["jpg", "png"], "converter")
    assert "jpg" not in formats.common_targets(["jpg", "jpg"], "converter")
    assert formats.common_targets(["mp3", "docx"], "converter") == ()


def test_validation_errors(tmp_path):
    empty = tmp_path / "v.txt"
    empty.touch()
    other = tmp_path / "x.exe"
    other.write_bytes(b"1")
    good = tmp_path / "a.txt"
    good.write_text("oi")
    for sources, target in (
        ([], "pdf"),
        ([empty], "pdf"),
        ([other], "pdf"),
        ([good], "mp3"),
        ([tmp_path / "nao.txt"], "pdf"),
    ):
        with pytest.raises(logic.ConversionError):
            logic.validate(logic.Job(tuple(sources), target))
    with pytest.raises(logic.ConversionError):
        logic.validate(logic.Job((good,), "pdf", quality="ótima"))


# -- imagens e PDF --------------------------------------------------------------
@pytest.mark.parametrize("target", ["jpg", "webp", "bmp", "tiff", "gif", "ico"])
def test_image_formats(tmp_path, target):
    from PIL import Image

    source = image(tmp_path / "foto.png", mode="RGBA")
    outcome = run(tmp_path, [source], target)
    assert outcome.name == f"foto.{target}"
    with Image.open(outcome.path) as result:
        assert result.format.lower() == {"jpg": "jpeg"}.get(target, target)
    assert source.is_file()


def test_photo_to_pdf_and_merge(tmp_path):
    from pypdf import PdfReader

    first = image(tmp_path / "a.jpg")
    second = image(tmp_path / "b.png", (300, 900), "RGBA")
    single = run(tmp_path, [first], "pdf")
    assert len(PdfReader(single.path).pages) == 1
    merged = run(tmp_path, [first, second], "pdf")
    pages = PdfReader(merged.path).pages
    assert len(pages) == 2 and merged.name == "a-e-mais-1.pdf"
    assert max(float(v) for v in pages[1].mediabox[2:]) == pytest.approx(842, abs=3)  # A4
    separate = run(tmp_path, [first, second], "pdf", merge=False)
    assert sorted(zipfile.ZipFile(separate.path).namelist()) == ["a.pdf", "b.pdf"]


def test_multipage_tiff_to_pdf(tmp_path):
    from PIL import Image
    from pypdf import PdfReader

    pages = [Image.new("RGB", (300, 400), color) for color in ("white", "gray", "black")]
    source = tmp_path / "scan.tiff"
    pages[0].save(source, save_all=True, append_images=pages[1:])
    assert len(PdfReader(run(tmp_path, [source], "pdf").path).pages) == 3


def test_pdf_to_images(tmp_path):
    from PIL import Image

    pdf = run(tmp_path, [image(tmp_path / "a.jpg"), image(tmp_path / "b.jpg")], "pdf").path
    outcome = run(tmp_path, [pdf], "png")
    assert outcome.name.endswith(".zip")
    assert zipfile.ZipFile(outcome.path).namelist() == ["pagina-1.png", "pagina-2.png"]
    one = run(tmp_path, [run(tmp_path, [tmp_path / "a.jpg"], "pdf").path], "jpg")
    assert Image.open(one.path).format == "JPEG"


def test_compress_image_and_pdf(tmp_path):
    from PIL import Image
    from pypdf import PdfReader

    source = image(tmp_path / "ruido.jpg", (1600, 1200), noisy=True)
    smaller = run(tmp_path, [source], "jpg", mode="compactar", quality="baixa", max_side=800)
    assert smaller.after < smaller.before and smaller.name == "ruido-compactado.jpg"
    assert max(Image.open(smaller.path).size) == 800

    pdf = run(tmp_path, [source], "pdf", quality="alta").path
    packed = run(tmp_path, [pdf], "pdf", mode="compactar", quality="baixa")
    assert packed.after < packed.before * 0.7
    assert len(PdfReader(packed.path).pages) == 1


def test_compress_without_gain_is_refused(tmp_path):
    tiny = tmp_path / "t.txt"
    tiny.write_text("a")
    with pytest.raises(logic.ConversionError, match="Não houve ganho"):
        run(tmp_path, [tiny], "zip", mode="compactar")


def test_batch_keeps_files_that_do_not_shrink(tmp_path):
    big = image(tmp_path / "grande.png", (900, 900), noisy=True)
    from PIL import Image

    small = tmp_path / "pequena.jpg"
    Image.effect_noise((600, 600), 60).convert("RGB").save(small, quality=10)
    outcome = run(tmp_path, [big, small], "jpg", mode="compactar", quality="alta")
    assert "pequena.jpg" in zipfile.ZipFile(outcome.path).namelist()
    assert any("pequena.jpg" in note for note in outcome.notes)
    assert big.is_file() and small.is_file()


def test_corrupted_inputs(tmp_path):
    for name, target in (("x.jpg", "png"), ("x.pdf", "txt"), ("x.docx", "md"), ("y.pdf", "pdf")):
        broken = tmp_path / name
        broken.write_bytes(b"isto nao e o formato" * 20)
        mode = "compactar" if name == "y.pdf" else "converter"
        with pytest.raises(logic.ConversionError):
            run(tmp_path, [broken], target, mode=mode)


# -- documentos -----------------------------------------------------------------
def test_markdown_to_docx_to_markdown_and_text(tmp_path):
    import docx

    source = tmp_path / "relatório.md"
    source.write_text(MARKDOWN, "utf-8")
    word = run(tmp_path, [source], "docx")
    document = docx.Document(str(word.path))
    styles = [p.style.name for p in document.paragraphs]
    assert "Heading 1" in styles and "List Bullet" in styles and "List Number" in styles
    assert document.tables[0].cell(1, 0).text == "Pão"

    renamed = tmp_path / "volta.docx"
    renamed.write_bytes(word.path.read_bytes())
    back = run(tmp_path, [renamed], "md").path.read_text("utf-8")
    assert "# Relatório de ações" in back
    assert "**negrito**" in back and "*itálico*" in back
    assert "- primeiro item\n- segundo item\n   - subitem" in back
    assert "1. um\n2. dois" in back
    assert "| Pão | R$ 1,50 |" in back
    plain = run(tmp_path, [renamed], "txt").path.read_text("utf-8")
    assert "Relatório de ações" in plain and "**" not in plain


def test_markdown_to_pdf_to_text(tmp_path):
    source = tmp_path / "doc.md"
    source.write_text(MARKDOWN, "utf-8")
    pdf = run(tmp_path, [source], "pdf").path
    assert pdf.read_bytes().startswith(b"%PDF")
    text = run(tmp_path, [pdf], "txt").path.read_text("utf-8")
    assert "Relatório de ações" in text and "R$ 1,50" in text
    assert "<b>marcação crua</b>" in text  # escapado, não interpretado
    assert run(tmp_path, [pdf], "docx").after > 0


def test_text_encodings_and_special_characters(tmp_path):
    source = tmp_path / "antigo.txt"
    source.write_bytes("Ação número 1\x0c\x01\r\n\r\n# não é título <x>".encode("cp1252"))
    word = run(tmp_path, [source], "docx")
    renamed = tmp_path / "w.docx"
    renamed.write_bytes(word.path.read_bytes())
    markdown = run(tmp_path, [renamed], "md").path.read_text("utf-8")
    assert "Ação número 1" in markdown and r"\# não é título \<x>" in markdown
    assert run(tmp_path, [source], "pdf").after > 0
    binary = tmp_path / "bin.txt"
    binary.write_bytes(b"\x00\x01\x02")
    with pytest.raises(logic.ConversionError, match="texto"):
        run(tmp_path, [binary], "pdf")


def test_pdf_without_text(tmp_path):
    pdf = run(tmp_path, [image(tmp_path / "a.jpg")], "pdf").path
    with pytest.raises(logic.ConversionError, match="OCR"):
        run(tmp_path, [pdf], "txt")


def test_compress_docx(tmp_path):
    import docx

    picture = image(tmp_path / "p.jpg", (2400, 1800), noisy=True)
    document = docx.Document()
    document.add_paragraph("com imagem")
    document.add_picture(str(picture))
    source = tmp_path / "pesado.docx"
    document.save(str(source))
    outcome = run(tmp_path, [source], "docx", mode="compactar", quality="baixa")
    assert outcome.after < outcome.before * 0.6
    assert docx.Document(str(outcome.path)).paragraphs[0].text == "com imagem"


def test_cancel(tmp_path):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(logic.Cancelled):
        logic.run(logic.Job((image(tmp_path / "a.png"),), "jpg"), tmp_path / "w", cancel=cancel)


# -- áudio e vídeo -----------------------------------------------------------------
def media_file(path: Path, *, video: bool, audio: bool = True, seconds: float = 2) -> Path:
    command = [FFMPEG, "-loglevel", "error", "-y"]
    if video:
        command += ["-f", "lavfi", "-i", f"testsrc=size=641x361:rate=25:duration={seconds}"]
    if audio:
        command += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    if video:
        command += ["-c:v", "ffv1"]
    if audio:
        command += ["-c:a", "pcm_s16le"]
    subprocess.run([*command, str(path)], check=True)
    return path


def streams(path: Path) -> list[str]:
    probe = media.find_program("ffprobe")
    result = subprocess.run(
        [probe, "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.strip(", ") for line in result.stdout.split()]


@needs_ffmpeg
@pytest.mark.parametrize(
    "target,codec",
    [
        ("mp3", "mp3"),
        ("flac", "flac"),
        ("ogg", "vorbis"),
        ("opus", "opus"),
        ("m4a", "aac"),
        ("aac", "aac"),
    ],
)
def test_audio_formats(tmp_path, target, codec):
    source = media_file(tmp_path / "tom 100%.wav", video=False)
    outcome = run(tmp_path, [source], target)
    assert outcome.name == f"tom 100%.{target}"
    assert streams(outcome.path) == [codec]


@needs_ffmpeg
@pytest.mark.parametrize(
    "target,codecs",
    [
        ("mp4", ["h264", "aac"]),
        ("webm", ["vp9", "opus"]),
        ("avi", ["mpeg4", "mp3"]),
        ("mkv", ["h264", "aac"]),
        ("mov", ["h264", "aac"]),
        ("gif", ["gif"]),
        ("mp3", ["mp3"]),
        ("wav", ["pcm_s16le"]),
    ],
)
def test_video_formats(tmp_path, target, codecs):
    name = "v.avi" if target == "mkv" else "v.mkv"
    source = media_file(tmp_path / name, video=True, seconds=1)
    status = logic.Status()
    outcome = logic.run(logic.Job((source,), target), tmp_path / "w", status=status)
    assert streams(outcome.path) == codecs
    assert status.fraction == 1.0


@needs_ffmpeg
def test_video_compression_and_resize(tmp_path):
    source = media_file(tmp_path / "v.mkv", video=True)
    outcome = run(tmp_path, [source], "mp4", mode="compactar", quality="baixa", max_side=320)
    assert outcome.after < outcome.before
    probe = media.find_program("ffprobe")
    size = subprocess.run(
        [
            probe,
            "-v",
            "error",
            "-select_streams",
            "v",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0:s=x",
            str(outcome.path),
        ],
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert size == "320x180"


@needs_ffmpeg
def test_media_errors(tmp_path):
    silent = media_file(tmp_path / "mudo.mkv", video=True, audio=False, seconds=1)
    with pytest.raises(logic.ConversionError, match="faixa"):
        run(tmp_path, [silent], "mp3")
    broken = tmp_path / "q.mp4"
    broken.write_bytes(b"nada" * 100)
    with pytest.raises(logic.ConversionError, match="corrompido"):
        run(tmp_path, [broken], "mp3")
    playlist = tmp_path / "lista.mp4"
    playlist.write_text("#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1:9/a.ts\n#EXT-X-ENDLIST\n")
    with pytest.raises(logic.ConversionError):
        run(tmp_path, [playlist], "mp3")


TONE = ["-f", "lavfi", "-i", "sine=frequency=440:duration=1"]
PICTURE = ["-f", "lavfi", "-i", "testsrc=size=64x64:rate=25:duration=1"]


def generate(path: Path, *arguments) -> Path:
    command = [FFMPEG, "-nostdin", "-loglevel", "error", "-y", *map(str, arguments), str(path)]
    subprocess.run(command, check=True)
    return path


# Cada extensão aceita, com o que se grava de costume nela.
RECORDED = {
    "mp3": "-c:a libmp3lame",
    "wav": "",
    "flac": "",
    "ogg": "-c:a libvorbis",
    "opus": "-c:a libopus",
    "m4a": "-c:a aac",
    "aac": "-c:a aac",
    "wma": "-c:a wmav2",
    "aiff": "",
    "amr": "-c:a libopencore_amrnb -ar 8000 -ac 1 -b:a 12.2k",
    "mp4": "-c:v mpeg4",
    "mkv": "-c:v mpeg4",
    "webm": "-c:v libvpx",
    "avi": "-c:v mpeg4",
    "mov": "-c:v mpeg4",
    "wmv": "-c:v wmv2",
    "flv": "-c:v flv1 -ar 44100",
    "m4v": "-c:v mpeg4 -f mp4",
    "mpg": "-c:v mpeg1video",
    "mpeg": "-c:v mpeg2video -f vob",
    "ts": "-c:v mpeg2video",
    "3gp": "-c:v mpeg4 -c:a aac",
}
# Variantes menos comuns com as mesmas extensões: outro contêiner ou a faixa sem contêiner.
VARIANTS = [
    ("wav", "-f w64"),
    ("wav", "-rf64 always"),
    ("flac", "-c:a flac -f ogg"),
    ("m4a", "-c:a alac"),
    ("aac", "-c:a aac -f latm"),
    ("aiff", "-f caf"),
    ("amr", "-c:a libvo_amrwbenc -ar 16000 -ac 1"),
    ("m4v", "-c:v mpeg4 -an -f m4v"),
    ("mp4", "-c:v libx264 -an -f h264"),
    ("mp4", "-c:v libx265 -x265-params log-level=none -an -f hevc"),
    ("mpg", "-c:v mpeg1video -an -f mpeg1video"),
    ("mpg", "-c:v mpeg2video -an -f mpeg2video"),
    ("ts", "-c:v mpeg2video -mpegts_m2ts_mode 1 -f mpegts"),
]


def test_every_media_extension_is_tested():
    assert set(RECORDED) == {*formats.INPUTS[formats.AUDIO], *formats.INPUTS[formats.VIDEO]}


@needs_ffmpeg
@pytest.mark.parametrize("ext,options", [*RECORDED.items(), *VARIANTS])
def test_every_input_format_is_read(tmp_path, ext, options):
    video = ext in formats.INPUTS[formats.VIDEO]
    inputs = [*PICTURE, *TONE] if video else TONE
    source = generate(tmp_path / f"original.{ext}", *inputs, *options.split())
    target = "avi" if video and ext != "avi" else "mkv" if video else "opus"
    if ext == "opus":
        target = "wav"
    assert streams(run(tmp_path, [source], target).path)


@needs_ffmpeg
def test_input_opens_only_the_chosen_file(tmp_path):
    generate(tmp_path / "outro.ts", *TONE, "-c:a", "aac")
    source = tmp_path / "video.mp4"
    source.write_text("ffconcat version 1.0\nfile outro.ts\nduration 1\n", "utf-8", newline="\n")
    assert media.duration(FFMPEG, source) == 0
    with pytest.raises(logic.ConversionError, match="corrompido"):
        run(tmp_path, [source], "mp3")
    assert not list(tmp_path.rglob("*.mp3"))


@needs_ffmpeg
def test_media_cancel_kills_ffmpeg(tmp_path):
    source = media_file(tmp_path / "v.mkv", video=True, seconds=20)
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    workdir = tmp_path / "w"
    with pytest.raises(logic.Cancelled):
        logic.run(logic.Job((source,), "webm", quality="alta"), workdir, cancel=cancel)
    for file in workdir.rglob("*.webm"):
        file.unlink()  # falharia se o ffmpeg continuasse com o arquivo aberto


def test_missing_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "find_program", lambda *a: None)
    source = tmp_path / "a.mp3"
    source.write_bytes(b"x")
    with pytest.raises(logic.ConversionError, match="winget"):
        run(tmp_path, [source], "wav")


def test_find_program_ignores_current_folder(tmp_path, monkeypatch):
    (tmp_path / "ffmpeg.exe").write_bytes(b"x")  # nunca é executado
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    empty = tmp_path / "vazia"
    empty.mkdir()
    assert media.find_program("ffmpeg", {"PATH": str(empty)}) is None
    assert media.find_program("ffmpeg", {"PATH": "."}) is None


# -- tela ------------------------------------------------------------------------
@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


def _finish(loop, task):
    loop.run_until_complete(asyncio.wait([task], timeout=90))
    loop.run_until_complete(asyncio.sleep(0))


def make_page(qtbot, tool_context):
    ctx = tool_context("conversor")
    page = ctx.app.registry.page_class("conversor")(ctx)
    qtbot.addWidget(page)
    return ctx, page


def test_page_preconfigured_by_search(qtbot, tool_context, tmp_path):
    _, page = make_page(qtbot, tool_context)
    page.apply_params({"origem": "foto", "destino": "pdf", "intruso": 1})
    assert page.target.currentData() == "pdf"
    assert ".jpg" in page.drop.extensions and ".mp4" not in page.drop.extensions
    assert "imagem → PDF" in page.preset.text()
    page.set_sources([image(tmp_path / "a.jpg")])
    assert page.target.currentData() == "pdf" and page.run_button.isEnabled()

    page.apply_params({"origem": "mp4", "destino": "mp3"})
    assert page.sources == [] and page.drop.extensions == (".mp4",)
    assert page.target.currentData() == "mp3"
    page.apply_params({"origem": "video", "destino": "audio", "modo": "converter"})
    assert page.target.currentData() == "mp3"
    page.apply_params({"modo": "compactar", "origem": "imagem", "qualidade": "baixa"})
    assert page.mode.currentData() == "compactar" and page.quality.currentData() == "baixa"
    page.apply_params({"origem": "nada", "destino": 5})
    assert page.preset.text() == ""


def test_page_converts_and_saves(qtbot, tool_context, tmp_path, monkeypatch, loop):
    from featherbox.ui import dialogs

    ctx, page = make_page(qtbot, tool_context)
    source = image(tmp_path / "foto.png")
    page.apply_params({"origem": "imagem", "destino": "pdf"})
    page.set_sources([source])
    page.start()
    _finish(loop, page.task)
    assert ctx.app.trash.count_pending() == 1, page.status.text()
    assert page.save_button.artifact.name == "foto.pdf"
    assert source.is_file()
    assert not list(ctx.app.paths.temp.iterdir())
    assert not ctx.app.hub.signals
    target = tmp_path / "saida" / "foto.pdf"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target and target.is_file()


def test_page_shows_error(qtbot, tool_context, tmp_path, loop):
    ctx, page = make_page(qtbot, tool_context)
    broken = tmp_path / "x.png"
    broken.write_bytes(b"lixo")
    page.set_sources([broken])
    page.start()
    _finish(loop, page.task)
    assert "corrompida" in page.status.text()
    assert ctx.app.trash.count_pending() == 0 and not list(ctx.app.paths.temp.iterdir())
    docs = tmp_path / "a.txt"
    docs.write_text("a")
    sound = tmp_path / "a.mp3"
    sound.write_bytes(b"a")
    page.set_sources([sound, docs])
    assert not page.run_button.isEnabled() and "em comum" in page.hint.text()


def test_opening_the_page_does_not_import_heavy_libraries():
    code = (
        "import sys; import featherbox.tools.conversor.ui; "
        "print([m for m in ('PIL','pypdf','pypdfium2','docx','reportlab','markdown_it') "
        "if m in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[4],
    )
    assert result.stdout.strip() == "[]", result.stderr


def test_docx_that_expands_too_much_is_refused(tmp_path, monkeypatch):
    from featherbox.tools.conversor import documents

    source = tmp_path / "a.docx"
    documents.write([documents.Block("paragraph", [documents.Run("a" * 50_000)])], source, "docx")
    assert documents.read(source)
    monkeypatch.setattr(documents, "MAX_DOCX_TEXT", source.stat().st_size + 20_000)
    with pytest.raises(logic.ConversionError, match="grande demais"):
        documents.read(source)


def test_docx_with_an_impossible_table_is_refused(tmp_path):
    import docx

    from featherbox.tools.conversor import documents

    source, document = tmp_path / "a.docx", docx.Document()
    cell = document.add_table(1, 1).rows[0].cells[0]
    cell.text = "olá"
    for columns, fits in ((3, True), (2000, False)):
        cell._tc.grid_span = columns
        document.save(source)
        if fits:
            assert len(documents.read(source)[0].rows[0]) == columns
        else:
            with pytest.raises(logic.ConversionError, match="colunas"):
                documents.read(source)
