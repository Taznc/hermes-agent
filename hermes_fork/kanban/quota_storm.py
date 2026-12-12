"""Quota storms: fast-fail unattended Kanban workers on a long reset, hold the account until it reopens.

Tier T1 (see FORK.md); card t_c03b3fd3, findings t_f2a7b140 (fixes A2 + A3). Upstream's own
answer for the respawn half, PR #127634 (per-card hold via a ``-q`` exit trailer), was closed
unmerged; issue #127495 is open. Retire this module when upstream ships an equivalent.

The incident (2026-11-08): Anthropic (31.5 h reset) and Codex were both exhausted. 27 worker runs
made zero API calls. Each one slept 3 x 600 s (``RETRY_AFTER_CAP_S``) on a wall that would not
lift for a day, exited 75, and was respawned after the flat 300 s rate-limit cooldown. That loop
burned ~21 worker-hours over ~5 h.

A2, :func:`unattended_quota_wall_ends_turn` (anchor ``quota-storm-fast-fail`` in
``agent/turn_api_error.py::settle_unrecovered_error``, beside the attended free-tier check). It
returns True, so the caller ends the retry cycle now, only when ALL of these hold:

* this is a Kanban worker (``kanban_task_id()``) and nobody watches the turn (``is_attended``);
* every reset the provider declared (``Retry-After`` and the error's ``reset_at``) is longer than
  ``RETRY_AFTER_CAP_S``. A short hint keeps the ordinary wait-and-retry;
* credential rotation cannot help (the same predicate the eager fallback uses);
* no pending fallback entry is usable: each one was marked unavailable, is unentitled, or its
  credential pool is in a cooldown longer than the retry cap (``_candidate_pool_exhausted``);
* ``fallback.min_switch_reset_seconds`` does not ask to ride out this reset. The operator opted to
  wait rather than switch, so the wait stays.

The caller then reaches the existing max-retries exit. The fallback walk still runs there; if
nothing activates, the turn result is ``rate_limit`` and the worker exits 75. Attended sessions
never reach any of this.

A3, the account hold. On a fast-fail, the worker records a hold on its own board (the
``HERMES_KANBAN_DB`` the dispatcher bound for this attempt). The record has two parts:

* a row in ``kanban_provider_backoff``, the table 4dfe0364c created and left empty once
  ab0d0451b53's writer was removed. The ``provider`` column holds the account key
  ``<provider>@<profile>``, so every card on that profile and provider holds together;
* a run-scoped ``quota_hold`` event carrying the structured ``reset_at``, so the card's history
  shows why the next spawn waits.

``reset_at`` is the earliest moment any route this worker could start on reopens. That is the
failing provider's own reset, or a fallback whose credential pool cools down sooner (on 11-08,
Codex reopened ~4.5 h before Anthropic's 31.5 h). The hold lasts ``max(300 s, reset_at - now)``,
capped at 12 h.

:func:`hold_reason` enforces it. ``preclaim_guards.release`` calls it inside the existing
``pr-requeue-recovery`` anchor, right after ``check_respawn_guard``, so the respawn guard gains
no upstream line. A card whose assignee matches a live hold is not claimed. The exception is a
card that pins a different provider (``model_override`` + ``provider_override``), which is the
operator's way out of an exhausted account.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import time
from datetime import UTC, datetime
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: Floor of a hold: the upstream flat rate-limit cooldown (``DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS``).
HOLD_FLOOR_SECONDS = 300
#: Ceiling of a hold: a reset further out than this is re-probed after 12 h.
HOLD_CAP_SECONDS = 12 * 3600
REASON = "provider_quota_hold"
EVENT_KIND = "quota_hold"

# Same schema as the tables 4dfe0364c created on every board, so an existing board is reused as is.
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS kanban_provider_backoff (\n"
    "    provider    TEXT PRIMARY KEY,\n"
    "    until       INTEGER NOT NULL,\n"
    "    reason      TEXT NOT NULL,\n"
    "    task_id     TEXT NOT NULL,\n"
    "    created_at  INTEGER NOT NULL\n"
    ")"
)


# --- A2: worker side ---------------------------------------------------------------------------

def _declared_reset_delay(api_error: Any, error_context: Any) -> Optional[float]:
    """Shortest wait the provider declared (``Retry-After``, ``reset_at``), or None when it declared none."""
    from agent.credential_pool import _parse_absolute_timestamp
    from agent.retry_utils import provider_retry_after_seconds

    hints = []
    retry_after = provider_retry_after_seconds(api_error)
    if retry_after is not None:
        hints.append(float(retry_after))
    if not isinstance(error_context, dict):
        from agent.agent_runtime_helpers import extract_api_error_context
        error_context = extract_api_error_context(api_error)
    reset_epoch = _parse_absolute_timestamp(error_context.get("reset_at"))
    if reset_epoch is not None:
        hints.append(reset_epoch - time.time())
    hints = [h for h in hints if math.isfinite(h)]
    return min(hints) if hints else None


def _usable_fallback_pending(agent: Any) -> bool:
    """True when a not-yet-tried fallback entry could still take the turn."""
    from agent.chat_completion_helpers import _candidate_pool_exhausted, _fallback_entry_key
    from agent.fallback_cooldown import _is_entitlement_rejected

    chain = getattr(agent, "_fallback_chain", None) or []
    unavailable = getattr(agent, "_unavailable_fallback_keys", None) or set()
    for fb in chain[getattr(agent, "_fallback_index", 0):]:
        provider = str(fb.get("provider") or "").strip().lower()
        model = str(fb.get("model") or "").strip()
        if not provider or not model or _fallback_entry_key(fb) in unavailable:
            continue
        if _is_entitlement_rejected(agent, provider, model) or _candidate_pool_exhausted(agent, provider, model):
            continue
        return True
    return False


def _operator_waits_out(delay: float) -> bool:
    """``fallback.min_switch_reset_seconds``: the operator asked to wait out a reset shorter than N s."""
    try:
        from hermes_cli.config import load_config
        threshold = float(((load_config() or {}).get("fallback") or {}).get("min_switch_reset_seconds") or 0)
    except Exception:  # advisory, like fallback_cooldown.switch_deferred_by_reset: unreadable = off
        logger.debug("quota storm: fallback.min_switch_reset_seconds unreadable", exc_info=True)
        return False
    return threshold > 0 and delay < threshold


def unattended_quota_wall_ends_turn(agent: Any, api_error: Any, error_context: Any = None) -> bool:
    """A2: True when an unattended Kanban worker should stop retrying a rate limit now (see module doc)."""
    from agent.kanban_turn_recovery import kanban_task_id
    from agent.retry_utils import RETRY_AFTER_CAP_S
    from agent.session_source import is_attended

    if kanban_task_id() is None or is_attended(agent):
        return False
    delay = _declared_reset_delay(api_error, error_context)
    if delay is None or delay <= RETRY_AFTER_CAP_S:
        return False
    from run_agent import _pool_may_recover_from_rate_limit
    if _pool_may_recover_from_rate_limit(getattr(agent, "_credential_pool", None)):
        return False
    if _usable_fallback_pending(agent) or _operator_waits_out(delay):
        return False
    reset_at = _earliest_route_reset(agent, time.time() + delay)
    logger.warning(
        "%sQuota wall: provider resets in %.0f s (> %.0f s retry cap) and no fallback is usable — "
        "ending this unattended Kanban attempt now (next route reopens at %s)",
        getattr(agent, "log_prefix", ""), delay, RETRY_AFTER_CAP_S, _iso(reset_at),
    )
    try:
        record_hold(_primary_provider(agent), reset_at)
    except Exception:  # the fast exit must not depend on the board write
        logger.exception("quota storm: could not record the account hold")
    return True


def _primary_provider(agent: Any) -> str:
    runtime = getattr(agent, "_primary_runtime", None) or {}
    return str(runtime.get("provider") or getattr(agent, "provider", "") or "").strip().lower()


def _earliest_route_reset(agent: Any, failing_reset: float) -> float:
    """Earliest moment the failing route, the primary or any fallback route reopens.

    Routes whose credential pool is unknown, or empty, or only holds dead entries add nothing."""
    from agent.credential_pool import load_pool

    current = str(getattr(agent, "provider", "") or "").strip().lower()
    runtime = getattr(agent, "_primary_runtime", None) or {}
    routes = [(runtime.get("provider"), runtime.get("model"))]
    routes += [(fb.get("provider"), fb.get("model")) for fb in getattr(agent, "_fallback_chain", None) or []]
    times = [failing_reset]
    for provider, model in routes:
        provider, model = str(provider or "").strip().lower(), str(model or "").strip() or None
        if not provider or provider == current:
            continue
        try:
            pool = load_pool(provider)
            if pool is None or not pool.has_credentials():
                continue
            until = time.time() if pool.has_available(model=model) else pool.next_available_at(model=model)
        except Exception:  # an unreadable pool tells nothing about when the route reopens
            logger.debug("quota storm: %s pool unreadable", provider, exc_info=True)
            continue
        if until is not None and math.isfinite(until):
            times.append(float(until))
    return min(times)


# --- A3: hold storage ---------------------------------------------------------------------------

def account_key(provider: str, profile: str) -> str:
    return f"{provider}@{profile}"


def _split_key(key: str) -> tuple[str, str]:
    provider, _, profile = str(key).rpartition("@")
    return provider, profile


def hold_until(reset_at: float, now: float) -> int:
    """``now + max(300, reset_at - now)``, capped at ``now + 12 h``."""
    return int(now + min(max(HOLD_FLOOR_SECONDS, math.ceil(reset_at - now)), HOLD_CAP_SECONDS))


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(int(epoch), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def record_hold(provider: str, reset_at: float, *, now: Optional[float] = None) -> Optional[int]:
    """Write the account hold for this worker's own card and board; the hold's ``until``, or None.

    The board, card and run come from the attempt the dispatcher bound (``HERMES_KANBAN_DB`` /
    ``_TASK`` / ``_RUN_ID``); the profile is the card's assignee. The latest report wins: it
    carries the newest view of every route's pool."""
    from agent.kanban_turn_recovery import kanban_task_id
    from hermes_cli import kanban_db as kb
    from hermes_cli.kanban_db_connect import connect_closing

    task_id = kanban_task_id()
    if not task_id or not provider:
        return None
    now = time.time() if now is None else now
    until = hold_until(reset_at, now)
    run_raw = (os.environ.get("HERMES_KANBAN_RUN_ID") or "").strip()
    run_id = int(run_raw) if run_raw.isdigit() else None
    with connect_closing() as conn, kb.write_txn(conn):
        row = conn.execute("SELECT assignee FROM tasks WHERE id = ?", (task_id,)).fetchone()
        profile = (row["assignee"] if row else None) or ""
        if not profile:
            return None
        detail = {"provider": provider, "profile": profile, "reset_at": int(reset_at),
                  "until": until, "run_id": run_id}
        conn.execute(_SCHEMA)
        conn.execute(
            "INSERT INTO kanban_provider_backoff (provider, until, reason, task_id, created_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(provider) DO UPDATE SET until = excluded.until, "
            "reason = excluded.reason, task_id = excluded.task_id, created_at = excluded.created_at",
            (account_key(provider, profile), until, json.dumps(detail, sort_keys=True), task_id, int(now)),
        )
        kb._append_event(conn, task_id, EVENT_KIND, detail, run_id=run_id)
    return until


