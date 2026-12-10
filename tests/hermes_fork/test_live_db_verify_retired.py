"""F36 ``live-db-header-check`` is retired: upstream's verifier covers the false alarm.

The fork shim (``hermes_fork/live_db_verify.py``) made a live connection skip the raw header read
and forced ``PRAGMA integrity_check``, so ``hermes update`` stopped calling a healthy, in-use
state.db "corrupted" and restoring a stale snapshot over it. Upstream ``b32b91631ef`` (on ``dev``
since the 2026-11-28 sync) made ``verify_sqlite_integrity`` tri-state: a refused header read is
``cannot read header``, SQLite's own probe decides, and with no probe the verdict is ``None``
(callers must not restore over it, #147938).

These tests pin that contract on the UNMODIFIED upstream verifier, with real SQLite files and real
tracked connections. If a future sync regresses it, they fail and F36 must come back.
"""

from __future__ import annotations

import sqlite3

import pytest

from hermes_cli.backup import verify_sqlite_integrity
from hermes_cli.sqlite_safe_read import connect_tracked, track_connection, untrack_connection
from hermes_cli.update_cmd_maint import _verify_and_restore_one_state_db


def _make_db(path, rows=50):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, name TEXT)")
    conn.executemany("INSERT INTO sessions (name) VALUES (?)", [(f"s{i}",) for i in range(rows)])
    conn.commit()
    conn.close()
    return path


@pytest.fixture()
def state_db(tmp_path):
    return _make_db(tmp_path / "state.db")


@pytest.fixture()
def marked_live():
    """Register *path* as live without opening it, for files SQLite could not open anyway."""
    tracked = []

    def _mark(path):
        track_connection(path)
        tracked.append(path)
        return path

    yield _mark
    for path in tracked:
        untrack_connection(path)


def test_the_fork_shim_and_its_anchor_are_gone():
    import importlib.util
    import inspect

    from persistence.sqlite.admin import _backup

    assert importlib.util.find_spec("hermes_fork.live_db_verify") is None
    assert "live-db-header-check" not in inspect.getsource(_backup.verify_sqlite_integrity)


def test_healthy_db_with_live_connection_is_valid(state_db):
    """The false-alarm case itself: header read refused, SQLite's integrity check says ok."""
    conn = connect_tracked(state_db)
    try:
        result = verify_sqlite_integrity(state_db)
    finally:
        conn.close()
    assert result["valid"] is True
    assert result["message"] == "cannot read header; integrity check passed"  # not "corrupted"


def test_store_file_without_pragma_flag_still_gets_the_integrity_check(state_db):
    """``hermes_cli.backup`` hands state.db to its store admin, which always runs the probe."""
    conn = connect_tracked(state_db)
    try:
        result = verify_sqlite_integrity(state_db, run_pragma=False)
    finally:
        conn.close()
    assert result["valid"] is True
    assert result["message"] == "cannot read header; integrity check passed"


def test_admin_verifier_without_pragma_defers_instead_of_accusing(state_db):
    """The one residual difference from F36 (which forced the pragma here): upstream returns
    ``None`` (deferred), never ``False`` (corrupted), so no caller restores over it."""
    from persistence.sqlite.admin._backup import verify_sqlite_integrity as admin_verify

    conn = connect_tracked(state_db)
    try:
        result = admin_verify(state_db, run_pragma=False)
    finally:
        conn.close()
    assert result["valid"] is None
    assert result["message"] == "cannot read header"


def test_zeroed_db_with_live_connection_is_still_invalid(tmp_path, marked_live):
    path = tmp_path / "state.db"
    path.write_bytes(b"\0" * 8192)
    result = verify_sqlite_integrity(marked_live(path))
    assert result["valid"] is False


def test_overwritten_magic_with_live_connection_is_still_invalid(state_db, marked_live):
    raw = bytearray(state_db.read_bytes())
    raw[:16] = b"NOT A SQLITE DB\0"
    state_db.write_bytes(bytes(raw))
    result = verify_sqlite_integrity(marked_live(state_db))
    assert result["valid"] is False


def test_oversized_zeroed_db_with_live_connection_fails_schema_probe(tmp_path, marked_live):
    """Above ``max_bytes`` the schema probe has to catch what the refused header read could not."""
    path = tmp_path / "state.db"
    path.write_bytes(b"\0" * 8192)
    result = verify_sqlite_integrity(marked_live(path), max_bytes=1)
    assert result["valid"] is False


def test_no_live_connection_keeps_the_header_check(tmp_path):
    path = tmp_path / "state.db"
    path.write_bytes(b"NOT A SQLITE DB\0" + b"\0" * 8192)
    result = verify_sqlite_integrity(path)
    assert result["valid"] is False
    assert result["message"].startswith("missing SQLite header magic")


def test_verifying_with_live_connection_does_not_open_the_file_raw(state_db, monkeypatch):
    """The refusal protects POSIX locks; upstream must not bypass it with ``force``."""
    from hermes_cli import sqlite_safe_read

    forced = []
    real = sqlite_safe_read.read_header_bytes_preopen

    def _spy(path, *, length=100, force=False):
        forced.append(force)
        return real(path, length=length, force=force)

    monkeypatch.setattr(sqlite_safe_read, "read_header_bytes_preopen", _spy)
    conn = connect_tracked(state_db)
    try:
        verify_sqlite_integrity(state_db)
    finally:
        conn.close()
    assert True not in forced


@pytest.mark.parametrize("snapshot_id", [None, "20260701-000000"])
def test_update_guard_does_not_roll_back_healthy_db_with_live_connection(tmp_path, capsys, snapshot_id):
    """The outcome that matters: no "corrupted" alarm and no stale snapshot over a live, healthy DB."""
    home = tmp_path / "home"
    home.mkdir()
    state_db = _make_db(home / "state.db", rows=50)
    snapshot_dir = home / "state-snapshots" / "20260701-000000"
    snapshot_dir.mkdir(parents=True)
    _make_db(snapshot_dir / "state.db", rows=1)

    conn = connect_tracked(state_db)
    try:
        _verify_and_restore_one_state_db(home, label="test home", snapshot_id=snapshot_id)
        rows = conn.execute("SELECT count(*) FROM sessions").fetchone()[0]
    finally:
        conn.close()

    output = capsys.readouterr().out
    assert "corrupted" not in output
    assert "Auto-restored" not in output
    assert rows == 50
