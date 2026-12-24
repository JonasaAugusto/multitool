"""Legendas desenhadas com o ffmpeg de verdade; sem ele, ou sem o libass, são pulados."""

import hashlib
import os
import subprocess
import threading
import time
from array import array

import pytest

from featherbox_kit import media
from featherbox_kit.files import saving_to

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


# -- queima -------------------------------------------------------------------
@pytest.fixture
def burn(tmp_path, work):
    def make_output(video, subtitle, name="saida.mp4", *, cancel=None, status=None, **style):
        output = tmp_path / name
        with saving_to(output) as partial:
            result = logic.burn(
                video,
                subtitle,
                logic.Style(**style),
                partial,
                work,
                quality="baixa",
                tools=TOOLS,
                status=status,
                cancel=cancel,
            )
        return output, result

    return make_output


def at(path, seconds):
    return pixels(path, "-ss", seconds)


def test_burn_with_hard_names(video, subtitle, burn):
    status = logic.Status()
    output, result = burn(video, subtitle(), f"saída {HARD}.mp4", status=status)
    assert result.notes == () and abs(result.duration - 3) < 0.1 and status.fraction == 1
    assert letters(at(output, 0.5)) is None and letters(at(output, 2.2)) is None
    assert letters(at(output, 1.5))[2] > 0.8
    info = media.probe(TOOLS, output)
    assert [s.codec for s in info.streams] == ["h264", "aac"] and info.video.pix_fmt == "yuv420p"
    data = output.read_bytes()
    assert data.index(b"moov") < data.index(b"mdat")


@pytest.mark.parametrize("turn, name", [(90, "a.mp4"), (270, "b.mkv")])
def test_phone_rotation(tmp_path, subtitle, burn, shot, turn, name):
    lying = make(tmp_path / "deitado.mp4", sound=())
    phone = tmp_path / "celular.mp4"
    ffmpeg("-display_rotation", turn, "-i", lying, "-c", "copy", phone)
    line = subtitle(SRT.replace(PHRASE, f"{PHRASE} e uma frase longa, que não cabe numa linha"))
    output, _ = burn(phone, line, name)
    shown = media.probe(TOOLS, output).video
    assert (shown.width, shown.height, shown.rotation) == (HEIGHT, WIDTH, 0)
    for image in (at(output, 1.5), shot(phone, line)[0]):
        assert image[:2] == (HEIGHT, WIDTH)
        left, right, top, bottom = letters(image)
        assert left > 0.04 and right < 0.96 and top > 0.8 and 0.9 < bottom < 0.98


def test_odd_size_and_late_line(tmp_path, subtitle, burn):
    odd = tmp_path / "impar.mkv"
    ffmpeg("-f", "lavfi", "-i", "color=c=gray:s=321x241:d=3", "-c:v", "ffv1", odd)
    late = f"{SRT}\n2\n00:00:59,000 --> 00:01:00,000\nTarde\n"
    output, result = burn(odd, subtitle(late))
    assert media.probe(TOOLS, output).video.width == 320 and abs(result.duration - 3) < 0.1
    assert result.notes == ("Falas que começam depois do fim do vídeo não aparecem: 1.",)


@pytest.mark.parametrize("font", ["Noto Sans", "Arial"])
@pytest.mark.parametrize(
    "word", ["desproporcionadamente", "W" * 60, "https://exemplo.com/" + "i1" * 60]
)
def test_word_wider_than_the_image_is_not_cut(tmp_path, subtitle, shot, word, font):
    phone = make(tmp_path / "em-pe.mp4", size="360x640", sound=())
    text = f"{SRT.replace(PHRASE, word)}\n2\n00:00:02,000 --> 00:00:03,000\nVocê viu?\n"
    lines = subtitle(text)
    image, notes = shot(phone, lines, size=15, font=font)
    left, right, top, _ = letters(image)
    assert 0.03 < left < right < 0.97 and top > 0.05
    assert "para caber: 1." in notes[0]
    alone = subtitle(SRT.replace(PHRASE, "Você viu?"))
    assert (
        shot(phone, lines, 2.5, size=15, font=font)[0] == shot(phone, alone, size=15, font=font)[0]
    )


@pytest.mark.parametrize("word, warned", [("desproporcionadamente", True), ("palavra", False)])
@pytest.mark.parametrize("keep", [True, False])
def test_wide_word_in_ass_is_told_and_not_changed(tmp_path, subtitle, shot, word, warned, keep):
    phone = make(tmp_path / "em-pe.mp4", size="360x640", sound=())
    lines = subtitle(
        "[Script Info]\nPlayResX: 360\nPlayResY: 640\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, Alignment\n"
        "Style: Default,Noto Sans,50,&H00FFFFFF,2\n\n[Events]\nFormat: Start, End, Text\n"
        f"Dialogue: 0:00:01.00,0:00:02.00,uma {word}\n",
        "a.ass",
    )
    image, notes = shot(phone, lines, size=8, keep_original=keep)
    left, right, *_ = letters(image)
    assert (left < 0.01 and right > 0.95) == warned  # o aviso diz o que se vê na imagem
    assert any("pode sair cortada: 1." in note for note in notes) == warned


