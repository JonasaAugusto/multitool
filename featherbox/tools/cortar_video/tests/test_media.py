"""Cortes com o ffmpeg de verdade; sem ele na máquina, esses casos são pulados.

A prova não usa a conferência da ferramenta: decodifica a saída inteira, inclusive o que uma lista
de edição esconde, e procura no arquivo os bytes de tudo que está fora do trecho.
"""

import functools
import hashlib
import math
import subprocess
import threading
from array import array
from pathlib import Path

import pytest

from featherbox_kit import media
from featherbox_kit.files import saving_to

from .. import logic

try:
    TOOLS = media.find_tools()
except media.MediaError:
    TOOLS = None
pytestmark = pytest.mark.skipif(TOOLS is None, reason="ffmpeg não instalado")

LENGTH, START, END = 9, 5.0, 7.0  # o quadro-chave anterior a 5 s fica perto de 4 s
RATE = 8000
INSIDE, OUTSIDE = 440, 1500  # tons do trecho e do resto
EDIT_LISTS = (".mp4", ".mov")
H264 = ("-c:v", "libx264", "-preset", "veryfast", "-bf", "3", "-sc_threshold", "0", "-c:a", "aac")
VP9 = ("-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-c:a", "libopus")
HEVC = ("-c:v", "libx265", "-preset", "ultrafast", "-c:a", "aac", "-x265-params")
HEVC += ("log-level=none:open-gop=1:keyint=60:min-keyint=60:scenecut=0:bframes=3",)
MPEG2 = ("-c:v", "mpeg2video", "-bf", "2", "-sc_threshold", "1000000000", "-c:a", "aac")
CASES = {  # nome: (extensão, codificadores, legenda)
    "mp4": (".mp4", H264, "mov_text"),
    "mov": (".mov", H264, "mov_text"),
    "mkv": (".mkv", H264, "srt"),
    "webm": (".webm", VP9, "webvtt"),
    "ts": (".ts", H264, ""),
    "gop-aberto-mp4": (".mp4", HEVC, ""),
    "gop-aberto-mkv": (".mkv", HEVC, ""),
    "gop-aberto-ts": (".ts", HEVC, ""),
    "mpeg2-mp4": (".mp4", MPEG2, ""),
}


def ffmpeg(*arguments) -> bytes:
    command = [TOOLS.ffmpeg, "-nostdin", "-v", "error", "-y", *map(str, arguments)]
    return subprocess.run(command, check=True, capture_output=True).stdout


