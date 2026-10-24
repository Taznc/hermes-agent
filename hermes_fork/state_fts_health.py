"""FTS index health for state.db: hybrid v2/v3 realign, orphan postings, FTS-scoped read errors (tier T1).

Incident 2026-10-24 (card t_c3a9fe24). The default profile's ``messages_fts`` read the v3
``messages_fts_src`` view, but its insert/delete/update triggers were still the v2 bodies
that consult ``state_meta.fts_tool_full_content_high_water``. For a long tool row at or
below that marker, the v2 'delete' sent the FULL content while the index held the view's
8192-char prefix. FTS5 then removed the ``_docsize`` row but left postings behind
("orphan postings"). Any ``ORDER BY rank`` (bm25 -> xColumnSize -> docsize) over a match
set that holds an orphan raises bare ``SQLITE_CORRUPT`` (11, not ``SQLITE_CORRUPT_VTAB``).
The code-first classifier read that as structural damage and latched the whole store.

Each helper is called from exactly one FORK ANCHOR:

* ``fts-hybrid-trigger-realign`` (``hermes_state_schema._fts_index_is_misaligned_source``):
  :func:`base_triggers_drifted` makes the existing v2->v3 realign (``do_align``: drop the
  base triggers, recreate them from ``FTS_SQL``, one admitted 'rebuild', drop the retired
  marker) also run for a view-sourced index whose triggers or marker are out of date.
* ``fts-orphan-postings-probe`` (``hermes_state_repair._db_opens_cleanly``):
  :func:`orphan_postings_reason` reports index rowids that have no ``_docsize`` row. FTS5
  'integrity-check' does not catch this, so ``doctor`` / repair now see it and their
  'rebuild' strategy repairs it.
* ``fts-read-corruption-scope`` (``SessionDB._read_all``): :func:`scope_fts_read`. When a
  MATCH read over an FTS index raises bare ``SQLITE_CORRUPT``, the same MATCH is re-run
  against the FTS table ALONE (rowid + rank, so only the index, its ``_docsize`` and its
  config are read). If that reproduces the corruption, the error is re-raised as
  :class:`FtsScopedReadCorruptionError` (code ``SQLITE_CORRUPT_VTAB``). The existing
  FTS-scoped machinery then applies unchanged: no store-wide latch, ``_enter_fts_fail_open``,
  LIKE fallback. If the FTS-only read succeeds, the canonical side of the join is at fault
  and the original error propagates and latches as before. The classifier itself is not
  loosened, and canonical writes are never re-scoped.
* ``fts-read-only-fail-open`` (``SessionFtsMixin._enter_fts_fail_open``):
  :func:`read_only_fail_open`. A read-only handle (the web search route) cannot write the
  stale breadcrumb or drop triggers, so it detaches FTS for this handle only and searches
  fall back to LIKE, instead of a 500.

Retirement: upstream PR NousResearch/hermes-agent#138518 detects the marker-referencing
triggers in ``_fts_index_is_misaligned_source``. When it merges, drop the
``fts-hybrid-trigger-realign`` anchor (keep the others: upstream has no orphan probe or
read-scope classification).
"""

from __future__ import annotations

import logging
import re
import sqlite3
from functools import lru_cache
from typing import Any, Callable, Optional, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

SQLITE_CORRUPT = getattr(sqlite3, "SQLITE_CORRUPT", 11)
SQLITE_CORRUPT_VTAB = getattr(sqlite3, "SQLITE_CORRUPT_VTAB", 267)

RETIRED_TOOL_HIGH_WATER_KEY = "fts_tool_full_content_high_water"
_BASE_TRIGGER_NAMES = ("messages_fts_insert", "messages_fts_delete", "messages_fts_update")
_FTS_INDEX_TABLES = ("messages_fts", "messages_fts_trigram", "messages_fts_cjk")
_ORPHAN_VOCAB = "temp.hermes_fork_fts_orphan_vocab"

# ``<fts table> MATCH ?``, as ``_fts_match_sql`` emits it: the first bound parameter is the
# MATCH expression. Anything else (no MATCH, a literal MATCH) is not re-scoped.
_FTS_MATCH_RE = re.compile(r"\b(messages_fts(?:_trigram|_cjk)?)\s+MATCH\s+\?", re.IGNORECASE)


def _norm(sql: Optional[str]) -> str:
    return " ".join((sql or "").split())


@lru_cache(maxsize=1)
def _expected_base_triggers() -> dict[str, str]:
    """Stored form (``IF NOT EXISTS`` and ``;`` dropped, whitespace collapsed) of each base
    trigger ``FTS_SQL`` creates, parsed the way ``_execute_ddl_skipping_settled_triggers`` does."""
    from hermes_state_common import FTS_SQL

    expected: dict[str, str] = {}
    statement = ""
    for line in FTS_SQL.splitlines():
        if not statement.strip() and (not line.strip() or line.lstrip().startswith("--")):
            continue  # comment lines before a statement are not part of the stored SQL
        statement += line + "\n"
        if not sqlite3.complete_statement(statement):
            continue
        current, statement = statement.strip(), ""
        if current.upper().startswith("CREATE TRIGGER IF NOT EXISTS "):
            desired = current.replace("IF NOT EXISTS ", "", 1).rstrip(";")
            expected[desired.split(None, 3)[2]] = _norm(desired)
    return expected


