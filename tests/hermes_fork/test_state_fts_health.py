"""``hermes_fork.state_fts_health``: hybrid v2/v3 FTS realign, orphan postings, FTS-scoped read errors.

Incident t_c3a9fe24 (2026-10-24): a view-sourced (v3) ``messages_fts`` kept the v2
high-water trigger bodies and the retired ``fts_tool_full_content_high_water`` marker. A
deleted long tool row at or below the marker left orphan postings (index rowids without a
``_docsize`` row), and any ``ORDER BY rank`` over them raised bare ``SQLITE_CORRUPT``. The
web search read then latched the whole store as structurally corrupt.

Every test drives a real SQLite store through the upstream code paths that carry the
anchors (``SessionDB`` open, ``_read_all``, ``_enter_fts_fail_open``, ``_db_opens_cleanly``,
``GET /api/sessions/search``). Nothing is mocked except where noted.
"""

from __future__ import annotations

import sqlite3

import pytest

from hermes_fork.state_fts_health import (
    RETIRED_TOOL_HIGH_WATER_KEY,
    FtsScopedReadCorruptionError,
    _expected_base_triggers,
    base_triggers_drifted,
    orphan_postings,
    orphan_postings_reason,
)
from hermes_state import SessionDB
from hermes_state_common import (
    _FTS_NEW_INDEXED_CONTENT_SQL,
    _FTS_OLD_INDEXED_CONTENT_SQL,
    FTS_TOOL_CONTENT_PREFIX_CHARS,
)
from hermes_state_errors import is_fts_scoped_corruption_error
from hermes_state_health import reset_storage_state, storage_state

_N = FTS_TOOL_CONTENT_PREFIX_CHARS
# The 8192-char view prefix ends inside "ghostboundary": the index holds "ghost", the v2
# delete sends the full word. "sentinel" keeps an ``s*`` match set non-empty.
_LONG_TOOL_ROW = "sentinel " + " " * (_N - len("sentinel ") - 5) + "ghostboundary tailtoken"
_BASE_TRIGGERS = ("messages_fts_insert", "messages_fts_delete", "messages_fts_update")
_RANKED = "SELECT rowid FROM messages_fts WHERE messages_fts MATCH ? ORDER BY rank LIMIT 5"


@pytest.fixture(autouse=True)
def _fresh_latch():
    reset_storage_state()
    yield
    reset_storage_state()


def _v2_trigger_sql(sql: str) -> str:
    """Rewrite a current base trigger into the retired v2 body: tool rows are truncated only
    above ``state_meta.fts_tool_full_content_high_water``."""
    for alias, projection in (("new", _FTS_NEW_INDEXED_CONTENT_SQL), ("old", _FTS_OLD_INDEXED_CONTENT_SQL)):
        v2 = (f"CASE WHEN {alias}.role = 'tool' AND {alias}.id > COALESCE((SELECT CAST(value AS INTEGER) "
              f"FROM state_meta WHERE key = '{RETIRED_TOOL_HIGH_WATER_KEY}'), -1) "
              f"THEN substr(COALESCE({alias}.content, ''), 1, {_N}) ELSE {alias}.content END")
        sql = sql.replace(projection, v2)
    return sql


def _install_v2_triggers(conn: sqlite3.Connection, marker: int) -> None:
    rows = conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND name IN (?, ?, ?)", _BASE_TRIGGERS,
    ).fetchall()
    assert len(rows) == 3
    for name, sql in rows:
        v2 = _v2_trigger_sql(sql)
        assert v2 != sql
        conn.execute(f"DROP TRIGGER {name}")
        conn.execute(v2)
    conn.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES (?, ?)",
                 (RETIRED_TOOL_HIGH_WATER_KEY, str(marker)))
    conn.commit()


def _stored_triggers(path) -> dict[str, str]:
    conn = sqlite3.connect(path)
    try:
        return dict(conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND name IN (?, ?, ?)", _BASE_TRIGGERS,
        ).fetchall())
    finally:
        conn.close()


