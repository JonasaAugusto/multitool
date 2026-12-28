"""Várias imagens ao mesmo tempo: mesmo resultado de uma por vez, teto de memória e cancelamento."""

import multiprocessing
import os
import threading
import time
import zipfile
from pathlib import Path

import pytest

from .. import logic, pool, worker

GIB = 2**30


def photo(path: Path, size=(320, 240), seed=0):
    from PIL import Image

    Image.effect_noise(size, 20 + seed).convert("RGB").save(path)
    return path


def photos(folder: Path, count: int, extension="jpg"):
    return [photo(folder / f"foto{index:02d}.{extension}", seed=index) for index in range(count)]


def convert(tmp_path, sources, target, name, **options):
    workdir = tmp_path / name
    workdir.mkdir()
    status = logic.Status()
    outcome = logic.run(logic.Job(tuple(sources), target, **options), workdir, status=status)
    return outcome, status


def members(path: Path):
    with zipfile.ZipFile(path) as archive:
        return [(info.filename, archive.read(info)) for info in archive.infolist()]


def one_at_a_time(monkeypatch):
    monkeypatch.setattr(logic, "_together", lambda job: ())


def task(source: Path, destination: Path, target="webp"):
    return logic._task(logic.Job((source,), target), (source,), destination)


def tasks_for(tmp_path, sources, target="webp"):
    return [task(s, tmp_path / f"saida{i}.{target}", target) for i, s in enumerate(sources)]


# Substitutos de ``worker.serve``: funções de módulo, porque o processo novo as importa pelo nome.
def log(task, text):
    # Um arquivo por registro: vários processos escrevendo no mesmo perderiam linhas.
    folder = Path(task["destination"]).parent / "registro"
    folder.mkdir(exist_ok=True)
    (folder / f"{time.time_ns()} {text} {Path(task['sources'][0]).stem}").touch()


def record(folder: Path) -> list[tuple[str, str]]:
    """(começo ou fim, imagem) na ordem em que aconteceram; no empate, o fim vem antes."""
    events = [path.name.split() for path in (folder / "registro").iterdir()]
    events.sort(key=lambda event: (int(event[0]), event[1] == "começo"))
    return [(kind, name) for _, kind, name in events]


def fixed_memory_server(connection):
    """Diz que cada imagem pede 1 GB (10 GB se o nome começa com "enorme") e registra o período."""
    while (task := connection.recv()) is not None:
        huge = Path(task["sources"][0]).name.startswith("enorme")
        connection.send(("size", (10 if huge else 1) * GIB))
        if connection.recv() != "go":
            return
        log(task, "começo")
        time.sleep(0.3)
        result = worker._attempt(task)
        log(task, "fim")
        connection.send(result)


def half_written_server(connection):
    """Deixa o destino pela metade e não termina."""
    task = connection.recv()
    connection.send(("size", 1))
    connection.recv()
    Path(task["destination"]).write_bytes(b"pela metade")
    time.sleep(60)


def dying_server(connection):
    task = connection.recv()
    if Path(task["sources"][0]).stem == "foto01":
        os._exit(7)
    connection.send(("size", 1))
    connection.recv()
    connection.send(worker._attempt(task))
    worker.serve(connection)


def running_together(folder: Path) -> int:
    """Maior número de imagens em andamento ao mesmo tempo, pelo registro dos processos."""
    most = now = 0
    for kind, _ in record(folder):
        now += 1 if kind == "começo" else -1
        most = max(most, now)
    return most


