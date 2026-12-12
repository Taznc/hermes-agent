"""Cross-process lock over the kanban **board inventory** — the set of boards that exist.

Fork-owned (T1). Originally ``hermes_cli/kanban_db_inventory.py`` (5c367364b6c,
card t_b07ecb0c); the 2026-10-09 next->dev cutover dropped it because it lived in
upstream-named files, so it now lives here and reaches upstream only through
``board-inventory-lock`` FORK ANCHORs (t_65b42e3b). The public surface stays
``hermes_cli.kanban_db.board_inventory_lock`` / ``BoardInventoryLockTimeout``:
the infra ``kanban-worktree-gc`` job consumes exactly that and refuses to reap
any worktree when it is missing.

``hermes_cli.kanban_db`` serializes writes *within* one board with SQLite
(``BEGIN IMMEDIATE`` + WAL). Nothing serialized the set of boards itself, so a
fleet-wide reader that wants to enumerate every board and lock each one has no
way to stop a board from being created, archived, deleted or imported halfway
through its sweep — it would lock a board that no longer exists and miss one
that appeared a millisecond after ``list_boards()`` returned.

:func:`board_inventory_lock` is that missing seam. Every operation that adds,
removes or replaces a board-directory entry takes it (via :func:`inventory_locked`
wrappers installed by the anchors), so a reader holding it sees a frozen inventory:

* ``kanban_db_boards.write_board_metadata`` (creates ``board.json`` for an
  absent slug; also the existing-board edit path — one re-entrant primitive)
* ``kanban_db_boards.create_board`` (metadata + DB in ONE hold)
* ``kanban_db_boards.remove_board`` (archive and delete; existence check
  through rename/rmtree in one hold)
* ``kanban_transfer.import_board`` (the whole call: target-slug selection
  through placement, metadata and schema init — the narrower original hold
  would need edits inside the upstream function body)

Reads take nothing: ``list_boards()`` / ``read_board_metadata()`` stay
lock-free, so an unlocked reader is never blocked by an unrelated create.

**Lock ordering.** The inventory lock is strictly OUTERMOST: inventory lock ->
per-board SQLite locks (``_cross_process_init_lock``, ``BEGIN IMMEDIATE``).
No path may take a board DB lock and then reach for the inventory lock; the
consumer this exists for (the fleet safety reader) holds the inventory lock
around its per-board ``BEGIN IMMEDIATE`` holds, which is the same direction.

**Mechanism.** POSIX ``fcntl.flock`` / Windows ``msvcrt.locking`` on a single
file derived from the canonical profile-aware boards root, reusing the helpers
in :mod:`hermes_cli.kanban_db_connect`. Kernel-managed, so a holder that dies
releases it — no stale-lock reaping, no pid files. An in-process ``RLock`` plus
a per-thread depth counter makes it re-entrant for the same thread
(``create_board`` nests ``write_board_metadata``) while still excluding sibling
threads exactly like sibling processes: POSIX ``flock`` is per
open-file-description, so a second fd in the same process would deadlock
against itself without this.

**Bounded, and fails CLOSED.** Every acquisition has a deadline and raises
:class:`BoardInventoryLockTimeout` when it expires. That is deliberately unlike
``_cross_process_init_lock``, which proceeds *without* the lock on timeout
because init is idempotent — here, proceeding unlocked is precisely the race
being guarded.
"""

from __future__ import annotations

import contextlib
import functools
import threading
import time
from pathlib import Path
from typing import Callable, Iterator, Optional, TypeVar, cast

# Default acquisition bound. A bare blocking flock let a wedged holder freeze
# the dispatcher's next-tick connect forever (#36644); an unbounded default
# here would do the same to every board create/remove/import.
DEFAULT_INVENTORY_LOCK_TIMEOUT_SECONDS = 30.0
_POLL_SECONDS = 0.02

# Name of the lock file, placed BESIDE the boards directory rather than inside
# it: ``remove_board``'s rename into ``boards/_archived/`` and ``list_boards()``'s
# directory walk must never see or move the lock.
_LOCK_FILENAME = "boards.lock"

_INVENTORY_RLOCK = threading.RLock()
_DEPTH = threading.local()

_F = TypeVar("_F", bound=Callable[..., object])


