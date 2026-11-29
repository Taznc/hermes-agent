"""The session-archive tests' store: a real storage handle on ``<home>/state.db``.

``ArchiveStore`` opens the profile store through ``persistence_assembly.open_persistence`` and names
the handful of storage-interface verbs the archive tests drive, so each test reads as the behaviour it
pins. ``handle`` is the ``Persistence`` the gateway and API transports receive; ``holder`` is the
SQLite ``StoreHolder`` the archive guard runs its checks on.
"""

from __future__ import annotations

from pathlib import Path

from persistence.conversation.sessions import NewSession
from persistence_assembly import open_persistence, profile_scope


class ArchiveStore:
    def __init__(self, home):
        self.home = Path(home)
        self.handle = open_persistence(profile_scope(home=self.home), eager=True)

    @property
    def holder(self):
        return self.handle.sessions._store.holder()

    @property
    def sessions(self):
        return self.handle.sessions

    @property
    def db_path(self):
        return Path(self.holder.db_path)

    def close(self):
        self.handle.close()

    # Sessions
    def create_session(self, session_id, source, **fields):
        return self.sessions.create(NewSession(session_id=session_id, source=source, **fields))

    def get_session(self, session_id):
        record = self.sessions.get(session_id)
        return None if record is None else record.as_session_row()

    def set_session_title(self, session_id, title):
        return self.sessions.set_title(session_id, title)

    def end_session(self, session_id, reason):
        self.sessions.end(session_id, reason)

    def reopen_session(self, session_id):
        self.sessions.reopen(session_id)

    def set_session_archived(self, session_id, archived, *, notify=True):
        """``sessions.set_archived``: the deliberate archive, admitted by ``session-archive-storage-guard``."""
        return self.sessions.set_archived(session_id, archived, notify=notify).changed

    def auto_archive_lineage(self, session_id):
        """The idle sweep's per-lineage write, admitted by ``session-archive-retention-guard``."""
        return self.handle.maintenance.auto_archive_lineage(session_id)

    def run_auto_archive(self, idle_days):
        from session_retention import run_auto_archive

        return run_auto_archive(self.handle, idle_days=idle_days, min_interval_hours=0)

    # Owned work
    def try_acquire_turn_lease(self, session_id, holder):
        return self.handle.coordination.try_acquire_turn_lease(session_id=session_id, holder=holder)

    def release_turn_lease(self, session_id, holder):
        self.handle.coordination.release_turn_lease(session_id=session_id, holder=holder)

    # Raw rows (test setup only)
    def write_sql(self, sql, params=()):
        self.holder._write_sql(sql, params)

    def read_one(self, sql, params=()):
        return self.holder._read_one(sql, params)

    # Receipted metadata edits (upstream's dashboard/gateway seam)
    def begin_epoch(self, instance_id="owner"):
        return self.handle.runtime.begin_epoch(instance_id=instance_id)

    def sidebar_patch(self, epoch, session_id, payload, request_id):
        from persistence.authority.runtime import parse_mutation

        return self.handle.runtime.mutate(
            epoch, principal_id="human", session_id=session_id, request_id=request_id,
            expected_revision=self.sessions.get(session_id).runtime_revision,
            command=parse_mutation("sidebar", payload), owner=None,
        ).result
