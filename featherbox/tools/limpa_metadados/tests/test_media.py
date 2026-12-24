"""Áudio e vídeo com o ffmpeg de verdade. As mídias têm 1 segundo e são geradas na hora."""

import hashlib
import json
import subprocess
import threading

import pytest

from featherbox_kit.programs import ProgramResult, find_program

from .. import logic, media
from ..report import Cancelled, CleanError

FFMPEG, FFPROBE = find_program("ffmpeg"), find_program("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="precisa do ffmpeg")

IMAGE = ("-f", "lavfi", "-i", "testsrc2=s=64x48:r=10:d=1")
SOUND = ("-f", "lavfi", "-i", "sine=d=1")
WEBM = ("-c:v", "libvpx", "-c:a", "libvorbis")
MP4 = ("-c:v", "libx264", "-c:a", "aac", "-f", "mp4")
TIMECODE = ("-timecode", "01:00:00:00")  # vira uma faixa de dados
SECRET = {
    "title": "TITULO-SECRETO",
    "artist": "ARTISTA-SECRETA",
    "comment": "COMENTARIO-SECRETO",
    "creation_time": "2024-03-02T01:00:00Z",
    "location": "-11.1111-022.2222/",
}


def ffmpeg(*args) -> bytes:
    command = [FFMPEG, "-nostdin", "-v", "error", "-y", *map(str, args)]
    return subprocess.run(command, check=True, capture_output=True).stdout


def secrets(values=SECRET):
    return [arg for key, value in values.items() for arg in ("-metadata", f"{key}={value}")]


def probe(path):
    show = ("-show_format", "-show_streams", "-show_chapters", "-of", "json")
    output = subprocess.run([FFPROBE, "-v", "error", *show, path], check=True, capture_output=True)
    return json.loads(output.stdout)


def decoded(path) -> bytes:
    """Cada quadro e cada trecho de som já decodificados, com o instante em que aparecem."""
    return ffmpeg("-i", path, "-map", "0:V?", "-map", "0:a?", "-f", "framemd5", "-")


def assert_clean(source, copy):
    """Sem nenhum dado secreto, com som e imagem iguais e com o original intacto."""
    before = hashlib.sha256(source.read_bytes()).digest()
    report = logic.clean(source, copy)
    data = copy.read_bytes()
    assert not [word for word in (b"SECRET", b"-11.1", b"2024-03") if word in data]
    assert decoded(copy) == decoded(source) != b""
    assert hashlib.sha256(source.read_bytes()).digest() == before
    return report


def named(findings):
    return {item.name: item.detail for item in findings}


@needs_ffmpeg
@pytest.mark.parametrize(
    ("suffix", "codecs"), [("mp4", ()), ("m4v", MP4), ("mov", ()), ("mkv", ()), ("webm", WEBM)]
)
def test_video_loses_the_data_and_keeps_sound_and_image(tmp_path, suffix, codecs):
    source, copy = tmp_path / f"a.{suffix}", tmp_path / f"b.{suffix}"
    ffmpeg(*IMAGE, *SOUND, *codecs, *secrets(), source)
    report = assert_clean(source, copy)
    assert report.kind == suffix
    removed = named(report.removed)
    assert removed["Título"] == "TITULO-SECRETO" and "Data de criação" in removed
    assert removed["Localização (GPS)"] == ""
    assert not {"Título", "Localização (GPS)", "Data de criação"} & set(named(report.remaining))
    assert report.warnings == (media.CONTENT,)
    assert len(probe(copy)["streams"]) == 2


@needs_ffmpeg
def test_rotation_stays_and_cover_chapters_attachment_and_data_go(tmp_path):
    plain, cover = tmp_path / "plain.mp4", tmp_path / "capa.png"
    chapters, note = tmp_path / "capitulos.txt", tmp_path / "SECRET.txt"
    ffmpeg(*IMAGE, *SOUND, plain)
    ffmpeg("-f", "lavfi", "-i", "color=red:s=16x16", "-frames:v", "1", cover)
    note.write_text("SECRET")
    chapters.write_text(
        ";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=900\ntitle=CAPITULO-SECRETO\n"
    )
    source = tmp_path / "a.mp4"
    inputs = ("-display_rotation", "90", "-i", plain, "-i", cover, "-i", chapters)
    maps = ("-map", "0", "-map", "1", "-map_metadata", "2", "-map_chapters", "2")
    ffmpeg(*inputs, *maps, "-c", "copy", *TIMECODE, "-disposition:v:1", "attached_pic", source)
    assert {track["codec_type"] for track in probe(source)["streams"]} == {"video", "audio", "data"}

    report = assert_clean(source, tmp_path / "b.mp4")
    removed = named(report.removed)
    assert {"Capa ou miniatura", "Faixa de dados, como a de localização"} <= set(removed)
    assert removed["Capítulo"] == "CAPITULO-SECRETO"
    assert named(report.remaining)["Rotação do vídeo"] == "90 graus"
    result = probe(tmp_path / "b.mp4")
    assert [track["codec_type"] for track in result["streams"]] == ["video", "audio"]
    assert not result["chapters"]

    attached = tmp_path / "a.mkv"
    ffmpeg(
        *("-i", plain, "-attach", note, "-metadata:s:t", "mimetype=text/plain"),
        *("-metadata:s:t", "filename=SECRET.txt"),
        *("-map", "0:v", "-map", "0:a", "-c", "copy", attached),
    )
    assert named(assert_clean(attached, tmp_path / "b.mkv").removed)["Anexo"] == "SECRET.txt"


@needs_ffmpeg
@pytest.mark.parametrize(
    ("suffix", "codec"),
    [("mp3", ()), ("m4a", ()), ("flac", ()), ("ogg", ("-c:a", "libvorbis"))]
    + [("ogg", ("-c:a", "libopus")), ("opus", ()), ("wav", ())],
)
def test_sound_loses_the_data_and_is_the_same(tmp_path, suffix, codec):
    source, copy = tmp_path / f"a.{suffix}", tmp_path / f"b.{suffix}"
    ffmpeg(*SOUND, *codec, *secrets(), source)
    report = assert_clean(source, copy)
    assert report.kind == suffix
    assert named(report.removed)["Título"] == "TITULO-SECRETO"
    assert "Título" not in named(report.remaining)


@needs_ffmpeg
@pytest.mark.parametrize("suffix", ["mp3", "m4a", "flac"])
def test_cover_goes(tmp_path, suffix):
    cover, source = tmp_path / "capa.jpg", tmp_path / f"a.{suffix}"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=16x16", "-frames:v", "1", cover)
    maps = ("-map", "0", "-map", "1", "-c:v", "copy", "-disposition:v", "attached_pic")
    ffmpeg(*SOUND, "-i", cover, *maps, *secrets(), source)
    report = assert_clean(source, tmp_path / f"b.{suffix}")
    assert "Capa ou miniatura" in named(report.removed)
    assert len(probe(tmp_path / f"b.{suffix}")["streams"]) == 1


def ape_tag() -> bytes:
    item = (6).to_bytes(4, "little") + bytes(4) + b"Artist\0SECRET"
    sizes = b"".join(n.to_bytes(4, "little") for n in (2000, len(item) + 32, 1))
    header, footer = ((flag << 24).to_bytes(4, "little") + bytes(8) for flag in (0xA0, 0x80))
    return b"APETAGEX" + sizes + header + item + b"APETAGEX" + sizes + footer


@needs_ffmpeg
@pytest.mark.parametrize("suffix", ["mp3", "flac"])
def test_tags_glued_after_the_sound_go(tmp_path, suffix):
    """O ffmpeg copia para o arquivo novo, como se fosse som, o que vem depois do último quadro."""
    plain, source, copy = (tmp_path / f"{name}.{suffix}" for name in ("plain", "a", "b"))
    ffmpeg(*SOUND, "-write_id3v1" if suffix == "mp3" else "-vn", *("0",) * (suffix == "mp3"), plain)
    id3 = b"TAG" + b"SECRET".ljust(125, b"\0")
    lyrics = b"LYRICSBEGININF00006SECRET"
    lyrics += f"{len(lyrics):06d}LYRICS200".encode()
    old_lyrics = b"LYRICSBEGINSECRETLYRICSEND"
    for tail in (id3, b"TAG+" + b"SECRET".ljust(223) + id3, ape_tag(), lyrics, old_lyrics):
        for glued in (tail, ape_tag() + tail, tail + id3):
            source.write_bytes(plain.read_bytes() + glued)
            assert media._sound_end(source) == plain.stat().st_size
        assert "Etiqueta no fim do arquivo" in named(logic.clean(source, copy).removed)
        assert b"SECRET" not in copy.read_bytes() and decoded(copy) == decoded(plain)
        copy.unlink()


@pytest.mark.parametrize(
    "content",
    [
        b"APETAGEX" + b"\xff" * 24,
        b"som" + b"999999LYRICS200",
        b"LYRICSEND",
        b"TAG" + bytes(125),
        b"a",
    ],
)
def test_lying_tags_at_the_end_are_ignored(tmp_path, content):
    source = tmp_path / "a.mp3"
    source.write_bytes(content)
    assert media._sound_end(source) == len(content)


def test_endless_tags_at_the_end_are_refused(tmp_path):
    """Sem limite, cada etiqueta custava uma leitura: um arquivo grande prendia a limpeza."""
    source = tmp_path / "a.mp3"
    tag = b"APETAGEX" + bytes(24)
    source.write_bytes(b"ID3" + bytes(125) + tag * (2 * media._MAX_END_TAGS - 2))
    assert media._sound_end(source) == 128
    source.write_bytes(b"ID3" + bytes(125) + tag * (2 * media._MAX_END_TAGS))
    with pytest.raises(media.CleanError, match="corrompido"):
        media._sound_end(source)


@needs_ffmpeg
def test_sound_file_with_film_is_refused(tmp_path):
    source = tmp_path / "a.m4a"
    ffmpeg(*IMAGE, *SOUND, "-f", "mp4", source)
    with pytest.raises(CleanError, match="não só som"):
        logic.clean(source, tmp_path / "b.m4a")


@pytest.mark.parametrize(
    ("head", "suffix", "kind"),
    [
        (b"ID3\x04", ".mp3", "mp3"),
        (b"ID3\x04", ".flac", "flac"),
        (b"\xff\xfb\x90\x00", ".mp3", "mp3"),
        (b"\xff\xf1\x50\x80", ".mp3", None),  # AAC solto
        (b"OggS" + bytes(24) + b"OpusHead", ".ogg", "ogg"),
        (b"OggS" + bytes(24) + b"\x01vorbis", ".opus", "ogg"),
        (b"RF64\xff\xff\xff\xffWAVE", ".wav", "wav"),
        (b"RIFF\0\0\0\0AVI ", ".wav", None),
        (b"\0\0\0\x18ftypheic", ".mp4", None),
    ],
)
def test_kind_by_content(head, suffix, kind):
    assert media.detect(head, suffix) == kind


@needs_ffmpeg
def test_subtitles_are_kept_and_listed(tmp_path):
    text, source = tmp_path / "l.srt", tmp_path / "a.mkv"
    text.write_text("1\n00:00:00,000 --> 00:00:00,900\nfala visivel\n")
    ffmpeg(*IMAGE, "-i", text, *secrets(), source)
    report = assert_clean(source, tmp_path / "b.mkv")
    assert named(report.remaining)["Legendas, com o texto delas"] == "1"
    assert b"fala visivel" in (tmp_path / "b.mkv").read_bytes()


@needs_ffmpeg
def test_disguised_playlists_open_nothing(tmp_path):
    """Sem limitar os formatos, o ffmpeg abriria o arquivo citado na lista."""
    secret = tmp_path / "privado.mp4"
    ffmpeg(*IMAGE, secret)
    lists = {
        "concat": f"ffconcat version 1.0\nfile '{secret.name}'\n",
        "hls": f"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{secret.name}\n#EXT-X-ENDLIST\n",
    }
    for name, text in lists.items():
        source, copy = tmp_path / f"{name}.mp4", tmp_path / "copia.mp4"
        source.write_text(text)
        with pytest.raises(CleanError, match="não contém um arquivo MP4"):
            logic.clean(source, copy)
        # Mesmo que passasse pela leitura do começo do arquivo, o ffmpeg recusaria.
        with pytest.raises(CleanError, match="corrompido"):
            media.clean_media(source, copy, "mp4")
        assert not copy.exists()
    open_door = [FFPROBE, "-v", "error", "-protocol_whitelist", "file,pipe", "-show_streams"]
    output = subprocess.run([*open_door, tmp_path / "concat.mp4"], capture_output=True)
    assert b"codec_type=video" in output.stdout  # prova de que o ataque existe


@needs_ffmpeg
def test_fake_and_cut_files(tmp_path):
    source, copy = tmp_path / "a.mp4", tmp_path / "b.mp4"
    source.write_bytes(b"\0\0\0\x18ftypisom" + b"lixo" * 500)
    with pytest.raises(CleanError, match="corrompido") as caught:
        logic.clean(source, copy)
    assert "moov" not in str(caught.value) and not copy.exists()

    ffmpeg(*IMAGE, *SOUND, "-movflags", "+faststart", source)
    source.write_bytes(source.read_bytes()[:-4000])
    assert media.DAMAGED in logic.clean(source, copy).warnings


@needs_ffmpeg
def test_wrong_extension_says_the_right_one(tmp_path):
    source = tmp_path / "a.webm"
    ffmpeg(*IMAGE, "-f", "matroska", source)
    with pytest.raises(CleanError, match=r"é MKV, mas a extensão é \.webm"):
        logic.clean(source, tmp_path / "b.webm")


@needs_ffmpeg
def test_cancel_during_the_copy_leaves_nothing(tmp_path, monkeypatch):
    source, copy = tmp_path / "a.mp4", tmp_path / "b.mp4"
    ffmpeg(*IMAGE, source)
    cancel, real = threading.Event(), media.run_program

    def cancelled_later(args, **options):
        if "-n" in args:  # a cópia: o parcial já existe quando o usuário cancela
            copy.write_bytes(b"pela metade")
            cancel.set()
        return real(args, **options)

    monkeypatch.setattr(media, "run_program", cancelled_later)
    with pytest.raises(Cancelled):
        logic.clean(source, copy, cancel=cancel)
    assert [path.name for path in tmp_path.iterdir()] == ["a.mp4"]


def test_without_ffmpeg_or_space(tmp_path, monkeypatch):
    source = tmp_path / "a.mp4"
    source.write_bytes(b"\0\0\0\x18ftypisom" + b"\0" * 50)
    monkeypatch.setattr(media, "find_program", lambda name: None)
    with pytest.raises(CleanError, match="winget install"):
        logic.clean(source, tmp_path / "b.mp4")
    monkeypatch.setattr(media, "find_program", lambda name: f"C:/x/{name}.exe")
    monkeypatch.setattr(media.shutil, "disk_usage", lambda _: type("D", (), {"free": 10}))
    with pytest.raises(CleanError, match="espaço livre"):
        logic.clean(source, tmp_path / "b.mp4")
    assert not (tmp_path / "b.mp4").exists()


@needs_ffmpeg
@pytest.mark.parametrize("suffix", ["mkv", "webm"])
def test_text_inside_the_vorbis_header_goes(tmp_path, suffix):
    """Outros programas deixam ali os textos do arquivo OGG de origem; o ffmpeg não os mostra."""
    source = tmp_path / f"a.{suffix}"
    ffmpeg(*SOUND, "-c:a", "libvorbis", source)
    data = source.read_bytes()
    start = data.index(b"\x03vorbis") + 7
    size = int.from_bytes(data[start : start + 4], "little")
    text = b"TITLE=SECRET".ljust(size - 4, b"!")  # no lugar do nome do codificador
    numbers = [n.to_bytes(4, "little") for n in (0, 2, len(text))]  # mais o texto que já havia
    end = start + 4 + size + 4
    source.write_bytes(data[:start] + b"".join(numbers) + text + data[end:])
    assert len(source.read_bytes()) == len(data)

    report = assert_clean(source, tmp_path / f"b.{suffix}")
    assert named(report.removed)["Título"].startswith("SECRET")
    assert report.warnings == (media.CONTENT,)


@needs_ffmpeg
def test_a_copy_that_differs_is_refused(tmp_path, monkeypatch):
    source, copy = tmp_path / "a.mp4", tmp_path / "b.mp4"
    ffmpeg(*IMAGE, *SOUND, source)
    other = {
        "som": (*IMAGE, "-f", "lavfi", "-i", "sine=f=900:d=1"),
        "imagem": ("-f", "lavfi", "-i", "testsrc=s=64x48:r=10:d=1", *SOUND),
        "duração": ("-f", "lavfi", "-i", "testsrc2=s=64x48:r=10:d=2", *SOUND),
        "sincronia": ("-itsoffset", "0.5", "-i", source, "-i", source, "-map", "0:v")
        + ("-map", "1:a", "-c", "copy"),
        "rotação": ("-display_rotation", "90", "-i", source, "-c", "copy"),
        "faixa a menos": IMAGE,
    }
    real, args_of = media.run_program, {}

    def wrong_copy(args, **options):
        if "-n" not in args:
            return real(args, **options)
        ffmpeg(*args_of["now"], copy)
        return ProgramResult(0, b"", "")

    monkeypatch.setattr(media, "run_program", wrong_copy)
    for name, args in other.items():
        args_of["now"] = args
        with pytest.raises(CleanError, match="conferência"):
            logic.clean(source, copy)
            pytest.fail(name)
        assert not copy.exists()


@needs_ffmpeg
def test_lost_color_is_told(tmp_path, monkeypatch):
    source, real = tmp_path / "a.mp4", media.run_program
    ffmpeg(*IMAGE, *("-colorspace", "bt709", "-color_trc", "bt709"), source)
    assert media.LOOK_LOST not in logic.clean(source, tmp_path / "b.mp4").warnings

    def forget(args, **options):
        result = real(args, **options)
        if str(tmp_path / "c.mp4") in args and "json" in args:
            data = result.stdout.replace(b'"bt709"', b'"outra"')
            return ProgramResult(0, data, "")
        return result

    monkeypatch.setattr(media, "run_program", forget)
    assert media.LOOK_LOST in logic.clean(source, tmp_path / "c.mp4").warnings


def test_an_endless_list_of_errors_stops_the_program(monkeypatch):
    def noisy(args, *, on_line, **_):
        for _ in range(media.MAX_ERRORS + 1):
            on_line("erro inventado")
        return ProgramResult(0, b"", "")

    monkeypatch.setattr(media, "run_program", noisy)
    with pytest.raises(CleanError, match="corrompido"):
        media._run(["ffmpeg"], None, 1)


def test_media_limit_is_not_the_image_limit(tmp_path, monkeypatch):
    source = tmp_path / "a.mp4"
    source.write_bytes(b"\0\0\0\x18ftypisom" + b"\0" * 50)
    monkeypatch.setattr(logic.images, "MAX_BYTES", 10)
    assert logic.identify(source) == "mp4"
    monkeypatch.setattr(media, "MAX_BYTES", 10)
    with pytest.raises(CleanError, match="20 GB"):
        logic.identify(source)
