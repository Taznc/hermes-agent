"""Concurrent admission, retention and success-path coverage."""

import os
import sqlite3
import threading

import pytest

from persistence.core.errors import AuthorityRefusal
from tests.hermes_fork.archive_store import ArchiveStore


@pytest.fixture
def db(tmp_path):
    database = ArchiveStore(tmp_path)
    database.create_session("parent", source="desktop")
    database.set_session_title("parent", "original")
    yield database
    database.close()


_COMPOUND = {"title": "changed", "archived": True, "hidden": True, "pinned": True, "unread": True}


def _authority_patch(db, payload, request_id):
    """Upstream's one metadata seam: REST, the gateway owner and the offline store all land here."""
    return db.sidebar_patch(db.begin_epoch(), "parent", payload, request_id)


def test_compound_patch_rechecks_after_work_starts_on_other_connection(db, monkeypatch):
    from hermes_fork.session_archive import archive_blockers

    assert archive_blockers(db.handle, "parent") == []
    reached_write, admitted = threading.Event(), threading.Event()
    holder = db.holder
    execute = type(holder)._execute_write
    errors = []

    def producer():
        # Another connection (another process's, in production) starts a turn while the archive waits.
        try:
            assert reached_write.wait(5)
            conn = sqlite3.connect(db.db_path, timeout=5)
            with conn:
                conn.execute(
                    "INSERT INTO session_turn_leases(conversation_id, holder, acquired_at, expires_at) VALUES (?,?,0,?)",
                    ("parent", f"pid={os.getpid()}:turn=race", 9e12))
            conn.close()
        except BaseException as exc:
            errors.append(exc)
        finally:
            admitted.set()

    def delayed_execute(self, fn, **kwargs):
        if self is holder and not reached_write.is_set():
            reached_write.set()
            assert admitted.wait(5)
        return execute(self, fn, **kwargs)

    _authority_patch(db, {"title": "original"}, "warm")  # epoch + receipt tables exist
    monkeypatch.setattr(type(holder), "_execute_write", delayed_execute)
    worker = threading.Thread(target=producer)
    worker.start()
    try:
        with pytest.raises(AuthorityRefusal) as refused:
            _authority_patch(db, _COMPOUND, "race")
        worker.join(5)
        assert not worker.is_alive() and not errors
        assert refused.value.reason == "session_archive_blocked"
        row = db.get_session("parent")
        assert row["title"] == "original"
        assert not row["archived"] and not row["hidden"] and not row["pinned"]
        assert row["last_read_at"] is None
    finally:
        admitted.set()
        worker.join(5)


def test_rest_idle_compound_patch_success_and_busy_unarchive(db):
    result = _authority_patch(db, _COMPOUND, "compound")
    assert result["archived"] is True
    row = db.get_session("parent")
    assert row["title"] == "changed" and row["archived"] and row["pinned"]
    assert row["last_read_at"] == 0
    assert db.try_acquire_turn_lease("parent", f"pid={os.getpid()}:turn=unarchive")
    # Unarchiving a busy session is never refused.
    assert _authority_patch(db, {"archived": False}, "unarchive")["archived"] is False
    assert not db.get_session("parent")["archived"]


def test_exact_retry_of_a_committed_archive_replays_while_busy(db):
    from persistence.authority.runtime import parse_mutation

    epoch = db.begin_epoch()
    revision = db.sessions.get("parent").runtime_revision

    def archive():
        return db.handle.runtime.mutate(
            epoch, principal_id="human", session_id="parent", request_id="arch", expected_revision=revision,
            command=parse_mutation("sidebar", {"archived": True}), owner=None)

    assert archive().result["archived"] is True
    assert db.try_acquire_turn_lease("parent", f"pid={os.getpid()}:turn=retry")
    # The same request again is its receipt's replay, not a new archive: it is not re-admitted.
    assert archive().replayed is True


def test_retention_skips_busy_and_continues(db):
    db.create_session("idle", source="desktop")
    db.write_sql("UPDATE sessions SET started_at=1")
    assert db.try_acquire_turn_lease("parent", f"pid={os.getpid()}:turn=retention")
    db.run_auto_archive(1)
    assert not db.get_session("parent")["archived"]
    assert db.get_session("idle")["archived"]


def test_read_only_discovery_does_not_reclaim_stale_lease(db):
    from hermes_fork.session_archive import archive_blockers
    from persistence_assembly import open_persistence_reader

    assert db.try_acquire_turn_lease("parent", "test-expired")
    db.write_sql("UPDATE session_turn_leases SET expires_at=1 WHERE conversation_id='parent'")
    with open_persistence_reader(db.home) as readonly:
        assert archive_blockers(readonly, "parent") == []
    assert db.read_one("SELECT holder FROM session_turn_leases WHERE conversation_id='parent'")[0] == "test-expired"


def test_status_rpc_uses_same_authority(db, monkeypatch):
    import tui_gateway.server as srv

    monkeypatch.setattr(srv, "_get_db", lambda: db.handle)
    monkeypatch.setattr(srv, "_sessions", {})
    method = srv._methods["fork.session.archive_status"]
    result = method(1, {"session_id": "parent"})["result"]
    assert result == {"session_key": "parent", "archivable": True, "blockers": []}
    assert db.try_acquire_turn_lease("parent", f"pid={os.getpid()}:turn=status")
    result = method(2, {"session_id": "parent"})["result"]
    assert not result["archivable"] and result["blockers"] == ["turn_or_compression"]
