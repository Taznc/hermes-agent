"""Retention is best-effort: the idle sweep skips a session with owned work and goes on.

Wiring (anchor ``session-archive-retention-guard``): decorates the SQLite maintenance repository's
``auto_archive_lineage``, the one write ``session_retention.run_auto_archive`` archives each idle
lineage through. Upstream's body runs unchanged against an :class:`~.storage.AdmittedHolder`, so it
keeps owning the provenance-stamping SQL. A blocked session answers ``False`` (nothing written).

The sweep's ``archived`` count is upstream's (the candidates it tried), not the archives that
committed: counting commits would take a second anchor in ``session_retention``.
"""

from functools import wraps
from types import SimpleNamespace

from . import SessionArchiveBlocked
from .activity import owned_work_scope
from .storage import AdmittedHolder


def skip_busy_archive(fn):
    @wraps(fn)
    def wrapped(self, session_id):
        holder = self._store.holder()
        try:
            with owned_work_scope(holder, session_id) as work:
                admitted = AdmittedHolder(holder, session_id, work)
                return fn(SimpleNamespace(_store=SimpleNamespace(holder=lambda: admitted)), session_id)
        except SessionArchiveBlocked:
            return False

    return wrapped
