"""Legendas desenhadas com o ffmpeg de verdade; sem ele, ou sem o libass, são pulados."""

import hashlib
import os
import subprocess

import pytest

from featherbox_kit import media

from .. import logic

try:
    TOOLS = logic.check_support()
except logic.BurnError:
    TOOLS = None
pytestmark = pytest.mark.skipif(TOOLS is None, reason="ffmpeg com libass não instalado")

HARD = "pasta d'água, [x] 100% ção; a=b"  # tudo que tem sentido no filtro e cabe num nome
if os.name != "nt":
    HARD += ' :"\\'
PHRASE = "Às vezes, ü ñ € — “fim” ção ã õ"
SRT = f"1\n00:00:01,000 --> 00:00:02,000\n{PHRASE}\n"
X264 = ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p")
WIDTH, HEIGHT = 640, 360


def ffmpeg(*arguments) -> bytes:
    command = [TOOLS.ffmpeg, "-nostdin", "-v", "error", "-y", *map(str, arguments)]
    return subprocess.run(command, check=True, capture_output=True).stdout


def digest(path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def make(path, *options, size=f"{WIDTH}x{HEIGHT}", seconds=3, sound=("-c:a", "aac")):
    """Vídeo todo cinza: qualquer ponto claro é legenda."""
    inputs = ["-f", "lavfi", "-i", f"color=c=gray:s={size}:r=25:d={seconds}"]
    if sound:
        inputs += ["-f", "lavfi", "-i", f"sine=f=440:r=48000:d={seconds}", *sound]
    ffmpeg(*inputs, *X264, *options, path)
    return path


def pixels(source, *before) -> tuple[int, int, bytes]:
    """Largura, altura e tons de cinza do primeiro quadro, como aparece na tela."""
    raw = ffmpeg(*before, "-i", source, "-frames:v", "1", "-pix_fmt", "gray", "-c:v", "pgm",
                 "-f", "image2pipe", "-")  # fmt: skip
    _, size, _, data = raw.split(b"\n", 3)
    width, height = map(int, size.split())
    return width, height, data


def letters(image) -> tuple[float, float, float, float] | None:
    """Onde há pontos claros: esquerda, direita, alto e baixo, de 0 a 1."""
    width, height, data = image
    rows = [y for y in range(height) if max(data[y * width : (y + 1) * width]) > 190]
    columns = [x for x in range(width) if max(data[x::width]) > 190]
    if not rows:
        return None
    return columns[0] / width, columns[-1] / width, rows[0] / height, rows[-1] / height


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    path = tmp_path_factory.mktemp("videos") / HARD
    path.mkdir()
    make(path / f"{HARD}.mp4")
    return path


@pytest.fixture
def video(folder):
    path = folder / f"{HARD}.mp4"
    before = digest(path)
    yield path
    assert digest(path) == before


@pytest.fixture
def subtitle(tmp_path):
    def write(content=SRT, name=f"{HARD}.srt", encoding="utf-8"):
        path = tmp_path / name
        path.write_bytes(content.encode(encoding))
        return logic.read_subtitle(path)

    return write


@pytest.fixture
def work(tmp_path):
    path = tmp_path / f"trabalho {HARD}"
    path.mkdir()
    yield path
    assert not list(path.iterdir())


@pytest.fixture
def shot(tmp_path, work):
    def take(video, subtitle, seconds=1.5, **style):
        data, notes = logic.preview(
            video, subtitle, logic.Style(**style), seconds, work, tools=TOOLS
        )
        image = tmp_path / "quadro.png"
        image.write_bytes(data)
        return pixels(image), notes

    return take


def test_preview_draws_only_during_the_line(video, subtitle, shot):
    image, notes = shot(video, subtitle(), 1.0)
    left, right, top, bottom = letters(image)
    assert notes == () and top > 0.8 and bottom < 0.97 and abs(left + right - 1) < 0.03
    for seconds in (0.9, 2.0):
        image, notes = shot(video, subtitle(), seconds)
        assert letters(image) is None and "Não há fala" in notes[0]


def test_position_and_size(video, subtitle, shot):
    small, _ = shot(video, subtitle(), position="topo")
    assert letters(small)[3] < 0.2
    large, _ = shot(video, subtitle(), size=8)
    assert letters(large)[1] - letters(large)[0] > 1.3 * (letters(small)[1] - letters(small)[0])


def test_every_encoding_draws_the_same(video, subtitle, shot):
    images = [
        shot(video, subtitle(encoding=encoding))[0]
        for encoding in ("utf-8", "utf-8-sig", "cp1252", "utf-16")
    ]
    assert letters(images[0]) and images.count(images[0]) == 4
    assert shot(video, subtitle(SRT.replace("ção", "cao")))[0] != images[0]


def test_text_that_looks_like_markup_is_drawn(video, subtitle, shot):
    def draw(text):
        return shot(video, subtitle(SRT.replace(PHRASE, text)))[0]

    empty = draw("a")
    assert letters(draw("{a} b"))[1] > letters(empty)[1]
    one_line = letters(draw("C:\\Nova"))
    assert one_line[3] - one_line[2] < 0.08  # sem quebra de linha


def test_overlapped_lines_do_not_cover_each_other(video, subtitle, shot):
    image, _ = shot(video, subtitle(f"{SRT}\n2\n00:00:01,200 --> 00:00:02,500\nOutra fala\n"))
    alone, _ = shot(video, subtitle())
    assert letters(image)[2] < letters(alone)[2] - 0.04


def test_missing_font_is_told(video, subtitle, shot):
    image, notes = shot(video, subtitle(), font="Fonte Que Não Existe")
    assert letters(image) and "“Fonte Que Não Existe” não foi encontrada" in notes[0]


def test_ass_embedded_font_is_not_loaded(video, subtitle, work):
    """O nome da fonte embutida continua desconhecido para o libass."""
    data = logic._FONT_FILE.read_bytes().replace(b"\0N\0o\0t\0o", b"\0X\0o\0t\0o")
    encoded = []
    for start in range(0, len(data), 3):  # formato de [Fonts]: 6 bits por letra
        chunk = data[start : start + 3]
        value = int.from_bytes(chunk.ljust(3, b"\0"), "big")
        encoded.append(
            "".join(chr((value >> s & 63) + 33) for s in (18, 12, 6, 0)[: len(chunk) + 1])
        )
    body = "".join(encoded)
    fonts = "\n".join(body[n : n + 80] for n in range(0, len(body), 80))
    text = (
        "[Script Info]\nPlayResX: 320\nPlayResY: 180\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, Alignment\n"
        "Style: Default,Xoto Sans,20,&H00FFFFFF,2\n\n"
        f"[Fonts]\nfontname: x_0.ttf\n{fonts}\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Olá\n"
    )
    (work / "legenda.ass").write_text(text, encoding="utf-8")
    (work / "fontes").mkdir()
    arguments = [*media.input_arguments(video), "-ss", "1.5", "-frames:v", "1", "-vf", logic._BURN]
    log = media.run(TOOLS, [*arguments, "-f", "null", "-"], cwd=work, verbose=True)
    assert "(Xoto Sans, 400, 0) -> XotoSans-Regular" in log  # sem a limpeza, ela é carregada
    (work / "legenda.ass").unlink()
    (work / "fontes").rmdir()
    _, notes = logic.preview(video, subtitle(text, "a.ass"), logic.Style(), 1.5, work, tools=TOOLS)
    assert "por segurança" in notes[0] and "“Xoto Sans” não foi encontrada" in notes[1]


@pytest.mark.parametrize("keep", [True, False])
def test_ass_and_ssa(video, subtitle, shot, keep):
    text = (
        "[Script Info]\nPlayResX: 640\nPlayResY: 360\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, Alignment\n"
        "Style: Default,Arial,40,&H00FFFFFF,8\n\n[Events]\n"
        "Format: Start, End, Text\nDialogue: 0:00:01.00,0:00:02.00,Ação\n"
    )
    image, _ = shot(video, subtitle(text, "a.ass"), keep_original=keep)
    assert letters(image)[3] < 0.2 if keep else letters(image)[2] > 0.8
    old = text.replace("V4+", "V4").replace(",8\n", ",6\n")
    assert shot(video, subtitle(old, "a.ssa"), keep_original=keep)[0] == image


def test_preview_after_the_end(video, subtitle, work):
    with pytest.raises(logic.BurnError, match="Não há imagem"):
        logic.preview(video, subtitle(), logic.Style(), 60, work, tools=TOOLS)
