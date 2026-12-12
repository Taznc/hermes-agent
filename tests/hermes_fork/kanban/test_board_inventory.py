"""Board-inventory lock: ``hermes_cli.kanban_db.board_inventory_lock`` (fork-owned).

Ported from 5c367364b6c (tests/hermes_cli/test_kanban_boards.py +
test_kanban_transfer.py), which the 2026-10-09 next->dev cutover dropped
together with the lock itself (t_65b42e3b). The implementation now lives in
``hermes_fork/kanban/board_inventory.py`` behind ``board-inventory-lock``
anchors; these tests drive it only through the upstream entry points
(``kanban_db`` / ``kanban_transfer``) so a lost anchor fails here.

Real subprocesses, not threads or ``multiprocessing`` forks: the lock's
contract is a *kernel* lock released when the owning process dies, and only
separate processes exercise that. The child re-derives every path from its own
env, so it proves the lock identity is shared without either side being told a
path.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_transfer as kt
from hermes_fork.kanban import board_inventory as kbi

_WORKTREE = Path(__file__).resolve().parents[3]


@pytest.fixture
def fresh_home(tmp_path, monkeypatch):
    """Isolated HERMES_HOME / kanban home with no prior board state."""
    home = tmp_path / "hermes_home"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    for var in [k for k in os.environ if k.startswith("HERMES_KANBAN_")]:
        monkeypatch.delenv(var, raising=False)
    kb._INITIALIZED_PATHS.clear()
    assert str(kb.boards_root()).startswith(str(home)), "NOT ISOLATED"
    return home


_CHILD_SCRIPT = '''\
"""Test child: perform one board-inventory operation and report the outcome."""
import json
import os
import sys
import time
from pathlib import Path

worktree, spec_path = sys.argv[1], sys.argv[2]
sys.path.insert(0, worktree)
spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))

# Fleet rule: a kanban probe must clear EVERY inherited HERMES_KANBAN_* var,
# not just the home, or it resolves the live board.
for _var in [k for k in os.environ if k.startswith("HERMES_KANBAN_")]:
    os.environ.pop(_var, None)
os.environ["HERMES_HOME"] = spec["home"]
os.environ["HERMES_KANBAN_HOME"] = spec["home"]

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_transfer as kt
from hermes_fork.kanban import board_inventory as kbi

if not str(kb.boards_root()).startswith(spec["home"]):
    raise SystemExit(f"NOT ISOLATED: {kb.boards_root()}")

if spec.get("default_timeout") is not None:
    kbi.DEFAULT_INVENTORY_LOCK_TIMEOUT_SECONDS = float(spec["default_timeout"])

out = Path(spec["out"])


def record(**payload):
    out.write_text(json.dumps(payload), encoding="utf-8")


op = spec["op"]

if op == "hold":
    with kb.board_inventory_lock():
        Path(spec["ready"]).write_text("held", encoding="utf-8")
        release = Path(spec["release"])
        while not release.exists():
            time.sleep(0.02)
    record(ok=True)
    raise SystemExit(0)

started = time.monotonic()
try:
    if op == "create":
        kb.create_board(spec["slug"])
    elif op == "metadata":
        kb.write_board_metadata(spec["slug"], name=spec["name"])
    elif op == "archive":
        kb.remove_board(spec["slug"], archive=True)
    elif op == "delete":
        kb.remove_board(spec["slug"], archive=False)
    elif op == "import":
        kt.import_board(spec["archive"])
    elif op == "acquire":
        with kb.board_inventory_lock(timeout=spec["timeout"]):
            pass
    else:
        raise AssertionError("unknown op " + repr(op))
except BaseException as exc:
    record(ok=False, error=type(exc).__name__, message=str(exc),
           elapsed=time.monotonic() - started)
    raise SystemExit(0)
record(ok=True, elapsed=time.monotonic() - started)
'''


def _write_child_script(tmp_path: Path) -> Path:
    script = tmp_path / "inventory_lock_child.py"
    script.write_text(_CHILD_SCRIPT, encoding="utf-8")
    return script


def _child_env(home: Path) -> dict:
    """Env for a child, with every inherited kanban pin stripped."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_KANBAN_")}
    env["PYTHONPATH"] = str(_WORKTREE)
    env["HERMES_HOME"] = str(home)
    return env


