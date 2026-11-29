"""Owned-work archive admission on upstream's receipted session mutation (tier T1).

Upstream routes every session metadata edit -- the dashboard's sidebar PATCH, the gateway owner's
``session.mutate`` and the offline store -- through the SQLite authority's
``mutate_runtime_session`` (``persistence/sqlite/authority/_mutation.py``), which writes the
``archived`` column with ``_set_lineage_column_in_transaction`` and never reaches
``set_session_archived`` (the ``session-archive-storage-guard`` anchor). Without this hook an archive
from any of those transports would hide a session whose turn, subagents or processes are still
running.

Called from exactly one site: the ``session-archive-authority-guard`` FORK ANCHOR around the final
``holder._execute_write(write)`` of ``mutate_runtime_session``. Producer locks are taken BEFORE the
writer lock (``owned_work_scope``'s order). The check runs after upstream's write function in the
same transaction, i.e. after the receipt replay and the revision/generation fences: an exact retry of
a committed archive still replays its receipt, a stale edit still refuses with its own reason, and a
refusal rolls the whole edit (title, flags, receipt) back.

A refusal is an ``AuthorityRefusal('session_archive_blocked')``; transports forward a refusal's
reason unchanged.
"""

from __future__ import annotations

from contextlib import contextmanager


def _archives(payload) -> bool:
    return isinstance(payload, dict) and payload.get("archived") is True


def _replayed(result) -> bool:
    """``mutate_runtime_session``'s write returns ``(result, gone, replayed)``."""
    return isinstance(result, tuple) and len(result) == 3 and result[2] is True


@contextmanager
def archive_admission(holder, session_id, payload):
    """Yield the holder to commit through; admitted only when the edit archives."""
    if not _archives(payload):
        yield holder
        return
    from persistence.core.errors import AuthorityRefusal

    from . import SessionArchiveBlocked
    from .activity import owned_work_scope
    from .storage import AdmittedHolder

    with owned_work_scope(holder, session_id) as work:
        try:
            yield AdmittedHolder(holder, session_id, work, check_after=True, skip=_replayed)
        except SessionArchiveBlocked as exc:
            raise AuthorityRefusal(
                "session_archive_blocked", field="archived", detail=", ".join(exc.blockers)
            ) from exc
