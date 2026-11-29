"""Durable record round-trip on a real profile store (spec t_07c75c42 §3).

The compressor reaches ``sessions.model_config`` through the storage handle it is bound with
(``bind_session_state(store, sid, persistence=store)``, as ``AIAgent`` binds its own store).
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from hermes_fork.compaction import watermark as wm
from persistence.conversation.lineage import CompressionChild
from persistence.conversation.messages import NewMessage
from persistence.conversation.sessions import NewSession, SessionLineageKind
from persistence_assembly import open_persistence, profile_scope

from .conftest import make_compressor


@pytest.fixture
def db(tmp_path: Path):
    store = open_persistence(profile_scope(home=tmp_path), eager=True)
    yield store
    store.close()


def _flush():
    wm._get_executor().submit(lambda: None).result(timeout=5)


def _create(db, session_id, **fields):
    db.sessions.create(NewSession(session_id=session_id, source="tui", **fields))


def _value(db, session_id):
    return db.sessions.get_model_config_value(session_id, wm.KEY)


def _bind(cc, db, session_id):
    cc.bind_session_state(db, session_id, persistence=db)


def _bound(db, session_id: str):
    cc = make_compressor()
    _bind(cc, db, session_id)
    return cc


def _deferred(db, session_id: str):
    """Bind, raise once, flush the durable write."""
    cc = _bound(db, session_id)
    cc.last_prompt_tokens = 490_000
    plan = wm.plan_raise(cc)
    wm.install_watermark(cc, plan.record)
    wm.schedule_durable_write(cc, plan.record).result(timeout=5)
    return cc


def test_durable_write_and_lazy_load_round_trip(db):
    _create(db, "P")
    _deferred(db, "P")
    stored = _value(db, "P")
    assert stored["tokens"] == 586_800 and stored["v"] == 1 and "session_id" not in stored
    # A fresh compressor (gateway restart + resume) loads it on its first getter read.
    fresh = _bound(db, "P")
    assert fresh.threshold_tokens == 586_800


def test_clear_tombstones_the_durable_record(db):
    _create(db, "P")
    cc = _deferred(db, "P")
    wm.clear_watermark(cc)
    _flush()
    assert _value(db, "P") is wm.CLEARED
    assert cc.threshold_tokens == 484_000
    assert _bound(db, "P").threshold_tokens == 484_000


def _rotate(db, parent: str, child: str) -> None:
    assert db.coordination.try_acquire_compression_lock(session_id=parent, holder="holder")
    db.lineage.publish_compression_child(
        parent, CompressionChild(session_id=child, source="tui", model="test/model",
                                 model_config={"reasoning_effort": "medium"}),
        [NewMessage.from_live({"role": "user", "content": "[CONTEXT COMPACTION] summary"})],
        compression_lock_holder="holder",
    )


def test_a_cleared_child_does_not_reinherit_from_its_parent(db):
    _create(db, "P")
    cc = _deferred(db, "P")
    _rotate(db, "P", "C")
    _bind(cc, db, "C")
    assert cc.threshold_tokens == 586_800
    wm.clear_watermark(cc)
    _flush()
    assert cc.threshold_tokens == 484_000
    # Restart + resume of the child: the tombstone wins over the parent's record.
    assert _bound(db, "C").threshold_tokens == 484_000


def test_clear_just_before_rotation_is_not_resurrected(db):
    """In-process rotation trusts the compressor's memory, even with the tombstone write still queued."""
    _create(db, "P")
    cc = _deferred(db, "P")
    gate = threading.Event()
    wm._get_executor().submit(gate.wait, 5)  # hold the single writer
    try:
        wm.clear_watermark(cc)
        _rotate(db, "P", "C")
        _bind(cc, db, "C")
        assert cc.threshold_tokens == 484_000
    finally:
        gate.set()
    _flush()


@pytest.mark.parametrize("kind", [SessionLineageKind.BRANCH, SessionLineageKind.RESET])
def test_branch_and_reset_rows_start_at_the_default(db, kind):
    _create(db, "P")
    _deferred(db, "P")
    db.sessions.end("P", "session_reset" if kind is SessionLineageKind.RESET else "branched")
    _create(db, "C", parent_session_id="P", lineage_kind=kind)
    assert _bound(db, "C").threshold_tokens == 484_000


def test_rotating_compaction_child_inherits_the_record(db):
    """Legacy rotation publishes the child with the agent's session-init model_config, not a copy of the
    parent's; the lazy load follows the compression lineage instead."""
    _create(db, "P")
    cc = _deferred(db, "P")
    _rotate(db, "P", "C")
    _bind(cc, db, "C")  # same compressor rebinds to the child id
    assert cc.threshold_tokens == 586_800
    _flush()
    assert _value(db, "C")["tokens"] == 586_800
    # And after a restart, the child row is self-contained.
    assert _bound(db, "C").threshold_tokens == 586_800


def test_magicmock_session_db_does_no_load_and_does_not_raise():
    cc = make_compressor()
    cc.bind_session_state(MagicMock(), "S", persistence=MagicMock(read_only=False))
    assert cc.threshold_tokens == 484_000
    assert vars(cc).get(wm._SLOT) is None


@pytest.mark.parametrize("raw", ["586800", {"v": 9, "tokens": 1, "context_length": 1},
                                 {"v": 1, "tokens": "lots", "context_length": 1_000_000}])
def test_invalid_durable_record_is_ignored_with_a_warning(db, raw, caplog):
    _create(db, "P")
    db.sessions.patch_model_config("P", {wm.KEY: raw})
    with caplog.at_level(logging.WARNING, logger=wm.__name__):
        cc = _bound(db, "P")
        assert cc.threshold_tokens == 484_000
    assert any("fork_compaction_watermark" in r.getMessage() and "P" in r.getMessage() for r in caplog.records)
