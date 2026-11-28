"""Read-only durable fallback using existing ownership and liveness authorities."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .activity import home_matches


def _async_blockers(conn, ids):
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='async_delegations'"
    ).fetchone():
        return []
    from tools.async_delegation import _owner_liveness

    alive = _owner_liveness()
    rows = conn.execute(
        "SELECT parent_session_id, origin_ui_session_id, origin_session, state, delivery_state, event_json, owner_pid, owner_started_at FROM async_delegations"
    ).fetchall()
    for row in rows:
        if (
            not {
                row["parent_session_id"],
                row["origin_ui_session_id"],
                row["origin_session"],
            }
            & ids
        ):
            continue
        if row["state"] in {"running", "finalizing"}:
            if alive is None or alive(row["owner_pid"], row["owner_started_at"]):
                return ["durable_async_delegation"]
        elif row["delivery_state"] in {"pending", "claimed"} and row["event_json"]:
            return ["pending_delegation_delivery"]
    return []


def _process_blockers(db, home, ids):
    path = home / "processes.json"
    if not path.is_file():
        return []
    from tools.process_registry import (
        _CHECKPOINT_FIELDS,
        ProcessRegistry,
        ProcessSession,
    )

    checkpoint = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(checkpoint, list) or any(
        not isinstance(row, dict) for row in checkpoint
    ):
        raise ValueError("Invalid process ownership checkpoint")
    probe = object.__new__(ProcessRegistry)
    for row in checkpoint:
        if not {row.get("parent_session_id"), row.get("session_key")} & ids:
            continue
        if not home_matches(row.get("profile_home") or home, db):
            continue
        values = {key: row[key] for key in _CHECKPOINT_FIELDS if key in row}
        values.setdefault("command", "")
        values.setdefault("profile_home", str(home))
        process = ProcessSession(id=row["session_id"], detached=True, **values)
        # Sandbox checkpoints cannot be host-probed: do not mistake an unrelated host PID
        # for the owned process or retire work whose sandbox liveness is unavailable.
        if (
            process.pid_scope != "host"
            or probe._detached_host_fate(process.pid, process.host_start_time)
            == "running"
        ):
            return ["checkpoint_background_process"]
    return []


def _scan_ticket(path):
    """One legacy mailbox ticket for the archive guard's directory scan, or None when it is unreadable or
    malformed: one bad ticket must not fail every archive check. Upstream deleted its own bulk-scan reader
    (``_scan_read``, e9f8551c239) with the mailbox helpers; this is the same tolerance, fork-owned."""
    from tools.bot_live_delivery import _read, _ticket_shape_error

    try:
        record = _read(path)
        return None if record is None or _ticket_shape_error(path, record) else record
    except (OSError, ValueError):  # ValueError: corrupt JSON and invalid UTF-8 alike
        return None


def _mailbox_blockers(home, ids):
    from tools.bot_live_delivery import _root

    root = _root(home)
    if not root.is_dir():
        return []
    for path in root.glob("*.json"):
        record = _scan_ticket(path)
        if (
            record
            and record.get("status") in {"queued", "claimed"}
            and record.get("session_id") in ids
        ):
            return ["pending_mailbox_delivery"]
    return []


def _admission_blockers(conn, ids):
    """Upstream's durable session FIFO (Bot Chat deliveries, queued prompts, automation, managed
    workers) replaced the mailbox as the place pending input waits; same states as
    ``hermes_state_mutation_guards.require_idle``."""
    present = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('session_admissions','worker_executions')")}
    marks = ",".join("?" * len(ids))
    if not ids:
        return []
    if "session_admissions" in present and conn.execute(
        f"SELECT 1 FROM session_admissions WHERE target_session_id IN ({marks}) "
        "AND status IN ('queued','started','unknown') LIMIT 1", tuple(ids)).fetchone():
        return ["pending_session_admission"]
    if "worker_executions" in present and conn.execute(
        f"SELECT 1 FROM worker_executions WHERE session_id IN ({marks}) "
        "AND status IN ('registered','running','unknown') LIMIT 1", tuple(ids)).fetchone():
        return ["managed_worker_execution"]
    return []


def blockers(db, ids, conn):
    home = Path(db.db_path).resolve().parent
    try:
        return (
            _async_blockers(conn, ids)
            + _admission_blockers(conn, ids)
            + _process_blockers(db, home, ids)
            + _mailbox_blockers(home, ids)
        )
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        # A broken owned-work store is NOT evidence that no work exists. Refusal is
        # non-destructive and exposes a stable reason instead of silently failing open.
        return ["owned_work_status_unavailable"]
