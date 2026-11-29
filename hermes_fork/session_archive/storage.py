"""Owned-work admission for every write that archives a session (tier T1).

``AdmittedHolder`` is the one mechanism: a ``StoreHolder`` whose ``_execute_write`` runs the
owned-work check in the SAME write transaction as upstream's own write function, so upstream keeps
owning the lineage SQL, the provenance stamps and the post-commit ``on_session_delete`` event.

Anchors (each one call into this package):

* ``session-archive-storage-guard`` (``persistence/sqlite/conversation/_store/sessions.py``,
  ``set_session_archived``): :func:`admit_archive`, the deliberate archive every
  ``sessions.set_archived`` verb commits through.
* ``session-archive-retention-guard`` (``persistence/sqlite/housekeeping/maintenance.py``,
  ``auto_archive_lineage``): :func:`retention.skip_busy_archive`.
* ``session-archive-authority-guard`` (``persistence/sqlite/authority/_mutation.py``,
  ``mutate_runtime_session``): :func:`authority.archive_admission`.
"""

from . import assert_archivable
from .activity import owned_work_scope


class AdmittedHolder:
    """*holder* with owned-work admission inside each write it commits. ``check_after`` runs the check
    after upstream's write function instead of before it (same transaction, so a refusal still rolls the
    whole write back); ``skip(result)`` exempts a write result, e.g. a replayed receipt."""

    def __init__(self, holder, session_id, work, *, check_after=False, skip=None):
        self._holder, self._session_id, self._work = holder, session_id, work
        self._check_after, self._skip = check_after, skip

    def __getattr__(self, name):
        return getattr(self._holder, name)

    def _execute_write(self, fn, **kwargs):
        def admitted(conn):
            if not self._check_after:
                assert_archivable(self._holder, conn, self._session_id, self._work)
                return fn(conn)
            result = fn(conn)
            if self._skip is None or not self._skip(result):
                assert_archivable(self._holder, conn, self._session_id, self._work)
            return result

        return self._holder._execute_write(admitted, **kwargs)


def admit_archive(holder, session_id, archived, do):
    """Run upstream ``set_session_archived``'s transaction *do(conn)*; an archive first passes
    owned-work admission in that same transaction (raises :class:`SessionArchiveBlocked`)."""
    if not archived:
        return holder._execute_write(do)
    with owned_work_scope(holder, session_id) as work:
        return AdmittedHolder(holder, session_id, work)._execute_write(do)
