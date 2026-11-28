"""Switchboard presenter: one needs_you alert per escalation, answered once through the mailbox."""
import threading
import time
from types import SimpleNamespace

import pytest

from tests.waiting import wait_until

from hermes_fork import switchboard_alerts
from hermes_fork.config import SWITCHBOARD_RECIPIENT, human_input_bridge
from hermes_fork.human_input_bridge import switchboard
from hermes_fork.human_input_bridge.mailbox import Mailbox
from hermes_fork.human_input_bridge.owner import OwnerBridge

SB = {"enabled": True, "presenters": ["switchboard"], "delay_seconds": 0}


@pytest.fixture
def alerts(monkeypatch):
    written = []
    def writer(title, body, level, session_id, **kw):
        written.append({"title": title, "body": body, "level": level, "session_id": session_id, **kw})
        return written[-1]
    monkeypatch.setattr(switchboard_alerts, "_writer", writer)
    monkeypatch.setattr(switchboard_alerts, "_discovered", True)
    return written


def owner_for(tmp_path, delay=0):
    owner = OwnerBridge(Mailbox(tmp_path / "private" / "mailbox.db"), SWITCHBOARD_RECIPIENT)
    owner.presenters, owner.delay_seconds = ("switchboard",), delay
    return owner


@pytest.fixture
def approval_entry():
    from tools import approval
    from tools.approval_gateway_wait import _ApprovalEntry
    made = []
    def make(command, session="source", request_id="approval-exact"):
        entry = _ApprovalEntry({"request_id": request_id, "command": command, "description": "test"})
        with approval._lock:
            approval._gateway_queues.setdefault(session, []).append(entry)
        made.append(session)
        return entry
    yield make
    for session in made:
        approval.clear_session(session)


# ------------------------------------------------------------------ config

def test_presenters_default_to_telegram_and_switchboard_needs_no_telegram(tmp_path):
    tg = {"enabled": True, "telegram": {"user_id": 1, "chat_id": 2, "bot_id": 3}}
    assert human_input_bridge({"fork": {"human_input_bridge": tg}}, home=tmp_path)["presenters"] == ("telegram",)
    settings = human_input_bridge({"fork": {"human_input_bridge": SB}}, home=tmp_path)
    assert settings["presenters"] == ("switchboard",)
    assert settings["telegram"] is None and settings["recipient"] == SWITCHBOARD_RECIPIENT
    both = human_input_bridge({"fork": {"human_input_bridge": {**tg, "presenters": ["telegram", "switchboard"]}}}, home=tmp_path)
    assert both["recipient"]["bot_id"] == 3 and both["presenters"] == ("telegram", "switchboard")


@pytest.mark.parametrize("presenters", [[], "switchboard", ["mattermost"], [None]])
def test_bad_presenters_rejected(tmp_path, presenters):
    with pytest.raises(ValueError, match="presenters"):
        human_input_bridge({"fork": {"human_input_bridge": {**SB, "presenters": presenters}}}, home=tmp_path)


def test_telegram_presenter_still_requires_identity(tmp_path):
    with pytest.raises(ValueError, match="telegram"):
        human_input_bridge({"fork": {"human_input_bridge": {**SB, "presenters": ["telegram", "switchboard"]}}}, home=tmp_path)


# ------------------------------------------------------------------ escalation

def test_one_alert_per_escalation_only_after_delay(tmp_path, alerts, approval_entry):
    approval_entry("echo harmless")
    owner = owner_for(tmp_path, delay=60)
    try:
        handle = owner.watch_native_approval("source", "approval-exact", delay_seconds=60)
        assert switchboard.present_due(owner) == 0 and alerts == []
        later = time.time() + 61
        row = owner.mailbox.get(handle)
        # claim_presentation compares against the wall clock: move the row's clock instead of time.
        with owner.mailbox._transaction() as db:
            row["created_at"] -= 61
            owner.mailbox._save(db, row)
        assert switchboard.present_due(owner, now=later) == 1
        assert switchboard.present_due(owner, now=later + 5) == 0
        assert len(alerts) == 1
        alert = alerts[0]
        assert alert["level"] == "needs_you" and alert["title"].startswith("Approval needed: echo harmless")
        block = alert["request"]
        assert block["handle"] == handle and block["kind"] == "approval"
        assert block["choices"] == ["once", "deny"] and block["command"] == "echo harmless"
        assert set(block) == {"handle", "kind", "title", "created_at", "expires_at", "command", "description", "choices"}
        assert switchboard.present_due(owner_for(tmp_path), now=later) == 0  # owner with no bindings
    finally:
        owner.close()


