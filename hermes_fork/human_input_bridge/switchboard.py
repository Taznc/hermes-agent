"""Switchboard presenter for the human-input bridge (T1, platform independent).

An ask/clarify/approval bound by any source owner (gateway turn on any platform, TUI sidecar)
that is still pending ``delay_seconds`` after publication is escalated as exactly ONE
``needs_you`` alert carrying a public ``request`` block (switchboard-alerts CONTRACT v0.3.0).
The hub answers through the plugin's ``{"op":"answer"}``, which lands here: one validated
mailbox intent, which the original source owner applies and acknowledges (the only settlement).

Nothing here settles a request, picks a default, or answers an approval by itself: an
unanswered request times out on its original waiter exactly as without the bridge.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from .mailbox import TERMINAL, Mailbox

log = logging.getLogger(__name__)

PRESENTER = "switchboard"
SURFACE = "switchboard"
MAX_QUESTIONS = 20
MAX_CHOICES = 20
QUESTION_MAX = 2000
CHOICE_MAX = 200
COMMAND_MAX = 4000
DESCRIPTION_MAX = 2000
ANSWER_MAX = 16000
OPEN_MAX = 200
_warned = set()


def _ms(seconds):
    return None if seconds is None else int(seconds * 1000)


def questions(row):
    """Normalised questions of an ask/clarify row: ``[{id, question, choices, multi_select,
    allow_other}]``. Used both for the public block and to validate answers, so they never drift."""
    payload = row["payload"] if isinstance(row.get("payload"), dict) else {}
    raw = payload.get("questions")
    if not isinstance(raw, list):
        raw = [payload] if payload.get("question") else []
    out = []
    for q in raw[:MAX_QUESTIONS]:
        # Every source keys answers by the question's own id (``qid`` or ``id``); a question
        # without one cannot be answered remotely, so it is never offered.
        qid = q.get("qid", q.get("id")) if isinstance(q, dict) else None
        if not isinstance(qid, str) or not qid or len(qid) > 64:
            continue
        choices = []
        for c in (q.get("choices") or [])[:MAX_CHOICES]:
            label = c.get("label") if isinstance(c, dict) else c
            if isinstance(label, str) and label.strip():
                choices.append(label.strip()[:CHOICE_MAX])
        # Hermes clarify always accepts typed text; Ask only when the question says so.
        free = row["kind"] == "clarify" or bool(q.get("allow_other")) or not choices
        out.append({"id": qid,
                    "question": str(q.get("question") or q.get("prompt") or "")[:QUESTION_MAX],
                    "choices": choices, "multi_select": bool(q.get("multi_select")),
                    "allow_other": free})
    return out


def request_block(row):
    """The public projection of a mailbox row (whitelisted fields only, never owner/source ids)."""
    payload = row["payload"] if isinstance(row.get("payload"), dict) else {}
    approval = row["kind"] == "approval"
    block = {"handle": row["handle"], "kind": "approval" if approval else "ask",
             "created_at": _ms(row["created_at"]), "expires_at": _ms(row["expires_at"])}
    if approval:
        # The approval projection is already force-redacted by the owner before publication.
        block.update(title=str(payload.get("title") or "Command approval")[:200],
                     command=str(payload.get("command") or "")[:COMMAND_MAX],
                     description=str(payload.get("description") or "")[:DESCRIPTION_MAX],
                     choices=list(row["allowed_choices"]))
    else:
        qs = questions(row)
        title = payload.get("title") or (qs[0]["question"] if qs else "") or "Question"
        block.update(title=str(title).strip().splitlines()[0][:200] if str(title).strip() else "Question",
                     questions=qs)
    return block


def _alert_text(block):
    if block["kind"] == "approval":
        first = (block["command"].splitlines() or [""])[0]
        title = f"Approval needed: {first}" if first else "Approval needed"
        body = f"```\n{block['command']}\n```"
        if block["description"]:
            body += f"\n\n{block['description']}"
        body += "\n\nChoices: " + " / ".join(block["choices"])
    else:
        title = f"Question: {block['title']}"
        lines = []
        for q in block["questions"]:
            lines.append(f"- {q['question']}")
            if q["choices"]:
                lines.append("  " + " / ".join(q["choices"]))
        body = "\n".join(lines)
    if block["expires_at"]:
        body += f"\n\nExpires {time.strftime('%Y-%m-%d %H:%M %Z', time.localtime(block['expires_at'] / 1000))}."
    return title[:200], body


def _warn_once(key, msg, *args):
    if key not in _warned:
        _warned.add(key)
        log.warning(msg, *args)


def present_due(owner, now=None):
    """Escalate this owner's due, still-pending requests; returns how many alerts were written.
    Called from the owner's pump, so it covers every origin that binds an owner."""
    if PRESENTER not in getattr(owner, "presenters", ()):
        return 0
    with owner._lock:
        handles = list(owner._bindings)
    if not handles:
        return 0
    from hermes_fork import switchboard_alerts
    if switchboard_alerts.writer() is None:
        _warn_once("writer", "human-input bridge: Switchboard presenter configured but the "
                   "switchboard-alerts plugin (>= 0.3.0) is not loaded; requests are not escalated")
        return 0
    now = time.time() if now is None else now
    written = 0
    for handle in handles:
        row = owner.mailbox.get(handle)
        if not row or row["status"] != "pending" or PRESENTER in (row.get("presented") or {}):
            continue
        due = row["created_at"] + owner.delay_seconds
        if due > now or not owner.mailbox.claim_presentation(handle, PRESENTER, due_at=due):
            continue
        block = request_block(row)
        if block["kind"] == "ask" and not block["questions"]:
            continue  # nothing answerable remotely; the original surface still has it
        title, body = _alert_text(block)
        try:
            switchboard_alerts.write_alert(title, body, "needs_you", request=block,
                                           session_id=getattr(getattr(owner, "agent", None), "session_id", None))
            written += 1
        except Exception:
            # At most once, like the Telegram card: the original request stays answerable locally.
            log.warning("human-input bridge: Switchboard alert failed; request remains active", exc_info=True)
    return written