@pytest.mark.parametrize(
    "source, target, codec, expected",
    [
        ("a.mkv", "b.mp4", "flac", "aac"),
        ("a.mkv", "b.mkv", "flac", "flac"),
        ("a.mkv", "b.mp4", "libmp3lame", "mp3"),
        ("a.avi", "b.mkv", "pcm_s16le", "pcm_s16le"),
        ("a.ts", "b.mp4", "aac", "aac"),
    ],
)
def test_sound_is_copied_when_possible(tmp_path, subtitle, burn, source, target, codec, expected):
    video = make(tmp_path / source, sound=("-c:a", codec))
    output, result = burn(video, subtitle(), target)
    assert [s.codec for s in media.probe(TOOLS, output).audios] == [expected]
    assert bool(result.notes) == (codec == "flac" and expected == "aac")
    assert letters(at(output, 1.5)) and not letters(at(output, 0.8))


def flash_and_beep(path) -> tuple[float, float]:
    """Instantes em que a imagem clareia e em que o tom começa.

    As duas faixas são lidas nas duas vezes: em TS, o ffmpeg conta o tempo só das que usa.
    """
    text = ffmpeg("-i", path, "-map", "0:v:0", "-vf",
                  "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-",
                  "-f", "null", "-", "-map", "0:a:0", "-f", "null", "-").decode()  # fmt: skip
    flash = None
    for line in text.splitlines():
        if line.startswith("frame:"):
            now = float(line.rpartition("pts_time:")[2])
        elif flash is None and float(line.partition("=")[2]) > 150:
            flash = now
    raw = ffmpeg("-i", path, "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0",
                 "-ac", "1", "-ar", "8000", "-f", "s16le", "-",
                 "-map", "0:v:0", "-c", "copy", "-f", "null", "-")  # fmt: skip
    beep = next(n for n, value in enumerate(array("h", raw)) if abs(value) > 1500) / 8000
    return flash, beep


@pytest.mark.parametrize(
    "source, target",
    [("a.mp4", "b.mp4"), ("a.mp4", "b.mkv"), ("a.mkv", "b.mp4"), ("a.ts", "b.mp4")],
)
def test_sound_stays_in_sync(tmp_path, subtitle, burn, source, target):
    """O som começa 0,4 s depois da imagem; o clarão e o tom são em 2 s."""
    video = tmp_path / source
    tone = "aevalsrc='if(gte(t,1.6),sin(2764*t)/2,0)':s=48000:d=2.6"
    ffmpeg("-f", "lavfi", "-i", "color=c=gray:s=160x90:r=30000/1001:d=3",
           "-itsoffset", "0.4", "-f", "lavfi", "-i", tone,
           "-vf", "drawbox=c=white:t=fill:enable='gte(t,2)'", *X264, "-bf", "2", "-c:a", "aac",
           video)  # fmt: skip
    output, _ = burn(video, subtitle(), target)
    before, after = flash_and_beep(video), flash_and_beep(output)
    assert abs(before[0] - before[1]) < 0.06
    assert abs((after[0] - after[1]) - (before[0] - before[1])) < 0.01


def test_other_tracks(tmp_path, subtitle, burn):
    text = tmp_path / "dentro.srt"
    text.write_text(SRT, encoding="utf-8")
    video = tmp_path / "faixas.mkv"
    sound = ["-f", "lavfi", "-i", "sine=d=3"]
    ffmpeg("-f", "lavfi", "-i", "color=c=gray:s=320x180:d=3", *sound, *sound, "-i", text,
           "-map", 0, "-map", 1, "-map", 2, "-map", 3, *X264, "-c:a:0", "aac", "-c:a:1", "flac",
           "-c:s", "srt", video)  # fmt: skip
    output, result = burn(video, subtitle())
    assert [s.codec for s in media.probe(TOOLS, output).streams] == ["h264", "aac", "aac"]
    assert len(result.notes) == 2 and "faixa separada" in result.notes[1]


def test_cancel_leaves_nothing(tmp_path, subtitle, burn, work):
    video = make(tmp_path / "longo.mp4", size="1280x720", seconds=30, sound=())
    before, status, cancel = digest(video), logic.Status(), threading.Event()
    seen = []

    def watch():
        while not status.fraction and time.monotonic() < limit:
            time.sleep(0.01)
        seen.append(status.fraction)
        cancel.set()

    limit = time.monotonic() + 30
    watcher = threading.Thread(target=watch)
    watcher.start()
    with pytest.raises(logic.Cancelled):
        burn(video, subtitle(), status=status, cancel=cancel)
    watcher.join()
    assert 0 < seen[0] < 1 and digest(video) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [work.name, "longo.mp4", f"{HARD}.srt"]
    )
    video.unlink()  # no Windows, falharia com o ffmpeg ainda aberto


def test_refused_outputs(tmp_path, video, subtitle, work):
    for target, options, reason in (
        (video, {}, "nunca é alterado"),
        (tmp_path / "a.avi", {}, ".mp4 ou .mkv"),
        (tmp_path / "a.mp4", {"quality": "ótima"}, "qualidade"),
    ):
        with pytest.raises(logic.BurnError, match=reason):
            logic.burn(video, subtitle(), logic.Style(), target, work, tools=TOOLS, **options)


def test_not_a_video(tmp_path, subtitle, work):
    song = tmp_path / "som.m4a"
    ffmpeg("-f", "lavfi", "-i", "sine=d=1", song)
    fake = tmp_path / "lista.mp4"
    fake.write_text("ffconcat version 1.0\nfile som.m4a\n")
    for path in (song, fake, tmp_path / "nada.mp4"):
        with pytest.raises(logic.BurnError):
            logic.burn(path, subtitle(), logic.Style(), tmp_path / "a.mp4", work, tools=TOOLS)