def _build_hybrid_store(path) -> int:
    """v3 view + v2 triggers + marker; a long tool row at/below the marker, then deleted. Returns its id."""
    db = SessionDB(db_path=path)
    try:
        if not db._fts_enabled:
            pytest.skip("SQLite FTS5 unavailable")
        for sid in ("keep", "doomed"):
            db.create_session(sid, source="cli")
        db.append_message("keep", role="assistant", content="sentinel ghost anchor reserve tokens stay alive")
        doomed = db.append_message("doomed", role="tool", content=_LONG_TOOL_ROW, tool_name="terminal")
        db.append_message("keep", role="tool", content=_LONG_TOOL_ROW, tool_name="terminal")
    finally:
        db.close()
    conn = sqlite3.connect(path)
    try:
        _install_v2_triggers(conn, marker=doomed + 100)
        conn.execute("DELETE FROM messages WHERE session_id = 'doomed'")
        conn.execute("DELETE FROM sessions WHERE id = 'doomed'")
        conn.commit()
        assert "messages_fts_src" in conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'messages_fts'").fetchone()[0]
        assert orphan_postings(conn, "messages_fts", limit=None) == [doomed]
        # The incident's shape: FTS5's own (rank 0) check passes, a ranked MATCH raises bare CORRUPT.
        conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('integrity-check')")
        with pytest.raises(sqlite3.DatabaseError) as caught:
            conn.execute(_RANKED, ("ghost*",)).fetchall()
        assert caught.value.sqlite_errorcode == sqlite3.SQLITE_CORRUPT
    finally:
        conn.close()
    return doomed


def _build_orphan_store(path) -> int:
    """Orphan postings on an otherwise current store (triggers match FTS_SQL, no marker), so the
    open-time realign does NOT heal it and the read path is what is under test."""
    doomed = _build_hybrid_store(path)
    conn = sqlite3.connect(path)
    try:
        expected = _expected_base_triggers()
        for name in _BASE_TRIGGERS:
            conn.execute(f"DROP TRIGGER {name}")
        from hermes_state_common import FTS_SQL
        start = FTS_SQL.index("CREATE TRIGGER IF NOT EXISTS messages_fts_insert")
        conn.executescript(FTS_SQL[start:])
        conn.execute("DELETE FROM state_meta WHERE key = ?", (RETIRED_TOOL_HIGH_WATER_KEY,))
        conn.commit()
        assert base_triggers_drifted(conn.cursor()) is False
        assert {n: " ".join(s.split()) for n, s in _stored_triggers(path).items()} == expected
        assert orphan_postings(conn, "messages_fts", limit=None) == [doomed]
    finally:
        conn.close()
    return doomed


# ── AC1: the open-time realign heals the hybrid store ───────────────────────


def test_hybrid_store_realigns_on_first_writable_open(tmp_path):
    path = tmp_path / "state.db"
    _build_hybrid_store(path)

    # Read-only opens run no DDL: the v2 bodies survive them.
    SessionDB(db_path=path, read_only=True).close()
    assert all(RETIRED_TOOL_HIGH_WATER_KEY in sql for sql in _stored_triggers(path).values())

    SessionDB(db_path=path).close()

    stored = {n: " ".join(s.split()) for n, s in _stored_triggers(path).items()}
    assert stored == _expected_base_triggers()
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT 1 FROM state_meta WHERE key = ?", (RETIRED_TOOL_HIGH_WATER_KEY,)).fetchone() is None
        assert orphan_postings(conn, "messages_fts", limit=None) == []
        for query in ("s*", "ghost*", "g*"):
            assert conn.execute(_RANKED, (query,)).fetchall()
        conn.execute("INSERT INTO messages_fts(messages_fts, rank) VALUES('integrity-check', 1)")
        assert base_triggers_drifted(conn.cursor()) is False
    finally:
        conn.close()


def test_realign_runs_once_and_a_settled_store_takes_no_rebuild(tmp_path, monkeypatch):
    path = tmp_path / "state.db"
    _build_hybrid_store(path)
    from hermes_state_schema import SessionSchemaMixin

    calls = []
    real = SessionSchemaMixin._run_admitted_startup_rebuild

    def counting(self, cursor, fn):
        calls.append(1)
        return real(self, cursor, fn)

    monkeypatch.setattr(SessionSchemaMixin, "_run_admitted_startup_rebuild", counting)
    SessionDB(db_path=path).close()
    assert calls == [1]
    SessionDB(db_path=path).close()
    SessionDB(db_path=path).close()
    assert calls == [1]


