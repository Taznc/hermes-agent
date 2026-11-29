"""Place restart-safe Kanban worker scopes in a configured systemd slice (tier T1, see FORK.md).

Upstream wraps every managed Kanban worker in ``systemd-run --user --scope`` with a
per-scope ``MemoryMax`` (``tools.process_registry._systemd_scope_argv``). Without a
``--slice`` those scopes land in the user manager's ``app.slice``, so nothing bounds the
pool as a whole. The infra repo's Ansible role ``hermes`` (Taznc/hermes-dev-infrastructure)
ships ``~/.config/systemd/user/hermes-workers.slice`` with the aggregate
``MemoryHigh``/``MemoryMax`` ceilings; this module puts the worker scopes in it.

* ``kanban.worker_slice`` (default ``""``): the user slice unit name, e.g.
  ``hermes-workers.slice``. Empty / unset / invalid leaves the argv byte-identical.
* With a slice set, ``--slice=<name>`` and ``--property TimeoutStopSec=30s`` are inserted
  right after ``--user --scope``. The 30 s grace matches the role's
  ``hermes_workers_scope_timeout_stop_sec``: ``TimeoutStopSec=`` is a kill property
  (systemd.kill(5)) that a ``[Slice]`` section rejects, so the role leaves it to the
  launcher.
* Only an argv that starts ``systemd-run --user --scope`` is touched. In-process dispatch
  (no managed gateway) and any other launcher pass through unchanged. It never adds a
  second scope, and leaves an argv that already names a slice alone.

``tools/process_registry.py`` is deliberately not edited: terminal and cron share that
wrapper, and only Kanban workers belong in this slice.

Called from exactly one site: the ``worker-slice`` FORK ANCHOR in
``hermes_cli.kanban_db_dispatch._default_spawn``, right after ``_restart_safe_worker_argv``.
"""

from __future__ import annotations

import logging
import os
import re

logger = logging.getLogger(__name__)

DEFAULT_WORKER_SLICE = ""
# Ansible role ``hermes`` default ``hermes_workers_scope_timeout_stop_sec: 30``.
SCOPE_TIMEOUT_STOP_SEC = 30
# systemd unit-name charset; a slice name must also end in ``.slice``.
_SLICE_NAME = re.compile(r"[A-Za-z0-9:_.\-]+\.slice")


def place_in_slice(argv: list[str]) -> list[str]:
    """Return *argv* with its scope placed in ``kanban.worker_slice``; unchanged when unset."""
    return with_slice(argv, configured_slice())


def configured_slice() -> str:
    """``kanban.worker_slice`` read live, so a config edit applies on the next spawn."""
    try:
        from hermes_cli.config import load_config_readonly

        kanban = (load_config_readonly() or {}).get("kanban") or {}
    except Exception as exc:  # config errors must never block a spawn; the default is a no-op
        logger.debug("kanban.worker_slice unreadable (%s); workers stay in the default slice", exc)
        return DEFAULT_WORKER_SLICE
    value = kanban.get("worker_slice", DEFAULT_WORKER_SLICE) if isinstance(kanban, dict) else None
    return value.strip() if isinstance(value, str) else DEFAULT_WORKER_SLICE


def with_slice(argv: list[str], slice_name: str) -> list[str]:
    """Pure core of :func:`place_in_slice`."""
    if not slice_name or not _is_user_scope(argv):
        return argv
    if not _SLICE_NAME.fullmatch(slice_name):
        logger.warning("kanban.worker_slice %r is not a systemd slice unit name; ignoring it", slice_name)
        return argv
    options = argv[: argv.index("--")] if "--" in argv else argv
    if any(arg == "--slice" or arg.startswith("--slice=") for arg in options):
        return argv
    return [
        *argv[:3],
        f"--slice={slice_name}",
        "--property", f"TimeoutStopSec={SCOPE_TIMEOUT_STOP_SEC}s",
        *argv[3:],
    ]


def _is_user_scope(argv: list[str]) -> bool:
    return (
        len(argv) >= 3
        and os.path.basename(argv[0]) == "systemd-run"
        and argv[1:3] == ["--user", "--scope"]
    )
