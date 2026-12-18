"""`skyfall doctor` reports the data folder instead of leaving users to guess.

Each test builds a real folder with a real store in it and reads the lines a
user would see: the folder's privacy and writability, one line per store, and a
store that cannot be read named as such rather than silently skipped.
"""

from __future__ import annotations

import json
import os
import stat

import pytest

from skyfall import datadir
from skyfall.app_notes import AppNotes
from skyfall.clock import SessionClock
from skyfall.telemetry import Telemetry


def joined(lines: list[str]) -> str:
    return "\n".join(lines)


def test_an_empty_folder_says_so(tmp_path):
    text = joined(datadir.report(tmp_path))
    assert str(tmp_path) in text
    assert "nothing stored yet" in text
    assert "private" in text and "writable" in text


def test_every_store_is_listed_with_its_size(tmp_path):
    AppNotes.in_data_dir(tmp_path).add("Mail", "sign with Best, Sam")
    Telemetry(str(tmp_path / "runs"), SessionClock())
    (tmp_path / "catalog").mkdir()
    (tmp_path / "catalog" / "openrouter.json").write_text(json.dumps({"fetched_at": 1, "models": []}))

    text = joined(datadir.report(tmp_path))

    assert "app-notes.json" in text and "per-app notes" in text
    assert "catalog/" in text and "1 saved model list" in text
    assert "runs/" in text and "1 timing log" in text
    assert "B" in text  # a size, not just a name


def test_a_notes_file_that_cannot_be_read_is_named(tmp_path):
    (tmp_path / "app-notes.json").write_text('{"version": 1, "apps": {"Mail": [')
    text = joined(datadir.report(tmp_path))
    assert "app-notes.json" in text
    assert "skyfall notes clear" in text


def test_a_task_store_that_is_not_a_database_is_named(tmp_path):
    (tmp_path / "tasks.sqlite").write_bytes(b"not a database at all\n" * 40)
    text = joined(datadir.report(tmp_path))
    assert "tasks.sqlite" in text
    assert "cannot be" in text


def test_a_catalog_file_that_is_not_json_is_named(tmp_path):
    (tmp_path / "catalog").mkdir()
    (tmp_path / "catalog" / "vercel.json").write_text("<html>proxy</html>")
    text = joined(datadir.report(tmp_path))
    assert "vercel.json" in text and "fetched again" in text


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
def test_a_folder_other_users_can_read_is_reported_as_shared(tmp_path):
    shared = tmp_path / "data"
    shared.mkdir(mode=0o740)
    os.chmod(shared, 0o740)
    text = joined(datadir.report(shared))
    assert "shared" in text and "other users can read it" in text


def test_a_folder_that_cannot_be_written_is_reported(tmp_path, monkeypatch):
    locked = tmp_path / "data"
    locked.mkdir()

    def denied(**kwargs):
        raise PermissionError("folder locked")

    monkeypatch.setattr(datadir.tempfile, "mkstemp", denied)
    text = joined(datadir.report(locked))
    assert "not writable" in text


def test_reporting_writes_nothing(tmp_path):
    AppNotes.in_data_dir(tmp_path).add("Mail", "sign with Best, Sam")
    mode = stat.S_IMODE(tmp_path.stat().st_mode)
    before = {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()}
    datadir.report(tmp_path)
    after = {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()}
    assert before == after
    assert stat.S_IMODE(tmp_path.stat().st_mode) == mode


@pytest.mark.parametrize("content", [b"\xff", b"", b"[" * 2000, b'{"version":2,"apps":{}}'])
def test_bad_notes_are_actionable_and_never_overwritten(tmp_path, content):
    notes = tmp_path / "app-notes.json"
    notes.write_bytes(content)
    lines, fixes = datadir.check(tmp_path)
    assert "cannot be read" in joined(lines)
    assert "app-notes.json" in joined(fixes)
    assert notes.read_bytes() == content


def test_sqlite_diagnostic_escapes_special_path_characters(tmp_path):
    from skyfall.tasks import TaskStore

    folder = tmp_path / "user #1 %20"
    TaskStore(folder / "tasks.sqlite").close()
    lines, fixes = datadir.check(folder)
    assert "tasks, notes and history" in joined(lines)
    assert not fixes


def test_data_folder_is_a_file(tmp_path):
    path = tmp_path / "file"
    path.touch()
    lines, fixes = datadir.check(path)
    assert "expected a directory" in joined(lines)
    assert "SKYFALL_DATA_DIR" in joined(fixes)


def test_invalid_schema_is_reported_without_creating_tables(tmp_path):
    import sqlite3
    from contextlib import closing

    db = tmp_path / "tasks.sqlite"
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("CREATE TABLE tasks (id INTEGER)")
    before = db.read_bytes()
    _, fixes = datadir.check(tmp_path)
    assert "tasks.sqlite" in joined(fixes)
    assert db.read_bytes() == before


def test_incompatible_history_does_not_leave_partly_created_tables(tmp_path):
    import sqlite3
    from contextlib import closing

    from skyfall.tasks import TaskStore

    db = tmp_path / "tasks.sqlite"
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("CREATE TABLE tasks (id INTEGER)")
    with pytest.raises(sqlite3.Error):
        TaskStore(db)
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("tasks",)]
