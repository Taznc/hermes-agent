"""The fork's guarded archive paths keep upstream's ``on_session_delete`` (#124511) contract.

Upstream fires the hook once, after commit, for every deliberate unarchived -> archived flip: the
``sessions.set_archived`` verb reports the ids it newly hid and its caller emits for them. The fork
admits that verb at ``session-archive-storage-guard``; the TUI ``session.archive`` transport
(``transports.archive_rpc``) commits through it and emits like upstream's handler. Both must still
notify exactly once, and a refused archive must stay silent.
"""

import pytest

from hermes_cli.plugins import get_plugin_manager
from hermes_fork.session_archive.transports import archive_rpc
from tests.hermes_fork.archive_store import ArchiveStore


@pytest.fixture()
def db(tmp_path):
    store = ArchiveStore(tmp_path)
    yield store
    store.close()


@pytest.fixture()
def events(db):
    manager = get_plugin_manager()
    saved = {name: list(cbs) for name, cbs in manager._hooks.items()}
    seen: list[dict] = []

    def _record(**kw):
        row = db.get_session(kw["session_id"])
        seen.append({**kw, "row_after": None if row is None else bool(row["archived"])})

    manager._hooks.setdefault("on_session_delete", []).append(_record)
    try:
        yield seen
    finally:
        manager._hooks = saved


@pytest.fixture()
def rpc(db, monkeypatch):
    import tui_gateway.server as srv

    monkeypatch.setattr(srv, "_get_db", lambda: db.handle)
    monkeypatch.setattr(srv, "_sessions", {})
    return lambda sid: archive_rpc(1, {"session_id": sid, "archived": True}, vars(srv))


def _chain(db, tip):
    db.create_session(f"{tip}-root", source="cli")
    db.end_session(f"{tip}-root", "compression")
    db.create_session(tip, source="cli", parent_session_id=f"{tip}-root")


def test_transport_archive_fires_once_after_commit(db, events, rpc):
    _chain(db, "t")
    assert rpc("t")["result"]["archived"] is True
    assert rpc("t")["result"]["archived"] is True          # repeat archive: silent
    assert db.set_session_archived("t", False)             # unarchive: no event
    assert [(e["session_id"], e["reason"], e.get("deleted_ids"), e["row_after"]) for e in events] == [
        ("t", "archive", ["t", "t-root"], True)]


def test_storage_guarded_archive_reports_only_the_first_flip(db):
    db.create_session("s", source="cli")
    first = db.sessions.set_archived("s", True)
    again = db.sessions.set_archived("s", True)
    quiet = db.sessions.set_archived("s", True, notify=False)
    assert (first.changed, again.changed, quiet.changed) == (True, True, True)
    assert (tuple(first.archived_ids), tuple(again.archived_ids), tuple(quiet.archived_ids)) == (("s",), (), ())


def test_refused_transport_archive_is_silent(db, events, rpc, monkeypatch):
    from hermes_fork import session_archive

    db.create_session("busy", source="cli")

    def _refuse(*_a, **_k):
        raise session_archive.SessionArchiveBlocked(["turn_or_compression"])

    monkeypatch.setattr("hermes_fork.session_archive.storage.assert_archivable", _refuse)
    assert rpc("busy")["error"]["code"] == 4024
    assert not db.get_session("busy")["archived"]
    assert events == []