def digest(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def generate(path: Path, codecs: tuple[str, ...], subtitle: str = "") -> Path:
    """Quadros todos diferentes; o som é de um tom dentro do trecho e de outro fora."""
    tone = f"if(between(t,3.9,{END}),sin({INSIDE}*2*PI*t),sin({OUTSIDE}*2*PI*t))/4"
    noise = "(random(0)-0.5)/200"  # sem ele, pacotes de som iguais confundiriam a busca
    inputs = ["-f", "lavfi", "-i", f"testsrc2=s=160x120:r=30000/1001:d={LENGTH}"]
    inputs += ["-f", "lavfi", "-i", f"aevalsrc='{tone}+{noise}':s=48000:d={LENGTH}"]
    if subtitle:
        text = path.with_suffix(".srt")
        lines = [("01", "02", "SEGREDO-ANTES"), ("05", "06", "DENTRO"), ("08", "09", "DEPOIS-X")]
        text.write_text(
            "".join(
                f"{n}\n00:00:{a},000 --> 00:00:{b},000\n{words}\n\n"
                for n, (a, b, words) in enumerate(lines, start=1)
            )
        )
        inputs += ["-i", text, "-c:s", subtitle]
    ffmpeg(*inputs, "-g", "60", *codecs, path)
    return path


@pytest.fixture(scope="module")
def videos(tmp_path_factory):
    folder, made = tmp_path_factory.mktemp("videos"), {}

    def get(name: str) -> Path:
        if name not in made:
            suffix, codecs, subtitle = CASES[name]
            encoders = subprocess.run([TOOLS.ffmpeg, "-encoders"], capture_output=True, text=True)
            if codecs[1] not in encoders.stdout:
                pytest.skip(f"ffmpeg sem {codecs[1]}")
            made[name] = generate(folder / f"{name}{suffix}", codecs, subtitle)
        return made[name]

    return get


@functools.cache
def _opened(path: Path, _size: int, _changed: int) -> logic.Source:
    return logic.open_source(path, tools=TOOLS)


def opened(path: Path) -> logic.Source:
    """O mesmo original é cortado por vários testes: a leitura dele é feita uma vez só."""
    details = path.stat()
    return _opened(path, details.st_size, details.st_mtime_ns)


def cut(path: Path, output: Path, start=START, end=END, *, cancel=None, status=None, **options):
    source = opened(path)
    chosen = logic.plan(source, start, end, **options)
    with saving_to(output) as partial:
        logic.cut(source, chosen, partial, tools=TOOLS, cancel=cancel, status=status)
    return source, chosen


def everything(path: Path) -> list:
    """Opções para ler também o que a lista de edição esconde."""
    return [*(("-ignore_editlist", "1") if path.suffix in EDIT_LISTS else ()), "-i", path]


def frames(path: Path, *, hidden: bool = False) -> list[str]:
    source = everything(path) if hidden else ["-i", path]
    text = ffmpeg(*source, "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "framemd5", "-")
    return [line.split(b",")[-1].strip().decode() for line in text.splitlines() if line[:1] != b"#"]


def loudness(path: Path, frequency: int) -> float:
    """Maior amplitude de ``frequency`` em janelas de 20 ms do som inteiro da saída."""
    raw = ffmpeg(*everything(path), "-map", "0:a:0", "-ac", "1", "-ar", RATE, "-f", "f32le", "-")
    samples, size = array("f", raw), RATE // 50
    angle = [2 * math.pi * frequency * n / RATE for n in range(size)]
    cosine, sine = [math.cos(a) for a in angle], [math.sin(a) for a in angle]
    best = 0.0
    for begin in range(0, len(samples) - size + 1, size // 2):
        window = samples[begin : begin + size]
        real = sum(a * b for a, b in zip(window, cosine, strict=True))
        other = sum(a * b for a, b in zip(window, sine, strict=True))
        best = max(best, math.hypot(real, other) * 2 / size)
    return best


def pieces(path: Path, first: float, last: float) -> tuple[set[bytes], set[bytes]]:
    """Um pedaço de cada pacote do original: os de dentro e os de fora do trecho."""
    command = [TOOLS.ffprobe, "-v", "error", "-of", "csv=p=0"]
    command += ["-show_entries", "packet=pts_time,size,pos", str(path)]
    lines = subprocess.run(command, check=True, capture_output=True, text=True).stdout.split()
    data, inside, outside = path.read_bytes(), set(), set()
    for line in lines:
        time, size, position = line.split(",")[:3]
        if int(size) >= 72:  # 24 bytes para pular o cabeçalho que o MKV põe antes
            piece = data[int(position) + 24 : int(position) + 64]
            (inside if first - 0.002 <= float(time) < last else outside).add(piece)
    return inside, outside - inside


@pytest.mark.parametrize("name", CASES)
def test_nothing_from_outside_is_left(videos, tmp_path, name):
    path, output = videos(name), tmp_path / f"corte{CASES[name][0]}"
    before = digest(path)
    source, chosen = cut(path, output)
    assert digest(path) == before
    assert 3.9 < chosen.start < 4.1 and END - 0.2 < chosen.end <= END

    # Imagem: exatamente os quadros do trecho, na ordem, também contando os escondidos.
    shown = sorted(t for t in source.times if 0 <= t < math.inf)
    wanted = [n for n, t in enumerate(shown) if chosen.start - 0.001 <= t < chosen.end - 0.001]
    original = frames(path)
    assert len(original) == len(shown) and len(set(original)) == len(original)
    expected = [original[n] for n in wanted]
    assert frames(output, hidden=True) == expected
    if output.suffix in EDIT_LISTS:
        assert frames(output) == expected

    # Som: nenhuma janela com o tom de fora.
    assert loudness(path, OUTSIDE) > 0.2 and loudness(output, INSIDE) > 0.2
    assert loudness(output, OUTSIDE) < 0.02

    data = output.read_bytes()
    if output.suffix != ".ts":  # em TS, cada pacote é partido em pedaços de 184 bytes
        inside, outside = pieces(path, chosen.start, chosen.end)
        assert len(outside) > 100 and sum(piece in data for piece in inside) > 50
        assert not any(piece in data for piece in outside)
    if CASES[name][2]:
        assert b"DENTRO" in data and b"SEGREDO" not in data and b"DEPOIS-X" not in data


@pytest.mark.parametrize("name", ["mp4", "ts", "gop-aberto-mp4"])
def test_from_the_beginning_and_to_the_end(videos, tmp_path, name):
    path = videos(name)
    original = frames(path)
    source, first = cut(path, tmp_path / f"a{path.suffix}", 0, 3)
    kept = frames(tmp_path / f"a{path.suffix}", hidden=True)
    assert first.start == 0 and kept == original[: len(kept)] and 80 <= len(kept) <= 90
    cut(path, tmp_path / f"b{path.suffix}", 5, source.info.duration, snap="seguinte")
    kept = frames(tmp_path / f"b{path.suffix}", hidden=True)
    assert kept == original[-len(kept) :] and 80 <= len(kept) <= 95


def test_original_that_already_hides_a_part(videos, tmp_path):
    hiding = tmp_path / "escondido.mp4"
    ffmpeg("-ss", "3", "-i", videos("mp4"), "-map", "0:v", "-map", "0:a", "-c", "copy", hiding)
    hidden = len(frames(hiding, hidden=True)) - len(frames(hiding))
    assert hidden > 20  # o ffmpeg guardou o que veio antes
    with pytest.raises(logic.CutError, match="corte exato"):
        cut(hiding, tmp_path / "nao.mp4", 0, 2)
    output = tmp_path / "corte.mp4"
    _, chosen = cut(hiding, output, 0, 4, snap="seguinte")
    assert 0.9 < chosen.start < 1.1
    assert frames(output, hidden=True) == frames(output)
    assert set(frames(output)) <= set(frames(hiding))
    assert loudness(output, OUTSIDE) < 0.02
    exact = tmp_path / "exato.mp4"
    cut(hiding, exact, 0, 2, exact=True)
    assert len(frames(exact, hidden=True)) in (59, 60)


def test_original_that_hides_only_sound(videos, tmp_path):
    hiding = tmp_path / "som.mp4"
    key = logic.plan(logic.open_source(videos("mp4")), START, END).start
    ffmpeg(
        "-ss", f"{key:.6f}", "-i", videos("mp4"), "-map", "0:v", "-map", "0:a", "-c", "copy", hiding
    )
    source = logic.open_source(hiding)
    output = tmp_path / "corte.mp4"
    cut(hiding, output, 0, 2)
    sound = media.packets(TOOLS, output, media.probe(TOOLS, output).audios[0])
    before = media.packets(TOOLS, hiding, source.info.audios[0])
    assert sum("D" in flags for _, flags in before) > 1
    assert not any("D" in flags for _, flags in sound)


def without(option: str):
    """O comando sem uma das opções que descartam o que está fora."""
    real = logic._copy_arguments

    def changed(*arguments):
        command = real(*arguments)
        where = command.index(option)
        return command[:where] + command[where + 2 :]

    return changed


def leaking(source, plan, subtitles):
    """O comando comum, que guarda 2 s antes do início."""
    before = ("-ss", f"{plan.start + 1.9:.3f}", "-to", f"{plan.end:.3f}")
    return [*media.input_arguments(source.info.path, *before), "-map", "0:V:0", "-map", "0:a?"] + [
        *(("-map", "0:s?") if subtitles else ()),
        *("-c", "copy", "-f", logic._COPY[source.info.path.suffix][1]),
    ]


@pytest.mark.parametrize(
    "name, fault",
    [("mp4", "-bsf:v"), ("mp4", "-bsf:a"), ("mp4", "-bsf:s"), ("mp4", "comum")]
    + [("mkv", "comum"), ("ts", "comum"), ("gop-aberto-mkv", "-bsf:v")],
)
def test_a_leaking_output_is_refused(videos, tmp_path, monkeypatch, name, fault):
    path, output = videos(name), tmp_path / f"saida{CASES[name][0]}"
    monkeypatch.setattr(logic, "_copy_arguments", leaking if fault == "comum" else without(fault))
    with pytest.raises(logic.CutError, match="não cortou no ponto previsto"):
        cut(path, output)
    assert not list(tmp_path.iterdir())


def test_wrong_keyframe_with_the_right_length_is_refused(videos, tmp_path, monkeypatch):
    real = logic._copy_arguments

    def earlier(source, plan, subtitles):
        moved = logic.plan(source, plan.start - 2, plan.end - 2)
        return real(source, moved, subtitles)

    monkeypatch.setattr(logic, "_copy_arguments", earlier)
    with pytest.raises(logic.CutError, match="não cortou no ponto previsto"):
        cut(videos("mkv"), tmp_path / "saida.mkv")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("name", ["mp4", "gop-aberto-ts"])
def test_exact_cut(videos, tmp_path, name):
    path, output = videos(name), tmp_path / "exato.mp4"
    before = digest(path)
    source, _ = cut(path, output, exact=True)
    found = media.probe(TOOLS, output)
    assert found.duration == pytest.approx(END - START, abs=0.05)
    assert len(frames(output, hidden=True)) in (59, 60)
    assert digest(path) == before
    # O primeiro e o último quadro são os do trecho pedido, sem partir do quadro-chave.
    shown = sorted(t for t in source.times if 0 <= t < math.inf)
    wanted = [n for n, t in enumerate(shown) if START <= t < END]
    original, kept = gray(path), gray(output)
    for frame, place in ((kept[0], wanted[0]), (kept[-1], wanted[-1])):
        nearest = min(range(len(original)), key=lambda n: distance(original[n], frame))
        assert nearest in wanted and abs(nearest - place) <= 1
    # O som é o do original entre os dois instantes; depois disso, só silêncio do codificador.
    expected, sound = samples(path, START, END), samples(output)
    assert len(sound) <= len(expected) + RATE // 20
    assert sum(abs(a - b) for a, b in zip(sound, expected, strict=False)) / len(expected) < 0.01
    assert max(map(abs, sound[len(expected) + 8 :]), default=0) < 0.02


def samples(path: Path, start: float = 0, end: float = LENGTH) -> array:
    options = ("-ss", start, "-to", end, "-map", "0:a:0", "-ac", "1", "-ar", RATE, "-f", "f32le")
    return array("f", ffmpeg("-i", path, *options, "-"))


def gray(path: Path) -> list[bytes]:
    options = ("-fps_mode", "passthrough", "-vf", "scale=80:60", "-pix_fmt", "gray")
    raw = ffmpeg("-i", path, "-map", "0:v:0", *options, "-f", "rawvideo", "-")
    return [raw[n : n + 4800] for n in range(0, len(raw), 4800)]


def distance(first: bytes, second: bytes) -> int:
    return sum(abs(a - b) for a, b in zip(first[::5], second[::5], strict=True))


def test_avi_only_exact_and_odd_size(tmp_path):
    path = tmp_path / "a.avi"
    size = "testsrc2=s=161x121:r=25:d=3"
    ffmpeg("-f", "lavfi", "-i", size, "-c:v", "ffv1", path)
    assert logic.open_source(path).copy_problem
    cut(path, tmp_path / "b.mp4", 1, 2, exact=True)
    found = media.probe(TOOLS, tmp_path / "b.mp4")
    assert (found.video.width, found.video.height) == (160, 120)
    assert found.duration == pytest.approx(1, abs=0.05)


def test_variable_frame_rate(videos, tmp_path):
    path = tmp_path / "a.mp4"
    few = "select='lt(n,60)+not(mod(n,20))'"  # depois de 2 s, um quadro a cada 0,67 s
    ffmpeg("-i", videos("mp4"), "-vf", few, "-fps_mode", "vfr", "-g", "4", *H264, "-sn", path)
    for exact in (False, True):
        output = tmp_path / f"b{exact}.mp4"
        source, chosen = cut(path, output, 3.5, 6.5, exact=exact)
        inside = [t for t in source.times if chosen.start - 0.001 <= t < chosen.end - 0.001]
        assert 3 <= len(frames(output, hidden=True)) == len(inside)


def test_names_with_symbols(videos, tmp_path):
    path = tmp_path / "vídeo d'água [1] 100%.mp4"
    path.write_bytes(videos("mp4").read_bytes())
    output = tmp_path / "saída d'água [2] %03d.mp4"
    cut(path, output)
    assert output.is_file() and len(list(tmp_path.iterdir())) == 2


@pytest.mark.parametrize("stage", ["Cortando", "Conferindo", "Recodificando"])
def test_cancel_leaves_nothing(videos, tmp_path, stage):
    cancel = threading.Event()

    class Watcher(logic.Status):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if value == stage:
                cancel.set()

    before = digest(videos("mp4"))
    with pytest.raises(logic.Cancelled):
        exact = stage == "Recodificando"
        cut(videos("mp4"), tmp_path / "a.mp4", cancel=cancel, status=Watcher(), exact=exact)
    assert not list(tmp_path.iterdir()) and digest(videos("mp4")) == before


def test_original_is_never_the_destination(videos):
    path = videos("mp4")
    source, before = logic.open_source(path), digest(path)
    with pytest.raises(logic.CutError, match="nunca é alterado"):
        logic.cut(source, logic.plan(source, START, END), path)
    assert digest(path) == before


def test_sound_only_file(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "sine=d=1", tmp_path / "a.wav")
    with pytest.raises(logic.CutError, match="não tem vídeo"):
        logic.open_source(tmp_path / "a.wav")


@pytest.mark.parametrize(
    "name, exact",
    [("mp4", True), ("mp4", False), ("gop-aberto-mkv", False), ("gop-aberto-ts", False)],
)
def test_preview_shows_the_first_and_the_last_frame_of_the_cut(videos, tmp_path, name, exact):
    path = videos(name)
    source = logic.open_source(path)
    chosen = logic.plan(source, START + 2, END + 1.5, exact=exact, snap="seguinte")
    shown = sorted(t for t in source.times if 0 <= t < math.inf)
    wanted = [n for n, t in enumerate(shown) if chosen.start - 0.001 <= t < chosen.end - 0.001]
    original = gray(path)
    for time, place in ((chosen.start, wanted[0]), (logic.last_frame(source, chosen), wanted[-1])):
        picture = tmp_path / "quadro.png"
        picture.write_bytes(logic.preview(source, time))
        frame = gray(picture)[0]
        assert min(range(len(original)), key=lambda n: distance(original[n], frame)) == place


def test_location_is_found_and_stays_in_the_cut(videos, tmp_path):
    assert not logic.open_source(videos("mp4")).has_location
    path, output = tmp_path / "a.mp4", tmp_path / "b.mp4"
    tags = ("-metadata", "location=-10.5-020.5/", "-metadata", "title=FICTICIO", "-sn")
    ffmpeg("-i", videos("mp4"), "-map", "0:V", "-map", "0:a", "-c", "copy", *tags, path)
    source, _ = cut(path, output)
    assert source.has_location and logic.open_source(output).has_location
    assert b"FICTICIO" in output.read_bytes()


def test_the_check_has_real_progress(videos, tmp_path):
    seen = []

    class Watcher(logic.Status):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if name == "fraction" and self.stage == "Conferindo":
                seen.append(value)

    cut(videos("mp4"), tmp_path / "a.mp4", status=Watcher())
    assert seen == sorted(seen) and seen[0] == 0 and seen[-1] == 1