# ------------------------------------------------------------------ plugin ops (hub answers)

def mailbox_for_home(home, config=None):
    """This profile's mailbox when the bridge is enabled with the Switchboard presenter, else None.
    Never creates a mailbox that the bridge has not created."""
    from hermes_fork.config import human_input_bridge
    home = Path(home)
    if config is None:
        config = _read_config(home)
    settings = human_input_bridge(config, home=home)
    if settings is None or PRESENTER not in settings["presenters"] or not settings["mailbox_path"].exists():
        return None
    return Mailbox(settings["mailbox_path"])


def _read_config(home):
    """The profile's effective config via the canonical reader, scoped to ``home``."""
    from hermes_cli.config import load_config_readonly
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    token = set_hermes_home_override(home)
    try:
        return load_config_readonly()
    finally:
        reset_hermes_home_override(token)


def _expired(mailbox, row):
    return mailbox._expired(row)


def open_requests(mailbox):
    """Requests this presenter escalated that can still be answered (``pending``) or were answered
    and await the source owner (``submitting``), oldest first, at most 200."""
    out = []
    for row in mailbox.presented(PRESENTER, limit=10000):
        if row["status"] in ("pending", "submitting") and not _expired(mailbox, row):
            out.append({**request_block(row), "state": row["status"]})
    return out[-OPEN_MAX:]


def statuses(mailbox, handles):
    """``{handle: state}`` for handles this presenter escalated: ``pending``/``submitting``,
    a terminal mailbox status (``submitted``/``cancelled``/``timed_out``/``undelivered``),
    ``expired`` (deadline passed, owner not yet acknowledged) or ``unknown``."""
    out = {}
    for handle in handles[:OPEN_MAX]:
        row = mailbox.get(handle) if isinstance(handle, str) and handle else None
        if not row or PRESENTER not in (row.get("presented") or {}):
            out[str(handle)[:64]] = "unknown"
        elif row["status"] not in TERMINAL and _expired(mailbox, row):
            out[handle] = "expired"
        else:
            out[handle] = row["status"]
    return out