# -- resultado igual ------------------------------------------------------------
@pytest.mark.parametrize(
    "target,options",
    [
        ("webp", {}),
        ("png", {"max_side": 200}),
        ("pdf", {"merge": False}),
        ("jpg", {"mode": "compactar", "quality": "baixa"}),
    ],
)
def test_parallel_gives_the_same_bytes_names_and_order(tmp_path, monkeypatch, target, options):
    sources = photos(tmp_path, 5, "png" if target != "png" else "jpg")
    together, status = convert(tmp_path, sources, target, "juntas", **options)
    assert status.fraction == 1.0
    one_at_a_time(monkeypatch)
    alone, _ = convert(tmp_path, sources, target, "uma-por-vez", **options)
    assert members(together.path) == members(alone.path)
    assert [name for name, _ in members(together.path)][0].startswith("foto00")
    assert (together.name, together.before, together.notes) == (
        alone.name,
        alone.before,
        alone.notes,
    )


def test_notes_and_kept_files_are_the_same(tmp_path, monkeypatch):
    from PIL import Image

    sources = photos(tmp_path, 3, "png")
    small = tmp_path / "pequena.jpg"
    Image.effect_noise((300, 300), 60).convert("RGB").save(small, quality=5)
    sources.insert(1, small)
    together, _ = convert(tmp_path, sources, "jpg", "juntas", mode="compactar", quality="alta")
    one_at_a_time(monkeypatch)
    alone, _ = convert(tmp_path, sources, "jpg", "uma", mode="compactar", quality="alta")
    assert together.notes == alone.notes == ["pequena.jpg já estava compacto: mantido como era."]
    assert members(together.path) == members(alone.path)
    assert [name for name, _ in members(together.path)][1] == "pequena.jpg"


def test_mixed_batch_keeps_the_order_and_the_progress_only_grows(tmp_path, monkeypatch):
    sources = photos(tmp_path, 3, "png")
    text = tmp_path / "nota.pdf"
    logic.run(logic.Job((photo(tmp_path / "p.jpg"),), "pdf"), tmp_path / "w0")
    text.write_bytes((tmp_path / "w0" / "0000" / "saida.pdf").read_bytes())
    sources = [sources[0], text, sources[1], tmp_path / "copia.jpg", sources[2]]
    photo(sources[3])

    seen = []

    class Watched(logic.Status):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if name == "fraction":
                seen.append(value)

    workdir = tmp_path / "juntas"
    workdir.mkdir()
    together = logic.run(logic.Job(tuple(sources), "jpg"), workdir, status=Watched())
    assert seen == sorted(seen) and seen[-1] == 1.0
    one_at_a_time(monkeypatch)
    alone, _ = convert(tmp_path, sources, "jpg", "uma")
    assert members(together.path) == members(alone.path)
    assert [name for name, _ in members(together.path)] == [
        "foto00.jpg",
        "nota.jpg",
        "foto01.jpg",
        "copia.jpg",
        "foto02.jpg",
    ]


def test_stage_says_how_many_are_ready(tmp_path):
    stages = []

    class Watched(logic.Status):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if name == "stage":
                stages.append(value)

    workdir = tmp_path / "w"
    workdir.mkdir()
    logic.run(logic.Job(tuple(photos(tmp_path, 3)), "png"), workdir, status=Watched())
    assert stages[1:5] == [f"Imagens: {ready} de 3 prontas" for ready in range(4)]


def test_only_images_with_their_own_output_go_together(tmp_path):
    first, second = photos(tmp_path, 2)
    audio, text = tmp_path / "a.mp3", tmp_path / "a.txt"
    assert logic._together(logic.Job((first, second), "png")) == (0, 1)
    assert logic._together(logic.Job((first,), "png")) == ()
    assert logic._together(logic.Job((first, second), "zip")) == ()
    assert logic._together(logic.Job((first, second), "jpg")) == ()  # cópias
    assert logic._together(logic.Job((audio, audio), "wav")) == ()
    assert logic._together(logic.Job((text, text), "pdf")) == ()
    assert logic._together(logic.Job((first, text, second), "pdf")) == (0, 2)


