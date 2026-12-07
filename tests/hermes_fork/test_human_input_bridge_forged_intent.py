"""SB-05: a remote answer that arrives before its request was escalated is a forged mailbox intent.

The mailbox is a private file, but private to the OS account, which is also the account the agent's
own tool processes run as. A genuine remote answer (Switchboard alert, Telegram card) can only follow
the presenter showing the request, which happens after ``delay_seconds``. The production owner holds
that time in its own memory (monotonic), so a process that rewrites the mailbox cannot move it.
"""

import time

from hermes_fork.human_input_bridge import owner as owner_mod
from hermes_fork.human_input_bridge.mailbox import Mailbox
from hermes_fork.human_input_bridge.owner import OwnerBridge
from hermes_fork.human_input_bridge.switchboard import answer as switchboard_answer
from tests.hermes_fork.test_human_input_bridge_mailbox import RECIPIENT


class _EnforcingOwner(OwnerBridge):
    enforce_remote_delay = True


def _approval(owner, resolved, *, delay=120):
    pending = {"id": "req-1", "command": "systemctl --user restart hermes-gateway"}
    return owner._watch(
        "req-1",
        kind="approval",
        payload={
            "title": "Command approval",
            "command": pending["command"],
            "description": "x",
        },
        current=lambda: dict(pending),
        resolve=lambda r: resolved.append(r) or True,
        allowed_choices=["once", "deny"],
        delay_seconds=delay,
        expires_at=time.time() + 600,
    )


def _forge(path, handle):
    """What an agent's tool process can do: open the same file and write an intent for the row."""
    attacker = Mailbox(path)
    row = attacker.get(handle)
    assert row is not None
    return attacker.propose(
        handle,
        response={"choice": "once"},
        responder=row["recipient"],
        surface="switchboard",
    )


def test_premature_intent_is_refused_and_remote_copy_withdrawn(tmp_path, caplog):
    path = tmp_path / "private" / "m.sqlite"
    owner, resolved = _EnforcingOwner(Mailbox(path), RECIPIENT), []
    handle = _approval(owner, resolved)
    assert _forge(path, handle)  # the file write itself cannot be prevented
    with caplog.at_level("WARNING", logger=owner_mod.__name__):
        assert owner.drain() == 0
    assert resolved == []  # the gateway approval was never resolved
    assert owner.mailbox.get(handle)["status"] == "cancelled"
    assert handle not in owner._bindings
    assert "possible forged mailbox intent" in caplog.text
    # a second forged intent after withdrawal is refused by the mailbox itself
    assert not _forge(path, handle)


def test_forged_intent_through_the_switchboard_op_is_refused_too(tmp_path):
    path = tmp_path / "private" / "m.sqlite"
    owner, resolved = _EnforcingOwner(Mailbox(path), RECIPIENT), []
    handle = _approval(owner, resolved)
    box = Mailbox(path)
    assert box.claim_presentation(
        handle, "switchboard", due_at=0
    )  # forged "presented" marker
    assert switchboard_answer(box, handle, {"choice": "once"})["ok"] is True
    assert owner.drain() == 0
    assert resolved == []
    assert owner.mailbox.get(handle)["status"] == "cancelled"


def test_answer_after_escalation_is_applied(tmp_path, monkeypatch):
    path = tmp_path / "private" / "m.sqlite"
    owner, resolved = _EnforcingOwner(Mailbox(path), RECIPIENT), []
    handle = _approval(owner, resolved)
    real = time.monotonic
    monkeypatch.setattr(owner_mod.time, "monotonic", lambda: real() + 120)
    assert _forge(path, handle)  # a presenter-delivered answer looks exactly like this
    assert owner.drain() == 1
    assert resolved == [{"choice": "once"}]


def test_tolerance_never_rejects_an_answer_given_at_the_presenter_due_time(
    tmp_path, monkeypatch
):
    path = tmp_path / "private" / "m.sqlite"
    owner, resolved = _EnforcingOwner(Mailbox(path), RECIPIENT), []
    handle = _approval(owner, resolved, delay=5)
    due = owner.mailbox.get(handle)["due_at"]
    real_mono, real_wall = time.monotonic, time.time
    # Jump both clocks to the presenter's wall-clock due time (the earliest a card is shown).
    monkeypatch.setattr(
        owner_mod.time, "monotonic", lambda: real_mono() + (due - real_wall())
    )
    assert _forge(path, handle)
    assert owner.drain() == 1


def test_zero_delay_requests_have_no_floor(tmp_path):
    """Messaging asks are published with delay 0: the Mini App is their primary surface at once."""
    path = tmp_path / "private" / "m.sqlite"
    owner, resolved = _EnforcingOwner(Mailbox(path), RECIPIENT), []
    handle = _approval(owner, resolved, delay=0)
    assert _forge(path, handle)
    assert owner.drain() == 1


def test_component_owner_keeps_legacy_behaviour_and_runtime_owner_enforces():
    from hermes_fork.human_input_bridge.runtime import RuntimeOwner

    assert OwnerBridge.enforce_remote_delay is False
    assert RuntimeOwner.enforce_remote_delay is True
