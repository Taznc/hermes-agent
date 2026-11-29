"""FTS orphan postings in state.db's health check (tier T1).

Incident 2026-10-24 (card t_c3a9fe24). A view-sourced ``messages_fts`` kept the v2 trigger bodies
that consult ``state_meta.fts_tool_full_content_high_water``. For a long tool row at or below that
marker, the v2 'delete' sent the FULL content while the index held the view's 8192-char prefix:
FTS5 removed the ``_docsize`` row but left postings behind ("orphan postings"). Any
``ORDER BY rank`` over a match set holding one raises bare ``SQLITE_CORRUPT``. FTS5's own
'integrity-check' does not catch this.

Upstream now realigns such a store on open (``_migrate_misaligned_fts_source`` also runs for the
retired marker), keeps ranked-read corruption index-scoped (``_attribute_ranked_corruption``) and
fails open on a read-only search handle (``_detach_fts_for_search``): the fork's three other FTS anchors were
retired onto those. Upstream's health check still cannot see orphan postings, so:

* ``fts-orphan-postings-probe`` (``persistence/sqlite/_state/repair.py`` ``_db_opens_cleanly``):
  :func:`orphan_postings_reason` reports index rowids that have no ``_docsize`` row, so ``doctor`` /
  repair see the damage and their 'rebuild' strategy repairs it.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

_FTS_INDEX_TABLES = ("messages_fts", "messages_fts_trigram", "messages_fts_cjk")
_ORPHAN_VOCAB = "temp.hermes_fork_fts_orphan_vocab"


def orphan_postings(conn: sqlite3.Connection, table: str, *, limit: Optional[int] = 1) -> Optional[list[int]]:
    """Index rowids of *table* that have no ``<table>_docsize`` row (up to *limit*; None = all).

    Returns None when the table cannot be inspected here (absent, tokenizer not loaded, an
    index without per-instance detail). Uses a TEMP ``fts5vocab`` table, so it also works on a
    read-only connection and never writes to the database file."""
    try:
        conn.execute(f"DROP TABLE IF EXISTS {_ORPHAN_VOCAB}")
        conn.execute(f"CREATE VIRTUAL TABLE {_ORPHAN_VOCAB} USING fts5vocab(main, {table}, instance)")
        try:
            sql = f"SELECT DISTINCT doc FROM {_ORPHAN_VOCAB} WHERE doc NOT IN (SELECT id FROM {table}_docsize)"
            if limit is not None:
                sql += f" LIMIT {int(limit)}"
            return [int(r[0]) for r in conn.execute(sql).fetchall()]
        finally:
            conn.execute(f"DROP TABLE IF EXISTS {_ORPHAN_VOCAB}")
    except sqlite3.OperationalError:
        return None


def orphan_postings_reason(conn: sqlite3.Connection) -> Optional[str]:
    """The FTS health-check failure for orphan postings, or None when every index is clean.

    A corruption-class error from the probe itself is reported too (it is the same damage)."""
    for table in _FTS_INDEX_TABLES:
        try:
            orphans = orphan_postings(conn, table)
        except sqlite3.DatabaseError as exc:
            return f"fts5 orphan-postings probe failed on {table}: {exc}"
        if orphans:
            return (f"fts5 orphan postings in {table}: indexed rowid {orphans[0]} has no {table}_docsize row "
                    "(ranked MATCH raises 'database disk image is malformed'; rebuild the index)")
    return None