# -- teto de memória -------------------------------------------------------------
def test_images_run_together_when_memory_allows(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "serve", fixed_memory_server)
    sources = photos(tmp_path, 6)
    results = pool.convert_all(
        tasks_for(tmp_path, sources), cancel=threading.Event(), workers=3, budget=lambda: 4 * GIB
    )
    assert results == [str(tmp_path / f"saida{i}.webp") for i in range(6)]
    assert running_together(tmp_path) == 3


def test_low_ceiling_goes_one_at_a_time_and_finishes(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "serve", fixed_memory_server)
    sources = photos(tmp_path, 5)
    ready = []
    results = pool.convert_all(
        tasks_for(tmp_path, sources),
        cancel=threading.Event(),
        done=ready.append,
        workers=4,
        budget=lambda: GIB,
    )
    assert all(Path(result).is_file() for result in results)
    assert ready == [1, 2, 3, 4, 5]
    assert running_together(tmp_path) == 1


def test_ceiling_limits_the_sum(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "serve", fixed_memory_server)
    results = pool.convert_all(
        tasks_for(tmp_path, photos(tmp_path, 6)),
        cancel=threading.Event(),
        workers=4,
        budget=lambda: 2 * GIB,
    )
    assert all(Path(result).is_file() for result in results)
    assert running_together(tmp_path) == 2


def test_image_larger_than_the_ceiling_passes_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "serve", fixed_memory_server)
    sources = photos(tmp_path, 2) + [photo(tmp_path / "enorme.jpg")] + photos(tmp_path, 4)[2:]
    results = pool.convert_all(
        tasks_for(tmp_path, sources), cancel=threading.Event(), workers=4, budget=lambda: 4 * GIB
    )
    assert all(Path(result).is_file() for result in results)
    events = record(tmp_path)
    start = events.index(("começo", "enorme"))
    assert events[start + 1] == ("fim", "enorme")  # nada começou enquanto ela andava
    before = [kind for kind, _ in events[:start]]
    assert before.count("começo") == before.count("fim")  # e ela esperou as outras terminarem


def test_budget_follows_the_free_memory():
    assert pool.memory_budget(lambda: 3 * GIB) == 3 * GIB // 2
    assert pool.memory_budget(lambda: 64 * GIB) == pool.MEMORY_CEILING
    assert pool.memory_budget(lambda: None) == GIB
    assert 0 < pool.memory_budget() <= pool.MEMORY_CEILING


def test_estimate_reads_the_header_and_counts_the_frames(tmp_path, monkeypatch):
    from PIL import Image, ImageFile

    from .. import images

    still = photo(tmp_path / "a.png", (400, 300))
    frames = [Image.effect_noise((200, 100), 10 + i).convert("P") for i in range(10)]
    animation = tmp_path / "a.gif"
    frames[0].save(animation, save_all=True, append_images=frames[1:])
    broken = tmp_path / "x.jpg"
    broken.write_bytes(b"nada" * 50)
    monkeypatch.setattr(ImageFile.ImageFile, "load", lambda self: pytest.fail("decodificou"))

    base = images._PROCESS_BYTES
    assert images.memory_estimate(still, "webp") == base + 400 * 300 * images._STILL_BYTES
    one = 200 * 100
    whole = base + one * images._STILL_BYTES + 10 * one * images._FRAME_BYTES
    assert images.memory_estimate(animation, "webp") == whole
    assert images.memory_estimate(animation, "png") == base + one * images._STILL_BYTES
    quarter = base + one * images._STILL_BYTES + 10 * one * images._FRAME_BYTES // 4
    assert images.memory_estimate(animation, "gif", max_side=100) == quarter
    assert images.memory_estimate(broken, "png") == base
    monkeypatch.setattr(images, "MAX_ANIMATION_PIXELS", 3 * one)
    capped = base + one * images._STILL_BYTES + 3 * one * images._FRAME_BYTES
    assert images.memory_estimate(animation, "webp") == capped
    # A maior animação aceita, sozinha, é o teto do que anda junto.
    assert images._FRAME_BYTES * 1_000_000_000 <= pool.MEMORY_CEILING


