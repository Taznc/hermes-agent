"""Upstream's archive-provenance cases (#117713) still hold under the fork's owned-work archive guard.

``tests/persistence_sqlite/conversation_store/test_auto_archived_lineage_reactivation.py`` publishes
compression children while KEEPING each compression lock. The fork's session-archive guard
(``hermes_fork/session_archive``) correctly treats a held compression lock as live owned work, so a
deliberate archive is refused and the idle sweep skips the lineage; four of those upstream cases are
therefore listed in ``hermes_fork/testing/superseded_upstream.py``.

This file re-runs the SAME upstream test bodies with one change: each compression releases its lock
once it has published, the order a real compression follows. Upstream's flags must then come out
exactly as upstream asserts, which proves the guard defers to upstream's provenance SQL instead of
replacing it (a manual archive survives a sweep and a re-activation; a sweep archive is undone by one).
"""

import pytest

from persistence.sqlite.conversation._store.compression import publish_compression_child
from tests.persistence_sqlite.conftest import backend, scope_a, scope_b  # noqa: F401  (fixtures)
from tests.persistence_sqlite.conversation_store import test_auto_archived_lineage_reactivation as up


def _compress_and_release(store, db, parent, child):
    holder = f"holder-{child}"
    assert store.coordination.try_acquire_compression_lock(session_id=parent, holder=holder, ttl_seconds=60)
    try:
        publish_compression_child(
            db, parent_session_id=parent, child_session_id=child, source="telegram", system_prompt="p",
            messages=[{"role": "user", "content": f"summary for {child}"}], compression_lock_holder=holder)
    finally:
        store.coordination.release_compression_lock(session_id=parent, holder=holder)


@pytest.fixture
def store(backend, scope_a):  # noqa: F811
    return backend.open(scope_a)


@pytest.fixture
def db(store):
    return store.holder()


@pytest.mark.parametrize("case", [
    "test_compression_after_auto_archive_unhides_the_live_chat",
    "test_compression_keeps_a_manually_archived_chat_hidden",
    "test_manual_archive_overrides_sweep_provenance",
    "test_sweep_does_not_relabel_a_manually_archived_ancestor",
])
def test_upstream_provenance_case_holds_once_compression_releases(case, store, db, monkeypatch):
    monkeypatch.setattr(up, "_compress", _compress_and_release)
    getattr(up, case)(store, db)


def test_held_compression_lock_still_blocks_a_manual_archive(store, db):
    """The reason the upstream cases are superseded: live compression is owned work."""
    from hermes_fork.session_archive import SessionArchiveBlocked
    from persistence.sqlite.conversation._store.sessions import set_session_archived

    up._lineage(store, db)  # upstream helper: leaves the mid->tip compression lock held
    with pytest.raises(SessionArchiveBlocked):
        set_session_archived(db, "tip", True)
