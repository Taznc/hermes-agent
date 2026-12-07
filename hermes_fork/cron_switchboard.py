"""Cron ``deliver: switchboard`` (T1): a job's output becomes one Switchboard alert.

Anchored from ``cron/scheduler_delivery.py`` (``cron-switchboard``, top of ``_deliver_result``)
and ``cron/scheduler_preflight.py`` (``cron-switchboard-preflight``); ``cron/__init__.py``
(``cron-switchboard-eager``) imports it with the package so the delivery tail stays on one code
generation. The token may stand alone
or sit in a comma list (``switchboard,telegram:123``); the other targets are delivered by the
upstream lanes unchanged. The alert goes into this profile's switchboard-alerts store, which the
hub polls: title = job name, body = the (redacted) output bounded to the store's 8000 characters,
level ``info`` for results and ``failed`` for failure notices, topic ``cron/<job-slug>``.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
import re
import uuid

# Module level, not lazy: cron/__init__.py (anchor ``cron-switchboard-eager``) loads this module so
# the delivery tail imports nothing new after a job body (tests/cron/test_completion_tail_imports.py).
from hermes_fork import switchboard_alerts

log = logging.getLogger(__name__)

TOKEN = "switchboard"
NOT_HANDLED = object()
_SLUG_MAX = 64 - len("cron/")
_LEDGER_KEEP = 500
_TRUNCATED = "\n\n… (truncated; full output: `hermes cron runs {job_id}`)"


def is_token(part) -> bool:
    return isinstance(part, str) and part.strip().lower() == TOKEN


def _split(value):
    from cron.scheduler_delivery import _normalize_deliver_value
    parts = [p.strip() for p in _normalize_deliver_value(value).split(",") if p.strip()]
    return [p for p in parts if not is_token(p)], any(is_token(p) for p in parts)


def topic_for(job) -> str:
    """``cron/<slug>`` from the job name (else id), matching the hub's topic pattern."""
    raw = str(job.get("name") or job.get("id") or "job").lower()
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-_")[:_SLUG_MAX].strip("-_")
    if not slug:
        slug = re.sub(r"[^a-z0-9]", "", str(job.get("id") or "").lower())[:_SLUG_MAX] or "job"
    return f"cron/{slug}"


def alert_body(job, content, limit=8000) -> str:
    from cron.scheduler_delivery import _redact_cron_payload
    body = _redact_cron_payload(str(content or "").strip(), "switchboard alert") or "(no output)"
    if len(body) <= limit:
        return body
    tail = _TRUNCATED.format(job_id=job.get("id", ""))
    return body[: max(0, limit - len(tail))].rstrip() + tail


@contextlib.contextmanager
def _ledger():
    """Run keys already alerted (bounded), so a re-delivered run (durable queue retry after another
    target failed) never writes a second alert. Same idempotency rule as room delivery."""
    from hermes_constants import get_hermes_home
    d = get_hermes_home() / "cron"
    d.mkdir(parents=True, exist_ok=True)
    path = d / "switchboard-delivered.json"
    fd = os.open(d / ".switchboard-delivered.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            keys = json.loads(path.read_text())
            keys = keys if isinstance(keys, list) else []
        except (OSError, ValueError):
            keys = []
        before = list(keys)
        yield keys
        if keys != before:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(keys[-_LEDGER_KEEP:]))
            os.replace(tmp, path)
    finally:
        os.close(fd)


def deliver(job, content, *, for_failure=False):
    """Write the alert once per run (and lane); ``None`` on success, else an error string."""
    run = str(job.get("execution_id") or job.setdefault("_switchboard_run_key", uuid.uuid4().hex))
    key = f"{job.get('id', '')}:{run}:{'failure' if for_failure else 'result'}"
    try:
        with _ledger() as keys:
            if key in keys:
                log.info("Job '%s': already alerted Switchboard for this run", job.get("id"))
                return None
            _write(switchboard_alerts, job, content, for_failure)
            keys.append(key)
    except Exception as exc:
        msg = f"delivery to switchboard failed: {exc}"
        log.error("Job '%s': %s", job.get("id"), msg)
        return msg
    from cron.scheduler_delivery import _cron_display_name
    log.info("Job '%s': delivered to switchboard (topic %s)", job.get("id"),
             topic_for({**job, "name": str(_cron_display_name(job) or "")}))
    return None


def _write(switchboard_alerts, job, content, for_failure):
    # The job name is user-controlled config: redact it like every other outward cron lane
    # (``_cron_display_name``), and derive the topic from the redacted name too.
    from cron.scheduler_delivery import _cron_display_name
    name = str(_cron_display_name(job) or "Cron job")
    switchboard_alerts.write_alert(
        name, alert_body(job, content, switchboard_alerts.BODY_MAX),
        "failed" if for_failure else "info", topic=topic_for({**job, "name": name}))


def intercept(job, content, adapters, loop, for_failure, deliver_result):
    """``_deliver_result`` prologue. ``NOT_HANDLED`` unless the routed lane names ``switchboard``;
    then the alert is written and any remaining targets go through ``deliver_result`` with the
    token removed for the duration of that call (the job dict is restored afterwards)."""
    from cron.scheduler_delivery import _delivery_lane_value
    lane = _delivery_lane_value(job, for_failure=for_failure)
    rest, named = _split(lane)
    if not named:
        return NOT_HANDLED
    errors = [e for e in (deliver(job, content, for_failure=for_failure),) if e]
    if rest:
        failure = job.get("failure_deliver")
        key = "failure_deliver" if for_failure and failure is not None and str(failure).strip() else "deliver"
        saved = job[key]
        job[key] = ",".join(rest)
        try:
            other = deliver_result(job, content, adapters=adapters, loop=loop, for_failure=for_failure)
        finally:
            job[key] = saved
        if other:
            errors.append(other)
    return "; ".join(errors) or None