def base_triggers_drifted(cursor: sqlite3.Cursor) -> bool:
    """A view-sourced ``messages_fts`` whose base triggers are not the ones ``FTS_SQL`` creates,
    or whose retired ``fts_tool_full_content_high_water`` marker is still present.

    ``CREATE TRIGGER IF NOT EXISTS`` never replaces an existing body, so a v2 trigger set that
    survived the v3 realign stays forever and keeps writing a projection the index does not
    hold. Only the triggers that exist are compared: a missing one is the missing-trigger repair
    path's job. Whitespace-only differences are not drift. SELECT-only, so a settled store never
    takes the write lock here.

    A store with no messages is never reported. It has no postings to orphan, and the upstream
    empty-store branch of ``_migrate_misaligned_fts_source`` runs ``executescript`` inside
    ``SAVEPOINT fts_align_empty``, which Python's legacy transaction control COMMITs (the RELEASE
    then raises "no such savepoint" and the open fails). The first writable open after a message
    exists realigns through the admitted-rebuild branch instead."""
    row = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'messages_fts'"
    ).fetchone()
    if row is None or "messages_fts_src" not in (row[0] or ""):
        return False
    if cursor.execute("SELECT 1 FROM messages LIMIT 1").fetchone() is None:
        return False
    if cursor.execute("SELECT 1 FROM state_meta WHERE key = ? LIMIT 1", (RETIRED_TOOL_HIGH_WATER_KEY,)).fetchone():
        return True
    expected = _expected_base_triggers()
    placeholders = ",".join("?" for _ in _BASE_TRIGGER_NAMES)
    stored = cursor.execute(
        f"SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND name IN ({placeholders})",
        _BASE_TRIGGER_NAMES,
    ).fetchall()
    return any(_norm(sql) != expected.get(name) for name, sql in stored)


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


class FtsScopedReadCorruptionError(sqlite3.DatabaseError):
    """Bare ``SQLITE_CORRUPT`` from a MATCH read that an FTS-only read of the same MATCH reproduces.

    Carries ``sqlite_errorcode = SQLITE_CORRUPT_VTAB`` so every code-first consumer
    (``is_fts_scoped_corruption_error``, ``classify_persistence_error``, the storage latch)
    treats it as index damage. The original error is ``__cause__``."""

    def __init__(self, table: str, original: sqlite3.DatabaseError):
        super().__init__(f"{original} (FTS-scoped: an FTS-only read of {table} reproduces it)")
        self.sqlite_errorcode = SQLITE_CORRUPT_VTAB
        self.sqlite_errorname = "SQLITE_CORRUPT_VTAB"
        self.fts_table = table


def _fts_only_read_fails(conn: sqlite3.Connection, table: str, match: Any) -> bool:
    try:
        conn.execute(f"SELECT rowid, rank FROM {table} WHERE {table} MATCH ? ORDER BY rank", (match,)).fetchall()
    except sqlite3.OperationalError:
        return False  # syntax/tokenizer: says nothing about where the corruption lives
    except sqlite3.DatabaseError:
        return True
    return False


@lru_cache(maxsize=512)
def _matched_fts_table(sql: str) -> Optional[str]:
    found = _FTS_MATCH_RE.search(sql)
    return found.group(1).lower() if found else None


def scope_fts_read(sql: str, params: Any, fn: Callable[[sqlite3.Connection], T]) -> Callable[[sqlite3.Connection], T]:
    """Wrap a read so bare ``SQLITE_CORRUPT`` that the FTS index alone reproduces is re-raised as
    :class:`FtsScopedReadCorruptionError`. Statements without ``<fts table> MATCH ?`` pass through."""
    table = _matched_fts_table(sql) if isinstance(sql, str) else None
    if table is None:
        return fn
    try:
        match = params[0]
    except (TypeError, IndexError, KeyError):
        return fn

    def scoped(conn: sqlite3.Connection) -> T:
        try:
            return fn(conn)
        except sqlite3.OperationalError:
            raise
        except sqlite3.DatabaseError as exc:
            if getattr(exc, "sqlite_errorcode", None) != SQLITE_CORRUPT or not _fts_only_read_fails(conn, table, match):
                raise
            logger.warning("state.db %s MATCH read hit FTS-index-only corruption (%s); canonical rows not implicated",
                           table, exc)
            raise FtsScopedReadCorruptionError(table, exc) from exc

    return scoped


def read_only_fail_open(db: Any, exc: BaseException) -> bool:
    """Detach FTS on a read-only handle without writing: later searches on this handle use LIKE.

    The writable path persists ``fts_stale`` and drops the triggers so the next writable open
    rebuilds. A read-only handle cannot do that, and failing the search with a 500 helps no one."""
    db._fts_stale = True
    db._fts_enabled = db._trigram_available = db._fts_cjk_available = False
    logger.warning("state.db FTS index is corrupt (%s); read-only handle answers searches from canonical rows "
                   "(LIKE). A writable open or `hermes doctor --fix` rebuilds the index.", exc)
    return True


__all__ = [
    "RETIRED_TOOL_HIGH_WATER_KEY",
    "FtsScopedReadCorruptionError",
    "base_triggers_drifted",
    "orphan_postings",
    "orphan_postings_reason",
    "read_only_fail_open",
    "scope_fts_read",
]