class BoardInventoryLockTimeout(TimeoutError):
    """The board-inventory lock was not acquired within the requested timeout.

    Raised instead of continuing unlocked: the caller was about to change which
    boards exist, and doing that without exclusion is the race
    :func:`board_inventory_lock` exists to prevent.
    """

    def __init__(self, path: Path, timeout: float):
        self.path = path
        self.timeout = timeout
        super().__init__(
            f"board inventory lock {str(path)!r} is held by another process "
            f"(waited {timeout:g}s); the board inventory was not changed"
        )


def _lock_path() -> Path:
    """The one lock file, derived from the canonical profile-aware boards root.

    Callers never build this path — ``boards_root()`` is the single source of
    board identity, so two processes resolving different kanban homes correctly
    get different (non-excluding) locks.
    """
    return _kb.boards_root().parent / _LOCK_FILENAME


def _resolve_deadline(timeout: Optional[float]) -> tuple[float, float]:
    """``(budget_seconds, monotonic_deadline)`` for ``timeout``."""
    budget = DEFAULT_INVENTORY_LOCK_TIMEOUT_SECONDS if timeout is None else float(timeout)
    budget = max(0.0, budget)
    return budget, time.monotonic() + budget


@contextlib.contextmanager
def board_inventory_lock(timeout: Optional[float] = None) -> Iterator[None]:
    """Hold the board-inventory lock for the duration of the ``with`` block.

    ``timeout`` is a bound in seconds on *acquisition* only (the hold itself is
    unbounded): ``None`` uses :data:`DEFAULT_INVENTORY_LOCK_TIMEOUT_SECONDS`,
    ``0`` makes a single non-blocking attempt, negatives are clamped to ``0``.
    Exhausting it raises :class:`BoardInventoryLockTimeout` having changed
    nothing. Re-entrant within one thread; excludes every other thread and
    process.
    """
    budget, deadline = _resolve_deadline(timeout)

    depth = getattr(_DEPTH, "n", 0)
    if depth:  # already held by this thread — the inner block is a no-op
        _DEPTH.n = depth + 1
        try:
            yield
        finally:
            _DEPTH.n = depth
        return

    path = _lock_path()
    if not _acquire_rlock(deadline):
        raise BoardInventoryLockTimeout(path, budget)
    try:
        handle = _open_lock_file(path)
        try:
            _acquire_file_lock(handle, path, budget, deadline)
        except BaseException:
            handle.close()
            raise
        _DEPTH.n = 1
        try:
            yield
        finally:
            _DEPTH.n = 0
            try:
                _release_file_lock(handle)
            finally:
                handle.close()
    finally:
        _INVENTORY_RLOCK.release()


def inventory_locked(fn: _F) -> _F:
    """Wrap an inventory mutator so its whole call runs under one inventory hold.

    The anchors rebind the upstream functions through this, so module-internal
    callers (``remove_board`` -> ``write_board_metadata``) re-enter the same hold
    rather than taking a second one.
    """

    @functools.wraps(fn)
    def _locked(*args, **kwargs):
        with board_inventory_lock():
            return fn(*args, **kwargs)

    return cast(_F, _locked)


def _acquire_rlock(deadline: float) -> bool:
    """Take the in-process lock without overrunning ``deadline``."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return _INVENTORY_RLOCK.acquire(blocking=False)
    return _INVENTORY_RLOCK.acquire(timeout=remaining)


def _open_lock_file(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.open("a+b")


def _acquire_file_lock(handle, path: Path, budget: float, deadline: float) -> None:
    """Poll the kernel lock until taken, or raise on deadline.

    Polled rather than a blocking ``flock`` so the deadline is honoured on
    every platform (Windows ``msvcrt.locking`` has no interruptible blocking
    form that respects one) and so a wedged holder can never wedge the caller.
    """
    from hermes_cli.kanban_db_connect import _try_lock_nb

    while True:
        try:
            if _try_lock_nb(handle):
                return
        except OSError:
            pass
        if time.monotonic() >= deadline:
            raise BoardInventoryLockTimeout(path, budget)
        time.sleep(_POLL_SECONDS)


def _release_file_lock(handle) -> None:
    from hermes_cli.kanban_db_connect import _unlock

    with contextlib.suppress(OSError):
        _unlock(handle)


# Imported LAST: ``hermes_cli.kanban_db`` imports this module (through the
# ``board-inventory-lock`` anchors) while it is still initializing, so every
# name above must exist before the cycle closes. Same pattern as the
# ``hermes_cli.kanban_db_*`` split modules. ``kanban_db_connect`` is imported
# inside the two lock helpers instead: importing it here would run it before
# ``kanban_db`` reaches its own import of it, reordering core's init.
from hermes_cli import kanban_db as _kb  # noqa: E402