def test_marker_alone_on_current_triggers_still_realigns(tmp_path):
    path = tmp_path / "state.db"
    db = SessionDB(db_path=path)
    db.create_session("s", source="cli")
    db.append_message("s", role="user", content="hello world")
    db.close()
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO state_meta (key, value) VALUES (?, '5')", (RETIRED_TOOL_HIGH_WATER_KEY,))
    conn.commit()
    assert base_triggers_drifted(conn.cursor()) is True
    conn.close()
    SessionDB(db_path=path).close()
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT 1 FROM state_meta WHERE key = ?", (RETIRED_TOOL_HIGH_WATER_KEY,)).fetchone() is None
    finally:
        conn.close()


def test_empty_hybrid_store_opens_and_is_left_for_the_first_open_with_messages(tmp_path):
    """No messages: nothing to orphan, and the upstream empty-store realign branch cannot run
    executescript inside its savepoint, so drift is not reported until a message exists."""
    path = tmp_path / "state.db"
    SessionDB(db_path=path).close()
    conn = sqlite3.connect(path)
    _install_v2_triggers(conn, marker=5)
    assert base_triggers_drifted(conn.cursor()) is False
    conn.close()
    db = SessionDB(db_path=path)  # must open
    db.create_session("s", source="cli")
    db.append_message("s", role="user", content="hello world")
    db.close()
    SessionDB(db_path=path).close()
    stored = {n: " ".join(s.split()) for n, s in _stored_triggers(path).items()}
    assert stored == _expected_base_triggers()


def test_whitespace_only_trigger_difference_is_not_drift(tmp_path):
    path = tmp_path / "state.db"
    SessionDB(db_path=path).close()
    conn = sqlite3.connect(path)
    try:
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'messages_fts_delete'").fetchone()[0]
        conn.execute("DROP TRIGGER messages_fts_delete")
        conn.execute(sql.replace("\n", "\n    "))
        conn.commit()
        assert base_triggers_drifted(conn.cursor()) is False
    finally:
        conn.close()


# ── AC2: orphan postings are part of the FTS health check ───────────────────


def test_health_check_reports_orphan_postings_and_rebuild_clears_them(tmp_path):
    from hermes_state_repair import _db_opens_cleanly, _repair_conn, _strategy_rebuild_fts

    path = tmp_path / "state.db"
    doomed = _build_orphan_store(path)
    reason = _db_opens_cleanly(path)
    assert reason is not None and "orphan postings in messages_fts" in reason and str(doomed) in reason

    with _repair_conn(path) as conn:  # the repair ladder's first (least destructive) strategy
        _strategy_rebuild_fts(conn)
    assert _db_opens_cleanly(path) is None


def test_orphan_probe_is_clean_on_a_healthy_store_and_works_read_only(tmp_path):
    path = tmp_path / "state.db"
    db = SessionDB(db_path=path)
    db.create_session("s", source="cli")
    db.append_message("s", role="user", content="hello world")
    db.close()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        assert orphan_postings_reason(conn) is None
        assert orphan_postings(conn, "messages_fts", limit=None) == []
    finally:
        conn.close()


# ── AC3: an FTS-only read failure is FTS-scoped, never a store-wide latch ───


def test_read_only_search_falls_back_and_does_not_latch(tmp_path):
    path = tmp_path / "state.db"
    _build_orphan_store(path)
    db = SessionDB(db_path=path, read_only=True)
    try:
        hits = db.search_messages("ghost*")
        assert hits and all(h["session_id"] == "keep" for h in hits)
        assert db._fts_stale is True  # this handle answers from canonical rows now
    finally:
        db.close()
    assert storage_state(path) == "ok"