def test_restarted_owner_never_repeats_a_presented_request(tmp_path, alerts, approval_entry):
    approval_entry("echo harmless")
    owner = owner_for(tmp_path)
    try:
        handle = owner.watch_native_approval("source", "approval-exact", delay_seconds=0)
        assert switchboard.present_due(owner) == 1
        assert not owner.mailbox.claim_presentation(handle, "switchboard", due_at=0)
        assert switchboard.present_due(owner) == 0
    finally:
        owner.close()


def test_missing_plugin_writes_nothing_and_settles_nothing(tmp_path, monkeypatch, approval_entry):
    monkeypatch.setattr(switchboard_alerts, "_writer", None)
    monkeypatch.setattr(switchboard_alerts, "_discovered", True)
    entry = approval_entry("echo harmless")
    owner = owner_for(tmp_path)
    try:
        handle = owner.watch_native_approval("source", "approval-exact", delay_seconds=0)
        assert switchboard.present_due(owner) == 0
        assert "switchboard" not in (owner.mailbox.get(handle).get("presented") or {})
        assert not entry.event.is_set()
    finally:
        owner.close()


def test_telegram_only_owner_never_presents(tmp_path, alerts, approval_entry):
    approval_entry("echo harmless")
    owner = owner_for(tmp_path)
    owner.presenters = ("telegram",)
    try:
        owner.watch_native_approval("source", "approval-exact", delay_seconds=0)
        assert switchboard.present_due(owner) == 0 and alerts == []
    finally:
        owner.close()


# ------------------------------------------------------------------ answers

def test_answer_settles_once_and_second_answer_is_refused(tmp_path, alerts, approval_entry):
    entry = approval_entry("echo harmless")
    owner = owner_for(tmp_path)
    try:
        handle = owner.watch_native_approval("source", "approval-exact", delay_seconds=0)
        switchboard.present_due(owner)
        assert switchboard.open_requests(owner.mailbox)[0]["handle"] == handle
        assert switchboard.answer(owner.mailbox, handle, {"choice": "once"}) == {"ok": True, "handle": handle, "status": "submitting"}
        second = switchboard.answer(owner.mailbox, handle, {"choice": "deny"})
        assert second["ok"] is False and second["reason"] == "settled"
        assert owner.drain() == 1
        assert entry.result == "once"
        # The native approval is acknowledged on the waiter's own receipt (no waiter thread here;
        # the production-pump test below covers the full submitted settlement).
        assert owner.mailbox.get(handle)["surface"] == "switchboard"
        third = switchboard.answer(owner.mailbox, handle, {"choice": "once"})
        assert third["reason"] == "settled"
        assert [r["state"] for r in switchboard.open_requests(owner.mailbox)] == ["submitting"]
        assert switchboard.statuses(owner.mailbox, [handle, "nope"]) == {handle: "submitting", "nope": "unknown"}
    finally:
        owner.close()


def test_expired_request_is_refused(tmp_path, alerts):
    box = Mailbox(tmp_path / "private" / "mailbox.db")
    handle = box.publish(kind="approval", payload={"command": "echo hi"}, owner_id="owner", request_id="r",
                         recipient=SWITCHBOARD_RECIPIENT, expires_at=time.time() + 0.2, delay_seconds=0,
                         allowed_choices=["once", "deny"])
    assert box.claim_presentation(handle, "switchboard", due_at=0)
    time.sleep(0.3)
    refused = switchboard.answer(box, handle, {"choice": "once"})
    assert refused["ok"] is False and refused["reason"] == "expired"
    assert box.get(handle)["status"] == "pending"
    assert switchboard.statuses(box, [handle]) == {handle: "expired"}
    assert switchboard.open_requests(box) == []


