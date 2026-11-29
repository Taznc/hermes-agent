"""FTS orphan postings and the incident store they came from (``hermes_fork.state_fts_health``).

Incident t_c3a9fe24 (2026-10-24): a view-sourced (v3) ``messages_fts`` kept the v2 high-water
trigger bodies and the retired ``fts_tool_full_content_high_water`` marker. A deleted long tool row
at or below the marker left orphan postings (index rowids without a ``_docsize`` row), and any
``ORDER BY rank`` over them raised bare ``SQLITE_CORRUPT``; the web search read then latched the
whole store as structurally corrupt.

The fork's ``fts-orphan-postings-probe`` anchor puts orphan postings in the health check. The other
three incident fixes are upstream's now (open-time realign on the marker, index-scoped ranked reads,
read-only search fail-open); the tests below keep the incident store as a regression for them too.
Every test drives a real SQLite store through upstream's code paths. Nothing is mocked.
"""

from __future__ import annotations

import sqlite3

import pytest

from hermes_fork.state_fts_health import orphan_postings, orphan_postings_reason
from persistence.conversation.messages import NewMessage
from persistence.conversation.sessions import NewSession
from persistence.sqlite._schema_ddl import (
    _FTS_NEW_INDEXED_CONTENT_SQL,
    _FTS_OLD_INDEXED_CONTENT_SQL,
    FTS_SQL,
    FTS_TOOL_CONTENT_PREFIX_CHARS,
)
from persistence.sqlite._state.health import reset_storage_state, storage_state
from persistence_assembly import open_persistence, open_persistence_reader, profile_scope

RETIRED_TOOL_HIGH_WATER_KEY = "fts_tool_full_content_high_water"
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


def _open(path):
    return open_persistence(profile_scope(home=path.parent), eager=True)


def _append(store, session_id, role, content, **fields):
    return store.messages.append(session_id, NewMessage.from_live({"role": role, "content": content, **fields}))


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
        return {name: " ".join(sql.split()) for name, sql in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND name IN (?, ?, ?)", _BASE_TRIGGERS,
        ).fetchall()}
    finally:
        conn.close()


def _build_hybrid_store(path) -> int:
    """v3 view + v2 triggers + marker; a long tool row at/below the marker, then deleted. Returns its id."""
    store = _open(path)
    try:
        if not store.sessions._store.holder()._fts_enabled:
            pytest.skip("SQLite FTS5 unavailable")
        for sid in ("keep", "doomed"):
            store.sessions.create(NewSession(session_id=sid, source="cli"))
        _append(store, "keep", "assistant", "sentinel ghost anchor reserve tokens stay alive")
        doomed = int(_append(store, "doomed", "tool", _LONG_TOOL_ROW, tool_name="terminal"))
        _append(store, "keep", "tool", _LONG_TOOL_ROW, tool_name="terminal")
        current = _stored_triggers(path)
    finally:
        store.close()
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
    assert set(current) == set(_BASE_TRIGGERS)
    return doomed


def _build_orphan_store(path) -> int:
    """Orphan postings on an otherwise current store (current triggers, no marker), so the open-time
    realign does NOT heal it and the health check / read path is what is under test."""
    store = _open(path)
    store.close()
    expected = _stored_triggers(path)
    doomed = _build_hybrid_store(path)
    conn = sqlite3.connect(path)
    try:
        for name in _BASE_TRIGGERS:
            conn.execute(f"DROP TRIGGER {name}")
        start = FTS_SQL.index("CREATE TRIGGER IF NOT EXISTS messages_fts_insert")
        conn.executescript(FTS_SQL[start:])
        conn.execute("DELETE FROM state_meta WHERE key = ?", (RETIRED_TOOL_HIGH_WATER_KEY,))
        conn.commit()
        assert orphan_postings(conn, "messages_fts", limit=None) == [doomed]
    finally:
        conn.close()
    assert _stored_triggers(path) == expected
    return doomed