def test_writable_search_detaches_fts_and_next_open_rebuilds(tmp_path):
    path = tmp_path / "state.db"
    _build_orphan_store(path)
    db = SessionDB(db_path=path)
    try:
        assert db._fts_enabled and not db._fts_stale  # not hybrid: the open did not rebuild
        assert db.search_messages("ghost*")
        assert storage_state(path) == "ok"
        # The breadcrumb the existing stale-recovery path rebuilds from; writes keep working.
        assert db.get_meta("fts_stale") == "1"
        db.append_message("keep", role="user", content="still writable")
    finally:
        db.close()

    SessionDB(db_path=path).close()  # stale recovery: one admitted rebuild
    conn = sqlite3.connect(path)
    try:
        assert orphan_postings(conn, "messages_fts", limit=None) == []
        assert conn.execute(_RANKED, ("ghost*",)).fetchall()
    finally:
        conn.close()


def test_read_all_rescopes_only_errors_the_fts_index_reproduces(tmp_path):
    path = tmp_path / "state.db"
    _build_orphan_store(path)
    db = SessionDB(db_path=path, read_only=True)
    try:
        sql, params = db._fts_match_sql("messages_fts", "ghost*", "ORDER BY rank", limit=5, offset=0,
                                        include_inactive=False, source_filter=None, exclude_sources=None,
                                        role_filter=None)
        with pytest.raises(FtsScopedReadCorruptionError) as caught:
            db._read_all(sql, params)
        assert is_fts_scoped_corruption_error(caught.value)
        assert isinstance(caught.value.__cause__, sqlite3.DatabaseError)
        assert caught.value.__cause__.sqlite_errorcode == sqlite3.SQLITE_CORRUPT
    finally:
        db.close()
    assert storage_state(path) == "ok"


def _corrupt_messages_leaves(path) -> None:
    raw = sqlite3.connect(path)
    try:
        raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        page_size = raw.execute("PRAGMA page_size").fetchone()[0]
        try:
            leaves = [r[0] for r in raw.execute(
                "SELECT pageno FROM dbstat WHERE name = 'messages' AND pagetype = 'leaf'").fetchall()]
        except sqlite3.Error:
            pytest.skip("dbstat virtual table unavailable in this build")
    finally:
        raw.close()
    assert leaves
    with open(path, "r+b") as fh:
        for leaf in leaves:
            fh.seek((leaf - 1) * page_size + 3)
            fh.write(b"\xff\xff\xff\xff")


def test_canonical_corruption_under_a_match_read_still_latches(tmp_path):
    path = tmp_path / "state.db"
    db = SessionDB(db_path=path)
    try:
        if not db._fts_enabled:
            pytest.skip("SQLite FTS5 unavailable")
        db.create_session("s", source="cli")
        for i in range(300):
            db.append_message("s", role="user", content=f"canon row {i} " + "y" * 300)
    finally:
        db.close()
    _corrupt_messages_leaves(path)

    db = SessionDB(db_path=path, read_only=True)
    try:
        with pytest.raises(sqlite3.DatabaseError) as caught:
            db.search_messages("canon*")
        assert not isinstance(caught.value, FtsScopedReadCorruptionError)
        assert not is_fts_scoped_corruption_error(caught.value)
    finally:
        db.close()
    assert storage_state(path) == "corrupt"


# ── AC4(b): the Desktop search route on an orphan-posting store ─────────────


@pytest.fixture
def client(monkeypatch, _isolate_hermes_home):
    try:
        from starlette.testclient import TestClient
    except ImportError:
        pytest.skip("fastapi/starlette not installed")

    import hermes_state
    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app
    from hermes_constants import get_hermes_home

    monkeypatch.setattr(hermes_state, "DEFAULT_DB_PATH", get_hermes_home() / "state.db")
    (get_hermes_home() / "config.yaml").write_text("{}\n", encoding="utf-8")
    c = TestClient(app)
    c.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
    return c


def test_search_route_on_orphan_store_returns_results_and_store_stays_ok(client):
    from hermes_constants import get_hermes_home

    path = get_hermes_home() / "state.db"
    _build_orphan_store(path)
    for q in ("g", "ghost", "s"):
        resp = client.get("/api/sessions/search", params={"q": q})
        assert resp.status_code == 200, resp.text
        assert [r["session_id"] for r in resp.json()["results"]] == ["keep"]
    assert storage_state(path) == "ok"
    assert client.get("/api/sessions").json()["storage"] == {}