def test_unknown_and_unpresented_handles_are_refused(tmp_path):
    box = Mailbox(tmp_path / "private" / "mailbox.db")
    handle = box.publish(kind="approval", payload={"command": "echo hi"}, owner_id="owner", request_id="r",
                         recipient=SWITCHBOARD_RECIPIENT, delay_seconds=0, allowed_choices=["once", "deny"])
    # Pending but never escalated to Switchboard (e.g. a Telegram-only request): not answerable here.
    assert switchboard.answer(box, handle, {"choice": "once"})["reason"] == "unknown"
    assert switchboard.answer(box, "x" * 32, {"choice": "once"})["reason"] == "unknown"
    assert switchboard.answer(box, None, {"choice": "once"})["reason"] == "unknown"
    assert box.get(handle)["status"] == "pending"


def test_destructive_approval_is_never_auto_settled(tmp_path, alerts, approval_entry):
    entry = approval_entry("rm -rf / --no-preserve-root")
    owner = owner_for(tmp_path)
    try:
        handle = owner.watch_native_approval("source", "approval-exact", delay_seconds=0)
        assert switchboard.present_due(owner) == 1
        for _ in range(3):
            switchboard.present_due(owner)
            owner.drain()
        assert not entry.event.is_set() and entry.result is None
        assert owner.mailbox.get(handle)["status"] == "pending"
        for bad in ({"choice": "always"}, {"choice": "session"}, {}, {"choice": "once", "extra": 1},
                    {"cancel": True}, "once", None):
            refused = switchboard.answer(owner.mailbox, handle, bad)
            assert refused["ok"] is False and refused["reason"] == "invalid", bad
        assert owner.mailbox.get(handle)["status"] == "pending" and not entry.event.is_set()
        assert switchboard.answer(owner.mailbox, handle, {"choice": "deny"})["ok"]
        owner.drain()
        assert entry.result == "deny"
    finally:
        owner.close()


def test_clarify_answers_validated_then_applied(tmp_path, alerts):
    from tools import clarify_gateway as clarify
    pending = clarify.register("cq", "source", "Which colour?", ["red", "blue"])
    owner = owner_for(tmp_path)
    try:
        handle = owner.watch_native_clarify("cq", delay_seconds=0)
        assert switchboard.present_due(owner) == 1
        block = alerts[0]["request"]
        assert block["kind"] == "ask" and block["questions"] == [
            {"id": "cq", "question": "Which colour?", "choices": ["red", "blue"], "multi_select": False, "allow_other": True}]
        assert switchboard.answer(owner.mailbox, handle, {"answers": {}})["reason"] == "invalid"
        assert switchboard.answer(owner.mailbox, handle, {"answers": {"cq": ["red"]}})["reason"] == "invalid"
        assert switchboard.answer(owner.mailbox, handle, {"answers": {"cq": 5}})["reason"] == "invalid"
        assert switchboard.answer(owner.mailbox, handle, {"answers": {"cq": "green, typed"}})["ok"]
        assert owner.drain() == 1
        assert pending.response == "green, typed"
    finally:
        clarify.clear_session("source")
        owner.close()


def test_ask_choices_are_enforced_without_allow_other(tmp_path):
    box = Mailbox(tmp_path / "private" / "mailbox.db")
    payload = {"title": "Pick", "questions": [
        {"id": "a", "question": "One?", "choices": [{"label": "x"}, {"label": "y"}]},
        {"id": "b", "question": "Many?", "choices": [{"label": "p"}, {"label": "q"}], "multi_select": True, "allow_other": True}]}
    handle = box.publish(kind="ask", payload=payload, owner_id="o", request_id="r",
                         recipient=SWITCHBOARD_RECIPIENT, delay_seconds=0)
    assert box.claim_presentation(handle, "switchboard", due_at=0)
    bad = switchboard.answer(box, handle, {"answers": {"a": "z", "b": ["p"]}})
    assert bad["reason"] == "invalid"
    assert switchboard.answer(box, handle, {"answers": {"a": "x", "b": "p"}})["reason"] == "invalid"
    ok = switchboard.answer(box, handle, {"answers": {"a": "x", "b": ["p", "typed"]}})
    assert ok["ok"]
    answers = box.get(handle)["response"]["payload"]["answers"]
    assert answers == {"a": {"response": "x", "notes": ""}, "b": {"response": ["p", "typed"], "notes": "", "other": "typed"}}


