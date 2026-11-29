"""Authoritative, non-destructive archive refusal at the SQLite store's write boundary.

Every check runs on the SQLite backend's ``StoreHolder`` (``persistence/sqlite/_holder.py``): the
writer the store's own verbs commit through. Callers holding a storage-interface handle (a
``persistence_assembly.Persistence``, a repository) reach it with :func:`store_holder`.
"""

from __future__ import annotations

# Deliberate (user/CLI/API/transport) archive state clears the idle sweep's
# provenance stamp so upstream reopen never un-hides an intentional archive.
DELIBERATE_ARCHIVE_SET_SQL = ", auto_archived = 0"


class SessionArchiveBlocked(ValueError):
    """Owned work must finish or be explicitly controlled before archiving."""

    def __init__(self, blockers):
        self.blockers = sorted(set(blockers))
        super().__init__("Session has active owned work: " + ", ".join(self.blockers))


def store_holder(db):
    """The SQLite ``StoreHolder`` behind *db*: a holder passes through; a storage handle (``Persistence``,
    ``SQLiteStore``) answers its sessions repository's holder."""
    if hasattr(db, "_execute_write"):
        return db
    return db.sessions._store.holder()


def lineage_ids(conn, session_id):
    """The same compression-only fanout as the store's ``_set_lineage_column``."""
    rows = conn.execute(
        """WITH RECURSIVE ancestors(id) AS (
          SELECT ? UNION SELECT parent.id FROM ancestors a
          JOIN sessions child ON child.id=a.id
          JOIN sessions parent ON parent.id=child.parent_session_id
          WHERE parent.end_reason='compression'
        ), descendants(id) AS (
          SELECT id FROM ancestors UNION SELECT child.id FROM descendants d
          JOIN sessions parent ON parent.id=d.id
          JOIN sessions child ON child.parent_session_id=parent.id
          WHERE parent.end_reason='compression'
        ) SELECT id FROM descendants""",
        (session_id,),
    )
    return {row[0] for row in rows}


def durable_blockers(holder, conn, session_id):
    """Reuse transcript lease liveness without its destructive stale-row cleanup."""
    import time

    from persistence.sqlite.conversation._store.compression import _session_turn_lease_key_on_conn
    from persistence.sqlite.conversation._store.messages_sql import _stale_holder
    from persistence.sqlite.conversation._store.sessions import _collect_delegate_child_ids

    ids = lineage_ids(conn, session_id)
    ids.update(_collect_delegate_child_ids(conn, list(ids)))
    now = time.time()
    for sid in ids:
        key = _session_turn_lease_key_on_conn(holder, conn, sid)
        for table, column, value in (
            ("session_turn_leases", "conversation_id", key),
            ("compression_locks", "session_id", sid),
        ):
            row = conn.execute(
                f"SELECT holder, expires_at FROM {table} WHERE {column}=?", (value,)
            ).fetchone()
            if row is not None and not _stale_holder(row, now):
                return ["turn_or_compression"]
    return []


def blockers_on_conn(holder, conn, session_id, work):
    return sorted(
        set(durable_blockers(holder, conn, session_id) + work.blockers(conn, session_id))
    )


def assert_archivable(holder, conn, session_id, work):
    blockers = blockers_on_conn(holder, conn, session_id, work)
    if blockers:
        raise SessionArchiveBlocked(blockers)


def archive_blockers(db, session_id, aliases=()):
    """Read-only advisory discovery; writes ALWAYS re-evaluate under admission locks."""
    from .activity import owned_work_scope

    holder = store_holder(db)
    with owned_work_scope(holder, session_id, aliases) as work, holder._read_ctx() as conn:
        return blockers_on_conn(holder, conn, session_id, work)