class Refused(ValueError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def _intent(row, response):
    if not isinstance(response, dict):
        raise Refused("invalid", "response must be an object")
    if row["kind"] == "approval":
        # Exactly one explicit choice; never a default, never a broader grant than offered.
        if set(response) != {"choice"} or response["choice"] not in row["allowed_choices"]:
            raise Refused("invalid", "approval response must be {\"choice\": one of "
                          + ", ".join(row["allowed_choices"]) + "}")
        return {"choice": response["choice"]}
    if response == {"cancel": True}:
        return {"action": "cancel", "payload": {}}
    if set(response) != {"answers"} or not isinstance(response["answers"], dict):
        raise Refused("invalid", "response must be {\"answers\": {...}} or {\"cancel\": true}")
    qs = {q["id"]: q for q in questions(row)}
    answers = response["answers"]
    if set(answers) != set(qs):
        raise Refused("invalid", "answers must name exactly the request's question ids: " + ", ".join(qs))
    out = {}
    for qid, value in answers.items():
        q = qs[qid]
        if value is None:
            out[qid] = {"deferred": True, "response": "", "notes": ""}
            continue
        values = value if isinstance(value, list) else [value]
        if isinstance(value, list) != q["multi_select"]:
            raise Refused("invalid", f"question {qid} takes " + ("a list of choices" if q["multi_select"] else "one answer"))
        if not all(isinstance(v, str) and len(v) <= ANSWER_MAX for v in values) or len(set(values)) != len(values):
            raise Refused("invalid", f"answers to {qid} must be distinct strings of at most {ANSWER_MAX} characters")
        other = [v for v in values if v not in q["choices"]]
        if other and (not q["allow_other"] or len(other) > 1):
            raise Refused("invalid", f"answer to {qid} must be one of its choices")
        answer = {"response": list(values) if isinstance(value, list) else value, "notes": ""}
        if other and q["choices"]:
            answer["other"] = other[0]  # fork-ask's typed-answer form (validate_answer)
        out[qid] = answer
    return {"action": "submit", "payload": {"answers": out}}


def answer(mailbox, handle, response):
    """Queue the hub's answer as the one mailbox intent for ``handle``. Returns
    ``{"ok": true, "status": "submitting"}`` or ``{"ok": false, "reason": unknown|expired|settled|invalid}``.
    The source owner applies it and acknowledges; a second answer is always refused."""
    try:
        row = mailbox.get(handle) if isinstance(handle, str) and handle else None
        if not row or PRESENTER not in (row.get("presented") or {}):
            raise Refused("unknown", "unknown request")
        if row["status"] == "pending" and _expired(mailbox, row):
            raise Refused("expired", "request expired")
        if row["status"] != "pending":
            raise Refused("settled", f"request already {row['status']}")
        intent = _intent(row, response)
        # The responder is the row's own bound recipient. Callers are trusted by surface, not by
        # user id: the switchboard-alerts plugin refuses this op from messaging chats (source set),
        # so only ``hermes serve`` RPC (the hub, the owner's TUI/Desktop) and the local CLI reach it.
        # Only Switchboard-escalated rows qualify.
        if mailbox.propose(handle, response=intent, responder=row["recipient"], surface=SURFACE):
            return {"ok": True, "handle": handle, "status": "submitting"}
        row = mailbox.get(handle)
        if row and row["status"] == "pending" and _expired(mailbox, row):
            raise Refused("expired", "request expired")
        raise Refused("settled", "request already answered or settled")
    except Refused as exc:
        return {"ok": False, "handle": handle if isinstance(handle, str) else None,
                "reason": exc.reason, "error": str(exc)}