def test_cancel_is_an_explicit_ask_answer(tmp_path):
    box = Mailbox(tmp_path / "private" / "mailbox.db")
    handle = box.publish(kind="ask", payload={"questions": [{"id": "a", "question": "?"}]}, owner_id="o",
                         request_id="r", recipient=SWITCHBOARD_RECIPIENT, delay_seconds=0)
    box.claim_presentation(handle, "switchboard", due_at=0)
    assert switchboard.answer(box, handle, {"cancel": True})["ok"]
    assert box.get(handle)["response"] == {"action": "cancel", "payload": {}}


def test_mailbox_for_home_needs_switchboard_presenter_and_existing_mailbox(tmp_path):
    assert switchboard.mailbox_for_home(tmp_path, config={}) is None
    assert switchboard.mailbox_for_home(tmp_path, config={"fork": {"human_input_bridge": SB}}) is None  # no mailbox yet
    Mailbox(tmp_path / "human-input-bridge" / "mailbox.sqlite3")
    assert switchboard.mailbox_for_home(tmp_path, config={"fork": {"human_input_bridge": SB}}) is not None
    tg = {"enabled": True, "telegram": {"user_id": 1, "chat_id": 2, "bot_id": 3}}
    assert switchboard.mailbox_for_home(tmp_path, config={"fork": {"human_input_bridge": tg}}) is None
    (tmp_path / "config.yaml").write_text("fork:\n  human_input_bridge:\n    enabled: true\n    presenters: [switchboard]\n")
    assert switchboard.mailbox_for_home(tmp_path) is not None


# ------------------------------------------------------------------ production pump

def test_runtime_owner_escalates_gateway_approval_and_hub_answer_reaches_waiter(tmp_path, monkeypatch, alerts):
    from gateway.run_turn_runner import TurnRunner
    from hermes_fork.human_input_bridge.runtime import bind_agent, release_agent
    from tools.approval_gateway_wait import _await_gateway_decision
    monkeypatch.setattr("hermes_constants.get_hermes_home", lambda: tmp_path)
    agent = SimpleNamespace(session_id="sess-1")
    owner = bind_agent(agent, config={"fork": {"human_input_bridge": SB}})
    turn = object.__new__(TurnRunner)
    turn._approval_owner = None
    turn._fork_human_input_owner = owner
    turn._ctx = SimpleNamespace(session_key="sb-source")
    monkeypatch.setattr(turn, "_render_approval_sync", lambda data: None)
    result = []
    worker = threading.Thread(target=lambda: result.append(_await_gateway_decision(
        "sb-source", turn._approval_notify_sync, {"command": "echo harmless", "description": "test"})))
    worker.start()
    try:
        wait_until(lambda: len(alerts) == 1, timeout=10)
        handle = alerts[0]["request"]["handle"]
        assert alerts[0]["session_id"] == "sess-1"
        assert switchboard.answer(owner.mailbox, handle, {"choice": "deny"})["ok"]
        worker.join(10)
        assert result[0]["choice"] == "deny"
        wait_until(lambda: owner.mailbox.get(handle)["status"] == "submitted", timeout=5)
        assert switchboard.answer(owner.mailbox, handle, {"choice": "once"})["reason"] == "settled"
        assert switchboard.open_requests(owner.mailbox) == []
        assert switchboard.statuses(owner.mailbox, [handle]) == {handle: "submitted"}
        time.sleep(1.2)
        assert len(alerts) == 1
    finally:
        from tools import approval
        approval.clear_session("sb-source")
        worker.join(5)
        release_agent(agent)