# --- A3: dispatcher side ------------------------------------------------------------------------

def _task_provider(conn: sqlite3.Connection, task_id: str, assignee: str) -> Optional[str]:
    """Provider the card's worker starts on; None when it cannot be told (treated as a match)."""
    task = conn.execute(
        "SELECT model_override, provider_override FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if task is not None and task["model_override"] and task["provider_override"]:
        return str(task["provider_override"]).strip().lower() or None
    try:
        from hermes_cli.config import load_config_readonly
        from hermes_cli.kanban_db_dispatch import _worker_profile_scope
        from hermes_cli.profiles import get_profile_dir
        with _worker_profile_scope(str(get_profile_dir(assignee))):
            model_cfg = load_config_readonly().get("model") or {}
    except Exception:  # unknown provider = the hold applies (fail closed; the hold is time-bounded)
        logger.debug("quota storm: provider of %s's profile unresolved", assignee, exc_info=True)
        return None
    provider = str(model_cfg.get("provider") or "").strip().lower() if isinstance(model_cfg, dict) else ""
    return None if provider in ("", "auto") else provider


def hold_reason(conn: sqlite3.Connection, row: Any, *, now: Optional[float] = None) -> Optional[str]:
    """Guard reason while the card's account is held, else None. Read-only; a board without the
    table has no holds."""
    assignee = row["assignee"]
    if not assignee:
        return None
    now = time.time() if now is None else now
    try:
        live = conn.execute(
            "SELECT provider, until FROM kanban_provider_backoff WHERE until > ? ORDER BY until DESC",
            (int(now),)).fetchall()
    except sqlite3.OperationalError:
        return None
    holds = [(provider, until) for provider, profile, until in
             ((*_split_key(key), until) for key, until in live) if profile == assignee]
    if not holds:
        return None
    task_provider = _task_provider(conn, row["id"], assignee)
    for provider, until in holds:
        if task_provider in (None, provider):
            return f"{REASON}: {account_key(provider, assignee)} until {_iso(until)}"
    return None