def _spawn(script: Path, tmp_path: Path, home: Path, label: str, **spec) -> tuple:
    """Start a child; returns ``(proc, out_path)``."""
    out_path = tmp_path / f"{label}.out.json"
    spec_path = tmp_path / f"{label}.spec.json"
    spec_path.write_text(
        json.dumps({**spec, "home": str(home), "out": str(out_path)}), encoding="utf-8"
    )
    proc = subprocess.Popen(
        [sys.executable, str(script), str(_WORKTREE), str(spec_path)],
        env=_child_env(home), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    return proc, out_path


def _wait_for(path: Path, timeout: float = 60.0, proc=None) -> None:
    """Block until ``path`` appears, or fail (early when ``proc`` already exited)."""
    deadline = time.monotonic() + timeout
    while not path.exists():
        if proc is not None and proc.poll() is not None:
            stdout, stderr = proc.communicate()
            raise AssertionError(
                f"child exited ({proc.returncode}) before creating {path.name}:"
                f"\n{stdout}\n{stderr}"
            )
        if time.monotonic() >= deadline:
            raise AssertionError(f"timed out waiting for {path}")
        time.sleep(0.02)


def _result(proc, out_path: Path, timeout: float = 90.0) -> dict:
    stdout, stderr = proc.communicate(timeout=timeout)
    assert proc.returncode == 0, f"child failed ({proc.returncode}):\n{stdout}\n{stderr}"
    assert out_path.exists(), f"child wrote no result:\n{stdout}\n{stderr}"
    return json.loads(out_path.read_text(encoding="utf-8"))


def _slugs_on_disk(home: Path) -> set[str]:
    root = home / "kanban" / "boards"
    return {p.name for p in root.iterdir() if p.is_dir()} if root.is_dir() else set()


class TestBoardInventoryLock:
    """The public cross-process seam a fleet-wide safety reader needs.

    A reader that enumerates every board and locks each DB has no protection
    from the board *set* changing underneath it — SQLite serializes writers
    within a board, not the directory inventory. These pin that every mutator
    honours one shared lock, and that a caller which cannot get it changes
    nothing rather than proceeding.
    """

    def test_public_api_shape(self, fresh_home):
        """Importable off ``kanban_db``, yields a bare guard, re-entrant, and the
        lock path is derived from the canonical boards root (never passed in)."""
        assert kb.board_inventory_lock is kbi.board_inventory_lock
        assert kb.BoardInventoryLockTimeout is kbi.BoardInventoryLockTimeout
        assert issubclass(kb.BoardInventoryLockTimeout, TimeoutError)
        with kb.board_inventory_lock() as handle:
            assert handle is None  # a bare guard, not a resource
            # Re-entrant for one thread: create_board nests write_board_metadata.
            with kb.board_inventory_lock(timeout=0):
                kb.create_board("nested-ok")
        assert kb.board_exists("nested-ok")

        # Identity follows boards_root(), and lives BESIDE it so remove_board's
        # rename into boards/_archived/ and list_boards()'s walk never see it.
        lock_path = kbi._lock_path()
        assert lock_path == kb.boards_root().parent / "boards.lock"
        assert kb.boards_root() not in lock_path.parents

    def test_reads_stay_lock_free(self, fresh_home, tmp_path):
        """``list_boards()`` is read-only — a foreign holder cannot block it."""
        script = _write_child_script(tmp_path)
        kb.create_board("readable")
        ready, release = tmp_path / "r.flag", tmp_path / "go.flag"
        holder, holder_out = _spawn(
            script, tmp_path, fresh_home, "reader-holder",
            op="hold", ready=str(ready), release=str(release),
        )
        try:
            _wait_for(ready, proc=holder)
            slugs = {b["slug"] for b in kb.list_boards()}
            assert {"default", "readable"} <= slugs
            assert kb.read_board_metadata("readable")["slug"] == "readable"
            assert holder.poll() is None
        finally:
            release.write_text("go", encoding="utf-8")
        assert _result(holder, holder_out)["ok"] is True

    def test_board_inventory_lock_serializes_create_remove_and_import(
        self, fresh_home, tmp_path
    ):
        """While one process holds the lock, no other process can create,
        archive, delete or import a board — and each proceeds after release."""
        script = _write_child_script(tmp_path)
        kb.create_board("source", name="Source")
        kb.create_board("to-archive")
        kb.create_board("to-delete")
        archive = tmp_path / "source-export.tar.gz"
        kt.export_board("source", str(archive))

        boards = fresh_home / "kanban" / "boards"
        ready, release = tmp_path / "held.flag", tmp_path / "release.flag"
        holder, holder_out = _spawn(
            script, tmp_path, fresh_home, "holder",
            op="hold", ready=str(ready), release=str(release),
        )
        mutators = {}
        try:
            _wait_for(ready, proc=holder)
            for label, spec in {
                "create": {"op": "create", "slug": "brand-new"},
                "archive": {"op": "archive", "slug": "to-archive"},
                "delete": {"op": "delete", "slug": "to-delete"},
                "import": {"op": "import", "archive": str(archive)},
            }.items():
                mutators[label] = _spawn(script, tmp_path, fresh_home, label, **spec)

            # No event exists for "is blocked inside flock"; the grace period IS the
            # observation (every mutator must still be waiting after it).
            time.sleep(3.0)  # health: allow HX013 -- negative assertion needs a grace period

            assert holder.poll() is None, "holder exited early"
            for label, (proc, _out) in mutators.items():
                assert proc.poll() is None, f"{label} did not block on the lock"
            # The inventory is frozen: nothing added, nothing removed.
            assert _slugs_on_disk(fresh_home) == {"source", "to-archive", "to-delete"}
            assert not (boards / "brand-new").exists()
            assert not (boards / "source-2").exists()
            assert not (boards / "_archived").exists()
            assert (boards / "to-archive" / "kanban.db").exists()
            assert (boards / "to-delete" / "kanban.db").exists()
        finally:
            release.write_text("go", encoding="utf-8")

        assert _result(holder, holder_out)["ok"] is True
        for label, (proc, out_path) in mutators.items():
            res = _result(proc, out_path)
            assert res["ok"] is True, f"{label} failed after release: {res}"

        # Each mutation landed once the lock was free.
        assert (boards / "brand-new" / "kanban.db").exists()
        assert not (boards / "to-archive" / "kanban.db").exists()
        archived = sorted((boards / "_archived").iterdir())
        assert [p.name.rsplit("-", 1)[0] for p in archived] == ["to-archive"]
        assert not (boards / "to-delete").exists()
        assert (boards / "source-2" / "kanban.db").exists()
        assert (boards / "source-2" / "board.json").exists()
        assert {b["slug"] for b in kb.list_boards(include_archived=False)} == {
            "default", "source", "source-2", "brand-new"
        }

    def test_board_inventory_lock_times_out_without_mutating_inventory(
        self, fresh_home, tmp_path
    ):
        """A bounded acquisition against a foreign holder refuses
        deterministically, and leaves no board added, removed or half-imported."""
        script = _write_child_script(tmp_path)
        kb.create_board("keeper")
        kb.create_board("exportable")
        archive = tmp_path / "exportable.tar.gz"
        kt.export_board("exportable", str(archive))

        boards = fresh_home / "kanban" / "boards"
        before = _slugs_on_disk(fresh_home)
        keeper_db_bytes = (boards / "keeper" / "kanban.db").read_bytes()

        ready, release = tmp_path / "held.flag", tmp_path / "release.flag"
        holder, holder_out = _spawn(
            script, tmp_path, fresh_home, "timeout-holder",
            op="hold", ready=str(ready), release=str(release),
        )
        try:
            _wait_for(ready, proc=holder)
            # Bounded, sequential: each must refuse rather than hang. The raw
            # context manager takes the bound directly; the mutators inherit it
            # from the module default, which is what proves THEY are bounded too.
            cases = {
                "raw": {"op": "acquire", "timeout": 0.25},
                "create": {"op": "create", "slug": "never-created", "default_timeout": 0.25},
                "metadata": {"op": "metadata", "slug": "also-never", "name": "X",
                             "default_timeout": 0.25},
                "archive": {"op": "archive", "slug": "keeper", "default_timeout": 0.25},
                "delete": {"op": "delete", "slug": "keeper", "default_timeout": 0.25},
                "import": {"op": "import", "archive": str(archive), "default_timeout": 0.25},
            }
            for label, spec in cases.items():
                proc, out_path = _spawn(script, tmp_path, fresh_home, f"to-{label}", **spec)
                res = _result(proc, out_path, timeout=30.0)
                assert res["ok"] is False, f"{label} should have been refused: {res}"
                assert res["error"] == "BoardInventoryLockTimeout", f"{label}: {res}"
                assert "was not changed" in res["message"]
                # Deterministic: it returns on its own deadline, it does not hang.
                assert 0.2 <= res["elapsed"] < 20.0, f"{label} elapsed {res['elapsed']}"
            assert holder.poll() is None, "holder exited early"
        finally:
            release.write_text("go", encoding="utf-8")
        assert _result(holder, holder_out)["ok"] is True

        # Nothing added, nothing removed, nothing partially imported.
        assert _slugs_on_disk(fresh_home) == before
        assert not (boards / "never-created").exists()
        assert not (boards / "also-never").exists()
        assert not (boards / "_archived").exists()
        assert not (boards / "exportable-2").exists()
        assert (boards / "keeper" / "board.json").exists()
        assert (boards / "keeper" / "kanban.db").read_bytes() == keeper_db_bytes
        assert {b["slug"] for b in kb.list_boards()} == {"default", "keeper", "exportable"}

    def test_lock_is_released_when_the_holder_dies(self, fresh_home, tmp_path):
        """Kernel-managed: killing the holder must free the lock with no
        stale-lock reaping (an in-memory mutex cannot do this)."""
        script = _write_child_script(tmp_path)
        ready, release = tmp_path / "held.flag", tmp_path / "release.flag"
        holder, _out = _spawn(
            script, tmp_path, fresh_home, "doomed",
            op="hold", ready=str(ready), release=str(release),
        )
        _wait_for(ready, proc=holder)
        with pytest.raises(kb.BoardInventoryLockTimeout):
            with kb.board_inventory_lock(timeout=0.25):
                pass
        holder.kill()
        holder.communicate(timeout=30)
        # No unlink, no pid file, no reaper: the kernel dropped it.
        with kb.board_inventory_lock(timeout=10):
            kb.create_board("after-death")
        assert kb.board_exists("after-death")


def test_import_holds_the_inventory_lock_around_placement(fresh_home, tmp_path, monkeypatch):
    """``import_board`` holds ONE inventory hold from target-slug selection
    through metadata, and releases it before returning.

    Slug selection (``_available_slug``) is a plain existence read, so without
    one hold spanning it and the placement a concurrent create can take the slug
    this import just chose. Asserting the lock is held *at both ends* is what
    distinguishes a real hold from a token acquire-and-release.
    """
    kb.create_board("alpha", name="Alpha Board")
    with kbc.connect_closing(board="alpha") as conn:
        kb.create_task(conn, title="scratch task", body="body", assignee="coder")
    archive = Path(kt.export_board("alpha", str(tmp_path / "alpha"))["archive"])
    kb.remove_board("alpha", archive=False)

    held_during: list[str] = []
    real_available_slug = kt._available_slug
    real_write_metadata = kb.write_board_metadata

    def _held() -> bool:
        return getattr(kbi._DEPTH, "n", 0) > 0

    def spy_available_slug(preferred):
        held_during.append(f"select:{_held()}")
        return real_available_slug(preferred)

    def spy_write_metadata(board, **kwargs):
        held_during.append(f"metadata:{_held()}")
        return real_write_metadata(board, **kwargs)

    monkeypatch.setattr(kt, "_available_slug", spy_available_slug)
    monkeypatch.setattr(kb, "write_board_metadata", spy_write_metadata)
    res = kt.import_board(str(archive))

    assert held_during == ["select:True", "metadata:True"]
    assert res["board"] == "alpha"
    # Released by the time import returns — it is not leaked to the caller.
    assert getattr(kbi._DEPTH, "n", 0) == 0
    with kb.board_inventory_lock(timeout=0):
        pass


_IMPORT_ORDER_PROBE = '''\
import importlib, json, sys
importlib.import_module(sys.argv[1])  # the entry module, first in a fresh interpreter
from hermes_cli import kanban_db as k, kanban_db_boards as b, kanban_transfer as t
out = {}
for name in ("create_board", "remove_board", "write_board_metadata"):
    out[name] = hasattr(getattr(k, name), "__wrapped__") and getattr(k, name) is getattr(b, name)
out["import_board"] = hasattr(t.import_board, "__wrapped__")
print(json.dumps(out))
'''


@pytest.mark.parametrize(
    "entry",
    [
        "hermes_cli.kanban_db",
        "hermes_cli.kanban_db_boards",
        "hermes_cli.kanban_transfer",
        "hermes_fork.kanban.board_inventory",
    ],
)
def test_every_import_order_installs_the_lock(entry, tmp_path):
    """The anchors wrap the mutators whichever module a process imports first.

    A wrapper rebind that lands after ``kanban_db`` has already copied the
    unwrapped names leaves ``kanban_db.create_board`` & co. silently lock-free
    (the fail-open this card exists to close), so each entry order runs in its
    own fresh interpreter.
    """
    home = tmp_path / "hermes_home"
    home.mkdir()
    proc = subprocess.run(
        [sys.executable, "-c", _IMPORT_ORDER_PROBE, entry],
        env=_child_env(home), capture_output=True, text=True, timeout=120, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    wrapped = json.loads(proc.stdout.strip().splitlines()[-1])
    assert wrapped == {
        "create_board": True,
        "remove_board": True,
        "write_board_metadata": True,
        "import_board": True,
    }
