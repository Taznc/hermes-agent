"""Which process and which code wrote a turn log line (fork-owned, T1).

The gateway and every Desktop-SSH ``hermes serve --isolated`` backend write the same
``agent.log``. A serve backend keeps the release it started on (hermes-deploy never
restarts it), so its "tui prompt accepted" lines looked exactly like the gateway's.
On 2026-12-12 one ran 4+ days on 7a16310ed536 and nothing in the log showed it.

:func:`install` adds a filter to the tui_gateway server logger. The filter appends
``pid=<pid> release=<name>`` to that one record and changes no upstream line. It runs
from the ``gateway-fork-methods`` anchor (``hermes_fork.gateway.registry``) whenever
``tui_gateway.server`` is imported, so it covers the gateway and serve alike.
"""

from __future__ import annotations

import functools
import logging
import os
import re
from pathlib import Path

ACCEPTED_PREFIX = "tui prompt accepted:"
_RELEASE_NAME = re.compile(r"^[0-9a-f]{12}$")
_CODE_ROOT = Path(__file__).resolve().parent.parent


@functools.lru_cache(maxsize=4)
def code_release(root: Path = _CODE_ROOT) -> str:
    """The hermes-deploy release (``~/.hermes-releases/<sha12>``) this code runs from, else
    the checkout's HEAD sha (12 chars), else ``unknown``. Cached: a release tree never
    changes, and a checkout's loaded code does not follow later pulls either. Reads files
    only, no imports: it runs inside a logging call on a turn thread."""
    if _RELEASE_NAME.match(root.name):
        return root.name
    try:
        git = root / ".git"
        if git.is_file():  # a worktree: "gitdir: <path>"
            git = (root / git.read_text(encoding="utf-8").split(":", 1)[1].strip()).resolve()
        common = git
        if (git / "commondir").is_file():
            common = (git / (git / "commondir").read_text(encoding="utf-8").strip()).resolve()
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head[4:].strip()
            loose = next((base / ref for base in (git, common) if (base / ref).is_file()), None)
            if loose is not None:
                head = loose.read_text(encoding="utf-8").strip()
            else:
                packed = (common / "packed-refs").read_text(encoding="utf-8").splitlines()
                head = next(line.split()[0] for line in packed if line.endswith(" " + ref))
    except (OSError, IndexError, StopIteration):
        return "unknown"
    return head[:12] if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head) else "unknown"


def process_identity() -> str:
    """``pid=<pid> release=<name>``: tells gateway turns from serve-backend turns in agent.log."""
    return f"pid={os.getpid()} release={code_release()}"


class TurnLogIdentityFilter(logging.Filter):
    """Append :func:`process_identity` to the ``tui prompt accepted`` record only."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if (isinstance(record.msg, str) and record.msg.startswith(ACCEPTED_PREFIX)
                    and isinstance(record.args, tuple) and not getattr(record, "hermes_identity", None)):
                record.hermes_identity = process_identity()
                record.msg += " %s"
                record.args = (*record.args, record.hermes_identity)
        except Exception:  # a log garnish must never drop or break the record
            pass
        return True


def install(server=None) -> None:
    """Idempotently attach the filter to the logger the accepted line is written to."""
    name = getattr(getattr(server, "logger", None), "name", None) or "tui_gateway.server"
    target = logging.getLogger(name)
    if not any(isinstance(f, TurnLogIdentityFilter) for f in target.filters):
        target.addFilter(TurnLogIdentityFilter())
