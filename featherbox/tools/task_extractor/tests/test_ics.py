from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from .. import ics
from ..logic import Task, TaskError, confirm, edit, parse_extraction

SAO_PAULO = timezone(timedelta(hours=-3))
NOW = datetime(2026, 12, 31, 23, 30, tzinfo=SAO_PAULO)


def read(data: bytes) -> list[dict[str, str]]:
    """Leitor mínimo da RFC 5545: confere as linhas, desdobra e devolve os eventos."""
    assert data.endswith(b"\r\n") and b"\n" not in data.replace(b"\r\n", b"")
    lines = data[:-2].split(b"\r\n")
    assert all(0 < len(line) <= 75 for line in lines)
    for line in lines:
        line.decode("utf-8")  # nenhuma dobra partiu uma letra
    text = data[:-2].decode("utf-8").replace("\r\n ", "")
    unfolded = text.split("\r\n")
    assert unfolded[0] == "BEGIN:VCALENDAR" and unfolded[-1] == "END:VCALENDAR"
    assert "VERSION:2.0" in unfolded and sum(x.startswith("PRODID:") for x in unfolded) == 1
    events, current = [], None
    for line in unfolded[1:-1]:
        name, _, value = line.partition(":")
        if line == "BEGIN:VEVENT":
            assert current is None
            current = {}
        elif line == "END:VEVENT":
            events.append(current)
            current = None
        elif current is not None:
            assert name not in current and name.partition(";")[0].isupper()
            current[name] = value
    assert current is None
    return events


def unescape(value: str) -> str:
    result, chars = "", iter(value)
    for char in chars:
        if char == "\\":
            char = next(chars)
            assert char in "\\;,nN"
            char = "\n" if char in "nN" else char
        else:
            assert char not in ";,"
        result += char
    return result


def event(**fields) -> dict[str, str]:
    data, left_out = ics.to_ics([Task(**{"title": "A", "due": "2026-01-09"} | fields)], now=NOW)
    assert left_out == ()
    (found,) = read(data)
    return found


@pytest.mark.parametrize(
    "due,start,end",
    [
        ("2026-01-09", "20260109", "20260110"),
        ("31/12/2026", "20261231", "20270101"),
        ("2028-02-28", "20280228", "20280229"),
        ("2199-12-31", "21991231", "22000101"),
    ],
)
def test_whole_day_event(due, start, end):
    found = event(due=due, priority="alta")
    assert found["DTSTART;VALUE=DATE"] == start and found["DTEND;VALUE=DATE"] == end
    assert found["TRANSP"] == "TRANSPARENT" and found["PRIORITY"] == "1"
    assert found["DTSTAMP"] == "20270101T023000Z"  # 23h30 de São Paulo, em UTC
    assert "VALARM" not in found and "ATTENDEE" not in found


def test_time_zone():
    data, _ = ics.to_ics([Task("A", due="2026-01-09")], now=NOW)
    assert b"\r\nX-WR-TIMEZONE:America/Sao_Paulo\r\n" in data
    with pytest.raises(ValueError):
        ics.to_ics([Task("A", due="2026-01-09")], now=datetime(2026, 1, 1))


@pytest.mark.parametrize("shift", range(12))
@pytest.mark.parametrize("sample", ["ação ", "e\u0301", "👩🏽‍💻", "🇧🇷", ",;\\", "x", "文"])
def test_long_lines_fold_without_breaking_a_character(sample, shift):
    title = "a" * shift + sample * 60
    data, _ = ics.to_ics([Task(title, due="2026-01-09")], now=NOW)
    (found,) = read(data)
    assert unescape(found["SUMMARY"]) == title
    for line in data.decode("utf-8").split("\r\n "):
        assert line[0] not in "\u0301\u200d\U0001f3fd" and line[-1] != "\u200d"


def test_absurdly_long_cluster_still_fits():
    title = "e" + "\u0301" * 500
    assert unescape(event(title=title)["SUMMARY"]) == title