# ── The open-time realign heals the hybrid store (upstream's, kept as the incident regression) ──


def test_hybrid_store_realigns_on_first_writable_open(tmp_path):
    path = tmp_path / "state.db"
    _open(path).close()
    expected = _stored_triggers(path)
    _build_hybrid_store(path)

    # Read-only opens run no DDL: the v2 bodies survive them.
    with open_persistence_reader(tmp_path) as reader:
        reader.ready()
    assert all(RETIRED_TOOL_HIGH_WATER_KEY in sql for sql in _stored_triggers(path).values())

    _open(path).close()

    assert _stored_triggers(path) == expected
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT 1 FROM state_meta WHERE key = ?", (RETIRED_TOOL_HIGH_WATER_KEY,)).fetchone() is None
        assert orphan_postings(conn, "messages_fts", limit=None) == []
        for query in ("s*", "ghost*", "g*"):
            assert conn.execute(_RANKED, (query,)).fetchall()
        conn.execute("INSERT INTO messages_fts(messages_fts, rank) VALUES('integrity-check', 1)")
    finally:
        conn.close()


# ── Orphan postings are part of the FTS health check (anchor fts-orphan-postings-probe) ──


def test_health_check_reports_orphan_postings_and_rebuild_clears_them(tmp_path):
    from persistence.sqlite._state.repair import _db_opens_cleanly, _repair_conn, _strategy_rebuild_fts

    path = tmp_path / "state.db"
    doomed = _build_orphan_store(path)
    reason = _db_opens_cleanly(path)
    assert reason is not None and "orphan postings in messages_fts" in reason and str(doomed) in reason

    with _repair_conn(path) as conn:  # the repair ladder's first (least destructive) strategy
        _strategy_rebuild_fts(conn, tmp_path)
        conn.commit()
    assert _db_opens_cleanly(path) is None


def test_orphan_probe_is_clean_on_a_healthy_store_and_works_read_only(tmp_path):
    path = tmp_path / "state.db"
    store = _open(path)
    store.sessions.create(NewSession(session_id="s", source="cli"))
    _append(store, "s", "user", "hello world")
    store.close()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        assert orphan_postings_reason(conn) is None
        assert orphan_postings(conn, "messages_fts", limit=None) == []
    finally:
        conn.close()


# ── An FTS-only read failure is FTS-scoped, never a store-wide latch (upstream's) ──


def test_read_only_search_falls_back_and_does_not_latch(tmp_path):
    path = tmp_path / "state.db"
    _build_orphan_store(path)
    with open_persistence_reader(tmp_path) as reader:
        hits = reader.search.search_messages("ghost*")
        assert hits and all(h.session_id == "keep" for h in hits)
    assert storage_state(path) == "ok"


def test_writable_search_detaches_fts_and_next_open_rebuilds(tmp_path):
    path = tmp_path / "state.db"
    _build_orphan_store(path)
    store = _open(path)
    try:
        holder = store.sessions._store.holder()
        assert holder._fts_enabled and not holder._fts_stale  # not hybrid: the open did not rebuild
        assert store.search.search_messages("ghost*")
        assert storage_state(path) == "ok"
        # The breadcrumb the existing stale-recovery path rebuilds from; writes keep working.
        assert store.state_meta.get("fts_stale") == "1"
        _append(store, "keep", "user", "still writable")
    finally:
        store.close()

    _open(path).close()  # stale recovery: one admitted rebuild
    conn = sqlite3.connect(path)
    try:
        assert orphan_postings(conn, "messages_fts", limit=None) == []
        assert conn.execute(_RANKED, ("ghost*",)).fetchall()
    finally:
        conn.close()


# ── The Desktop search route on an orphan-posting store ──


@pytest.fixture
def client(_isolate_hermes_home):
    try:
        from starlette.testclient import TestClient
    except ImportError:
        pytest.skip("fastapi/starlette not installed")

    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app
    from hermes_constants import get_hermes_home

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
