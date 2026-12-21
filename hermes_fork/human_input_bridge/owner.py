"""Source-process adapters to existing resolver primitives, not replacement registries.

Construct one bridge per live owner/profile generation. Never reconstruct an old
owner epoch after process restart; orphaned handles cannot settle a new request.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
import secrets
import threading
import time

from .mailbox import TERMINAL, binding_digest

log = logging.getLogger(__name__)


def _fold_note(value, note):
    """Clarify waiters take one raw answer and have no notes field, so a remote note (the
    ``{value, note}`` answer form) is folded into the text instead of being dropped: note-only is
    the typed answer, a single answer gets ``\\n\\nNote: ...`` appended, a list gets one extra item."""
    if not isinstance(note, str) or not note:
        return value
    if value is None:
        return note
    if isinstance(value, list):
        return [*value, f"Note: {note}"]
    return f"{value}\n\nNote: {note}" if isinstance(value, str) else value


@dataclass
class _Binding:
    digest: str
    snapshot: dict
    current: object
    resolve: object
    deferred_ack: bool = False
    awaiting_ack: bool = False
    accepted_at: float | None = None
    receipt: object = None
    # Owner-held (in-process, monotonic) earliest time a REMOTE answer may be applied: the request's own
    # escalation time. None = no floor (delay 0, or an owner that does not enforce it). See drain().
    remote_not_before: float | None = None


#: A remote presenter (Telegram card, Switchboard alert) shows a request only once its escalation delay
#: has passed, so a genuine remote answer can never precede it. The mailbox is a file any process of the
#: same OS account can write; an intent that arrives earlier did not come from a presenter (an agent's own
#: tool process writing the mailbox to approve its own command, SB-05). The tolerance absorbs the
#: wall-clock (mailbox ``due_at``) vs monotonic (owner) skew; it is far below any configured delay.
REMOTE_ANSWER_TOLERANCE_S = 1.0


class OwnerBridge:
    #: Refuse remote intents that arrive before the request's escalation delay (see REMOTE_ANSWER_TOLERANCE_S).
    #: The production owner (runtime.RuntimeOwner) turns it on; component tests that answer at once keep it off.
    enforce_remote_delay = False

    def __init__(self, mailbox, recipient):
        self.mailbox = mailbox
        self.recipient = dict(recipient)
        self.owner_id = secrets.token_urlsafe(32)
        self._bindings = {}
        self._lock = threading.RLock()
        self._closed = False

    def close(self):
        """Invalidate unsatisfied projections at owner teardown; do not cancel a source receipt."""
        with self._lock:
            self._closed = True
            for handle, binding in list(self._bindings.items()):
                receipt = binding.receipt() if binding.receipt is not None else None
                if receipt is not None:
                    self.settle(handle, *receipt, authoritative=True)
                elif not binding.awaiting_ack:
                    self.settle(handle, "cancelled")

    def _watch(self, request_id, *, kind, payload, current, resolve, expires_at=None,
               delay_seconds=120, allowed_choices=None, deferred_ack=False, receipt=None):
        with self._lock:
            if self._closed:
                return None
            snapshot = current()
            if snapshot is None:
                return None
            not_before = None
            if self.enforce_remote_delay and delay_seconds and delay_seconds > 0:
                not_before = time.monotonic() + delay_seconds - REMOTE_ANSWER_TOLERANCE_S
            handle = self.mailbox.publish(kind=kind, payload=payload, owner_id=self.owner_id,
                                          request_id=request_id, recipient=self.recipient,
                                          expires_at=expires_at, delay_seconds=delay_seconds,
                                          allowed_choices=allowed_choices)
            self._bindings[handle] = _Binding(binding_digest(self.mailbox.get(handle)), snapshot,
                                              current, resolve, deferred_ack, receipt=receipt,
                                              remote_not_before=not_before)
            return handle

    @staticmethod
    def _find(snapshots, request_id):
        return next((r for r in snapshots if r["id"] == request_id), None)

    @staticmethod
    def _check_request(frame, kind, payload):
        if frame is None:
            raise ValueError("unknown source request")
        params = frame.get("params", {})
        valid = (kind == "ask" and frame["method"] == "fork.plugin.request"
                 and params.get("kind") == "fork-ask/questions" and params.get("payload") == payload)
        if kind == "clarify":
            valid = frame["method"] == "clarify" and {k: v for k, v in params.items() if k != "session_id"} == payload
        if not valid:
            raise ValueError("source request kind/payload mismatch; secrets are never projected")

    @staticmethod
    def _stable(frame, kind):
        if frame is not None and kind == "clarify":
            frame = {**frame, "params": {k: v for k, v in frame["params"].items() if k != "answers"}}
        return frame

    @staticmethod
    def _batch_result(req, response):
        from approval.clarify_batch import settle_batch
        if response.get("outcome") == "cancelled":
            return settle_batch(req.locked, ended="cancelled")
        answers = response.get("answers")
        if (not isinstance(answers, dict) or set(answers) != set(req.qids or [])
                or any(v is not None and (not isinstance(v, str) or len(v) > 16000) for v in answers.values())):
            return None
        # The original registry owns locks. Remote frames cannot replace an already locked answer.
        return settle_batch({**answers, **req.locked}, ended="submitted")

    def watch_tui(self, session_id, request_id, *, kind, payload, **options):
        from tui_gateway import server_requests as source
        from .receipts import structured_receipt, tui_cancellations
        tui_cancellations(source)
        with source._lock:
            pending = source._open.get(request_id)
            if pending is None or pending.sid != session_id:
                return None
        def current():
            with source._lock:
                return self._stable(pending.snapshot(), kind) if source._open.get(request_id) is pending else None
        self._check_request(current() or self._stable(pending.snapshot(), kind), kind, payload)
        if kind == "clarify":
            options["receipt"] = lambda: structured_receipt(pending)
        resolve = lambda response: source.resolve_response({"jsonrpc": "2.0", "id": request_id, "result": response})
        if kind == "clarify":
            def resolve(response):
                with source._lock:
                    req = source._open.get(request_id)
                    if req is None or req.sid != session_id or req.method != "clarify":
                        return False
                    result = self._batch_result(req, response)
                    if result is None:
                        return False
                    source._open.pop(request_id)
                    req.result, req.answered = result, True
                req.event.set()
                return True
        return self._watch(request_id, kind=kind, payload=payload, current=current, resolve=resolve, **options)

    def watch_authority(self, events, session_id, request_id, *, kind, payload, **options):
        from gateway import session_server_requests as source
        from .receipts import structured_receipt
        with source._lock:
            pending_source = source._open.get(request_id)
            if pending_source is None or pending_source.events is not events or pending_source.session_id != session_id:
                return None
        def frame():
            return {"id": request_id, "method": pending_source.method, "params": pending_source.params}
        def current():
            with source._lock:
                return self._stable(frame(), kind) if source._open.get(request_id) is pending_source else None
        self._check_request(self._stable(frame(), kind), kind, payload)
        if kind == "clarify":
            options["receipt"] = lambda: structured_receipt(pending_source)
        # This runs inside the original owner, not on a remote actor's connection. Identity of
        # both the stream AND session must still match the source registration at resolution.
        resolve = lambda response: source.resolve(
            {"jsonrpc": "2.0", "id": request_id, "result": response},
            session_ok=lambda sid, stream: sid == session_id and stream is events)
        if kind == "clarify":
            def resolve(response):
                with source._lock:
                    pending = source._open.get(request_id)
                    if pending is None or pending.events is not events or pending.session_id != session_id:
                        return False
                    result = self._batch_result(pending, response)
                    if result is None:
                        return False
                    source._open.pop(request_id)
                    pending.result = result
                pending.event.set()
                return True
        return self._watch(request_id, kind=kind, payload=payload, current=current, resolve=resolve, **options)

    def watch_native_approval(self, session_key, request_id, **options):
        from approval import gate as source
        from agent.redact import redact_sensitive_text
        if not request_id:
            raise ValueError("exact approval queue id required")
        data = next((r for r in source.list_gateway_approvals(session_key) if r.get("request_id") == request_id), None)
        if data is None:
            return None
        payload = {"title": "Command approval", "command": redact_sensitive_text(str(data.get("command", "")), force=True),
                   "description": redact_sensitive_text(str(data.get("description", "")), force=True)}
        return self.watch_approval(session_key, request_id, payload=payload, allowed_choices=["once", "deny"], **options)

    def watch_native_clarify(self, request_id, **options):
        from approval import clarify_gateway as source
        entry = source.get_pending(request_id)
        if entry is None:
            return None
        payload = {"questions": [{"id": request_id, "question": entry.question,
                                  "choices": entry.choices, "multi_select": entry.multi_select}]}
        def current():
            live = source.get_pending(request_id)
            return payload if live is entry else None
        def commit(value):
            with source._lock:
                if source.get_pending(request_id) is not entry:
                    return False
                return source.resolve_gateway_clarify(request_id, value)
        def resolve(response):
            if response.get("outcome") == "cancelled":
                return commit(source.CANCELLED)
            answers = response.get("answers")
            if not isinstance(answers, dict) or set(answers) != {request_id}:
                return False
            value = answers[request_id]
            if value is None:
                value = source.SKIPPED
            elif not isinstance(value, str) or len(value) > 16000:
                return False
            return commit(value)
        from .receipts import native_receipt
        return self._watch(request_id, kind="clarify", payload=payload, current=current, resolve=resolve,
                           receipt=lambda: native_receipt(entry, source), **options)

    def watch_approval(self, session_key, request_id, *, payload, allowed_choices, **options):
        from approval import gate as source
        def current():
            return next((r for r in source.list_gateway_approvals(session_key) if r.get("request_id") == request_id), None)
        resolve = lambda response: source.resolve_gateway_approval(session_key, response["choice"], request_id=request_id) == 1
        handle = self._watch(request_id, kind="approval", payload=payload, current=current, resolve=resolve,
                             allowed_choices=allowed_choices, deferred_ack=True, **options)
        # Additive observer: never steal Desktop's existing settle callback.
        if not source.observe_gateway_settle(session_key, request_id, lambda reason: self.settle(handle, reason)):
            self.settle(handle, "cancelled")
        return handle

    def settle(self, handle, reason, result=None, *, authoritative=False):
        """Called only by the source owner after local answer, expiry, cancel or withdrawal."""
        status = {"resolved": "submitted", "timeout": "timed_out", "interrupted": "cancelled"}.get(reason, reason)
        if status not in TERMINAL:
            status = "cancelled"
        row = self.mailbox.get(handle)
        binding = self._bindings.get(handle)
        if row is None or binding is None:
            return False
        accepted_at = binding.accepted_at
        if not authoritative and status == "submitted" and self.mailbox._expired(row, accepted_at):
            status = "timed_out"
        accepted = self.mailbox._acknowledge(handle, owner_id=self.owner_id, status=status,
                                              result=result, accepted_at=accepted_at, source_settled=authoritative)
        if accepted:
            self._bindings.pop(handle, None)
        return accepted

    def drain(self):
        """Apply queued intents in the original source process. Sending is not settlement."""
        applied = 0
        with self._lock:
            for handle, binding in list(self._bindings.items()):
                row = self.mailbox.get(handle)
                if row["status"] in TERMINAL:
                    self._bindings.pop(handle, None)
                    continue
                if binding.digest != binding_digest(row):
                    self.settle(handle, "cancelled")
                    continue
                receipt = binding.receipt() if binding.receipt is not None else None
                if receipt is not None:
                    self.settle(handle, *receipt, authoritative=True)
                    continue
                if binding.awaiting_ack:
                    continue
                if self.mailbox._expired(row):
                    self.settle(handle, "timed_out")
                    continue
                current = binding.current()
                if current is None:
                    # Removal can precede the source's event/result commit. Await its receipt.
                    if binding.receipt is None:
                        self.settle(handle, "cancelled")
                    continue
                if current != binding.snapshot:
                    self.settle(handle, "cancelled")
                    continue
                if row["status"] != "submitting":
                    continue
                if binding.remote_not_before is not None and time.monotonic() < binding.remote_not_before:
                    # No presenter has shown this request yet, so no human answered it remotely: refuse the
                    # intent and withdraw the remote projection. The original waiter (Desktop, CLI, native
                    # Telegram buttons) is untouched and still answerable there.
                    log.warning("human-input bridge: refused a %s answer for %s %s that arrived before the request "
                                "was escalated to any remote surface (possible forged mailbox intent); the remote "
                                "copy is withdrawn, the original prompt stays open",
                                str(row.get("surface") or "remote")[:32], row["kind"], row["request_id"])
                    self.settle(handle, "cancelled")
                    continue
                binding.awaiting_ack = binding.deferred_ack
                binding.accepted_at = time.time()
                if self.mailbox._expired(row, binding.accepted_at):
                    self.settle(handle, "timed_out")
                    continue
                response = row["response"]
                surface = row.get("surface") or "telegram"
                cancelled = row["kind"] != "approval" and response.get("action") == "cancel"
                if cancelled:
                    response = {"outcome": "cancelled", "surface": surface}
                elif row["kind"] == "clarify" and response.get("action") == "submit":
                    # The rich renderer uses Ask-style answer objects; original clarify
                    # waiters require raw strings / JSON arrays / None, not that envelope.
                    import json
                    answers = response.get("payload", {}).get("answers", {})
                    converted = {}
                    valid = isinstance(answers, dict)
                    if valid:
                        for qid, answer in answers.items():
                            if not isinstance(answer, dict):
                                valid = False
                                break
                            value = None if answer.get("deferred") else answer.get("response")
                            value = _fold_note(value, answer.get("notes"))
                            if isinstance(value, list) and all(isinstance(v, str) for v in value):
                                value = json.dumps(value, ensure_ascii=False)
                            if value is not None and not isinstance(value, str):
                                valid = False
                                break
                            converted[qid] = value
                    if not valid:
                        self.settle(handle, "cancelled")
                        continue
                    response = {"answers": converted, "outcome": "submitted", "surface": surface}
                elif row["kind"] == "ask" and response.get("action") == "submit":
                    response = {"payload": response["payload"], "surface": surface}
                if binding.resolve(response):
                    applied += 1
                    if not binding.deferred_ack:
                        self.settle(handle, "cancelled" if cancelled else "submitted", response)
                else:
                    self.settle(handle, "cancelled")
        return applied