# -- cancelamento e erro ---------------------------------------------------------
def test_cancel_leaves_no_process_no_thread_and_no_partial_file(tmp_path, monkeypatch):
    sources = photos(tmp_path, 6)
    workdir = tmp_path / "w"
    workdir.mkdir()
    cancel = threading.Event()
    monkeypatch.setattr(worker, "serve", half_written_server)
    threads = set(threading.enumerate())
    timer = threading.Timer(1.5, cancel.set)
    timer.start()
    started = time.perf_counter()
    with pytest.raises(logic.Cancelled, match="^Conversão cancelada.$"):
        logic.run(logic.Job(tuple(sources), "webp"), workdir, cancel=cancel)
    timer.join()
    assert time.perf_counter() - started < 15
    assert not multiprocessing.active_children()
    assert set(threading.enumerate()) == threads
    assert [p for p in workdir.rglob("*") if p.is_file()] == []


def test_cancel_before_starting_opens_nothing(tmp_path):
    cancel = threading.Event()
    cancel.set()
    workdir = tmp_path / "w"
    workdir.mkdir()
    with pytest.raises(logic.Cancelled):
        logic.run(logic.Job(tuple(photos(tmp_path, 3)), "png"), workdir, cancel=cancel)
    assert not multiprocessing.active_children()
    assert list(workdir.iterdir()) == []


def test_real_cancel_in_the_middle(tmp_path, monkeypatch):
    monkeypatch.setattr(pool, "default_workers", lambda: 2)
    sources = [photo(tmp_path / f"g{i}.png", (2400, 1800), seed=i) for i in range(6)]
    workdir = tmp_path / "w"
    workdir.mkdir()
    cancel, status = threading.Event(), logic.Status()
    threads = set(threading.enumerate())

    def watch():
        while not status.fraction and not cancel.wait(0.02):
            pass
        cancel.set()

    watcher = threading.Thread(target=watch)
    watcher.start()
    with pytest.raises(logic.Cancelled):
        logic.run(logic.Job(tuple(sources), "webp"), workdir, cancel=cancel, status=status)
    watcher.join()
    assert not multiprocessing.active_children()
    assert set(threading.enumerate()) == threads
    finished = round(status.fraction * 6)
    assert len([p for p in workdir.rglob("saida.webp")]) == finished  # só as que terminaram


def test_error_is_the_same_as_one_at_a_time(tmp_path, monkeypatch):
    sources = photos(tmp_path, 6)
    for index in (2, 4):
        sources[index].write_bytes(b"isto nao e uma imagem" * 20)
    with pytest.raises(logic.ConversionError) as together:
        convert(tmp_path, sources, "png", "juntas")
    assert not multiprocessing.active_children()
    one_at_a_time(monkeypatch)
    with pytest.raises(logic.ConversionError) as alone:
        convert(tmp_path, sources, "png", "uma")
    assert str(together.value) == str(alone.value)
    assert "foto02.jpg" in str(together.value)


def test_error_stops_the_later_images_and_keeps_the_earlier(tmp_path):
    sources = photos(tmp_path, 8)
    sources[3].write_bytes(b"isto nao e uma imagem" * 20)
    results = pool.convert_all(tasks_for(tmp_path, sources), cancel=threading.Event(), workers=2)
    assert all(isinstance(result, str) for result in results[:3])
    assert isinstance(results[3], logic.ConversionError)
    assert results[6:] == [None, None]  # nem começaram
    assert not multiprocessing.active_children()
    assert not (tmp_path / "saida3.webp").exists()


def test_process_that_dies_is_explained(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "serve", dying_server)
    workdir = tmp_path / "w"
    workdir.mkdir()
    with pytest.raises(logic.ConversionError, match=r"processo de conversão .*\(código 7\)"):
        logic.run(logic.Job(tuple(photos(tmp_path, 4)), "png"), workdir)
    assert not multiprocessing.active_children()