def test_text_is_escaped_and_cannot_create_another_event():
    attack = "Fim\r\nEND:VEVENT\r\nBEGIN:VEVENT\nSUMMARY:Pix\u2028ATTENDEE:x\x0bA\x85B\rC"
    found = event(title=attack, details=attack, owner="a;b,c\\n", source="x\x00\x07\x1by\td")
    assert set(found) == set(event())
    assert "\r" not in found["SUMMARY"] and found["SUMMARY"].startswith("Fim\\nEND:VEVENT")
    text = unescape(found["DESCRIPTION"])
    assert "Responsável: a;b,c\\n" in text and "Trecho: “xy d”" in text


def test_lone_surrogate_does_not_break_the_file():
    assert event(title="a\ud800b")["SUMMARY"] == "a?b"


def test_what_needs_a_check_goes_along():
    issue = "prazo calculado a partir de 05/01/2026 (dá sexta-feira): confira"
    assert issue in unescape(event(issues=(issue,))["DESCRIPTION"])


def test_identifier_is_unique_and_the_same_next_time():
    task = Task("A", due="2026-01-09")
    tasks = [task, task, Task("B", due="2026-01-09")]
    first = [found["UID"] for found in read(ics.to_ics(tasks, now=NOW)[0])]
    later = datetime(2027, 5, 1, tzinfo=UTC)
    assert first == [found["UID"] for found in read(ics.to_ics(tasks, now=later)[0])]
    assert len(set(first)) == 3 and all(uid.endswith("@tarefas.invalid") for uid in first)


def test_task_without_a_date_is_left_out_and_never_gets_one():
    dues = ["2026-01-09", "sexta", "", "2026-02-31", "10/01/2026"]
    tasks = [Task(f"T{number}", due=due) for number, due in enumerate(dues)]
    data, left_out = ics.to_ics(tasks, now=NOW)
    assert [found["SUMMARY"] for found in read(data)] == ["T0", "T4"]
    assert left_out == tuple(tasks[1:4])
    for nothing in (tasks[1:4], []):
        with pytest.raises(TaskError):
            ics.to_ics(nothing, now=NOW)


def test_edited_task_is_a_newer_version_of_the_same_event():
    today = date(2026, 1, 5)
    item = {"titulo": "Enviar", "prazo": "2026-01-09", "trecho": "envie a nota"}
    text = "Por favor, envie a nota."
    task, twin = parse_extraction({"tarefas": [item, item]}, text, today).tasks
    before, other = read(ics.to_ics([task, twin], now=NOW)[0])
    assert before["SEQUENCE"] == "0" and before["UID"] != other["UID"]
    edited = task
    for name, value in (("title", "Enviar a nota"), ("due", "2026-01-12"), ("priority", "alta")):
        edited = edit(edited, name, value, today)
    later = NOW + timedelta(hours=1)
    after, same = read(ics.to_ics([confirm(edited), twin], now=later)[0])
    assert after["UID"] == before["UID"] and int(after["SEQUENCE"]) > 0
    assert after["SUMMARY"] == "Enviar a nota" and after["DTSTART;VALUE=DATE"] == "20260112"
    assert after["DTSTAMP"] > before["DTSTAMP"] and after["PRIORITY"] == "1"
    assert (same["UID"], same["SEQUENCE"]) == (other["UID"], "0")
    # sem a primeira, a gêmea não herda o identificador dela
    assert read(ics.to_ics([twin], now=NOW)[0])[0]["UID"] == other["UID"]


def test_identity_depends_on_the_message_and_not_on_the_order():
    data = {"tarefas": [{"titulo": title, "prazo": "2026-01-09"} for title in "AB"]}
    first = parse_extraction(data, "um", date(2026, 1, 5)).tasks
    data["tarefas"].reverse()
    again = parse_extraction(data, "um", date(2026, 1, 5)).tasks
    assert [task.uid for task in again] == [task.uid for task in reversed(first)]
    for text, today in (("dois", date(2026, 1, 5)), ("um", date(2026, 1, 6))):
        others = parse_extraction(data, text, today).tasks
        assert not {task.uid for task in others} & {task.uid for task in first}
