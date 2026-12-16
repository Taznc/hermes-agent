"""Fork diff base (hermes_fork/ci_base.py + the ``fork-diff-base`` anchor in scripts/pre_push.py).

On the fork, ``origin/main`` is the upstream mirror and ``origin/dev`` carries every fork
commit. A dev-based push must be judged on what it adds over ``dev``, not on the whole fork
drift over ``main`` (t_ff5f7a9a: 150 blocking findings on an unmodified dev branch).
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from hermes_fork.ci_base import ForkBaseUnresolved, fork_merge_base
from scripts import pre_push
from scripts.code_health import cli as health_cli
from scripts.code_health import gitio

REPO = Path(__file__).resolve().parents[2]
_ZERO = "0" * 40
_SWALLOW = (
    "def swallow():\n    try:\n        pass\n    except Exception:\n        pass\n"
)


@pytest.fixture(autouse=True)
def _no_hook_git_env(monkeypatch):
    # A pre-push hook exports GIT_DIR/GIT_WORK_TREE; the temp repos below must not inherit them.
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(var, raising=False)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str], msg: str = "step") -> str:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _fork_repo(tmp_path: Path) -> tuple[Path, str, str]:
    """main (upstream mirror) <- dev (inherited fork drift); origin/* point at both. Returns (repo, main, dev)."""
    repo = tmp_path / "repo"
    (repo / "scripts" / "ci").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    shutil.copy2(REPO / "pyproject.toml", repo / "pyproject.toml")
    shutil.copy2(REPO / "ruff.toml", repo / "ruff.toml")
    shutil.copy2(REPO / "scripts/ci/profile_scope_patterns.json", repo / "scripts/ci/")
    shutil.copy2(
        REPO / "scripts/check_no_tmp_literals.py",
        repo / "scripts/check_no_tmp_literals.py",
    )
    (repo / "scripts/check").write_text(
        "#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n", encoding="utf-8"
    )
    main_sha = _commit(
        repo, {"pkg/a.py": "def a() -> int:\n    return 1\n"}, "upstream"
    )
    # Fork drift that upstream's gates would flag: a ruff error (PLW1514) and a swallowed exception.
    dev_sha = _commit(
        repo,
        {
            "pkg/drift.py": "def d() -> str:\n    return open('x').read()\n\n\n"
            + _SWALLOW
        },
        "fork drift",
    )
    _git(repo, "update-ref", "refs/remotes/origin/main", main_sha)
    _git(repo, "update-ref", "refs/remotes/origin/dev", dev_sha)
    _git(repo, "checkout", "-q", "-b", "feature")
    return repo, main_sha, dev_sha


def _push(repo: Path, sha: str, remote_sha: str = _ZERO) -> int:
    orig = pre_push.sys.stdin
    try:
        pre_push.sys.stdin = io.StringIO(
            f"refs/heads/feature {sha} refs/heads/feature {remote_sha}\n"
        )
        return pre_push.main(["--repo", str(repo), "--from-stdin"])
    finally:
        pre_push.sys.stdin = orig


def test_fork_merge_base_resolves_dev_degrades_to_main_and_fails_closed_without_any_base(
    tmp_path,
):
    repo, main_sha, dev_sha = _fork_repo(tmp_path)
    assert fork_merge_base(repo, "HEAD") == dev_sha
    assert fork_merge_base(repo, main_sha) == main_sha
    _git(repo, "update-ref", "-d", "refs/remotes/origin/dev")
    assert (
        fork_merge_base(repo, "HEAD") is None
    )  # upstream clone: fall through to origin/main
    _git(repo, "checkout", "-q", "--orphan", "lonely")
    _git(repo, "update-ref", "refs/remotes/origin/dev", dev_sha)
    _commit(repo, {"z.txt": "z\n"})
    # Unrelated to dev, origin/main and main: nothing trustworthy to judge against.
    with pytest.raises(ForkBaseUnresolved, match="git fetch origin dev"):
        fork_merge_base(repo, "HEAD")


def test_anchor_prefers_dev_and_keeps_upstream_fallback(tmp_path):
    repo, main_sha, dev_sha = _fork_repo(tmp_path)
    tip = _commit(repo, {"pkg/new.py": "X = 1\n"})
    assert pre_push._try_default_base(repo, tip) == dev_sha
    assert pre_push._resolve_push_base(repo, None, tip, _ZERO) == dev_sha
    # An existing remote ref that is an ancestor still wins (upstream behaviour, untouched).
    assert pre_push._resolve_push_base(repo, None, tip, main_sha) == main_sha
    _git(repo, "update-ref", "-d", "refs/remotes/origin/dev")
    assert pre_push._resolve_push_base(repo, None, tip, _ZERO) == main_sha
    # The bare code-health default is upstream's, deliberately unanchored (fork budget).
    assert gitio.default_base(repo, tip) == main_sha


def test_new_branch_push_of_unmodified_dev_passes_but_a_new_regression_fails(
    tmp_path, capsys
):
    repo, main_sha, dev_sha = _fork_repo(tmp_path)
    # Non-vacuity: judged against upstream main, the inherited drift alone blocks the push.
    assert (
        pre_push.main(["--repo", str(repo), "--base", main_sha, "--head", "HEAD"]) == 1
    )
    # AC1: an unmodified dev-based branch pushed as a new ref is green.
    assert _push(repo, dev_sha) == 0
    # A branch that adds one clean file is judged on that file only.
    clean = _commit(repo, {"pkg/ok.py": "def ok() -> int:\n    return 2\n"})
    capsys.readouterr()
    assert _push(repo, clean) == 0
    assert "pkg/drift.py" not in capsys.readouterr().out
    # AC2: a branch that adds a regression still fails.
    bad = _commit(
        repo, {"pkg/bad.py": "def b() -> str:\n    return open('y').read()\n"}
    )
    assert _push(repo, bad) == 1
    assert "pkg/bad.py" in capsys.readouterr().out


def _hook_run(clone: Path, sha: str, *extra: str) -> subprocess.CompletedProcess[str]:
    """Run scripts/pre_push.py as the pre-push hook does: refs on stdin, no --base."""
    env = {
        k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
    }
    return subprocess.run(
        [sys.executable, str(REPO / "scripts/pre_push.py"), "--repo", str(clone), "--from-stdin", *extra],
        input=f"refs/heads/feature {sha} refs/heads/feature {_ZERO}\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=300,
        check=False,
    )


def test_shallow_single_branch_clone_fails_closed_instead_of_skipping_an_earlier_regression(
    tmp_path,
):
    # Regression: with no origin/dev, origin/main or main the resolver fell back to the tip's first
    # parent, so a regression in an earlier commit of the pushed range exited 0 unchecked.
    src, _main_sha, dev_sha = _fork_repo(tmp_path)
    _commit(src, {"pkg/bad.py": "def b() -> str:\n    return open('y').read()\n"}, "regression")
    tip = _commit(src, {"later.txt": "clean tip\n"}, "clean tip")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", "--single-branch", "--branch", "feature", "--depth", "2", f"file://{src}", str(clone))
    assert _git(clone, "rev-parse", "--is-shallow-repository") == "true"

    proc = _hook_run(clone, tip)
    assert proc.returncode != 0
    assert "no trustworthy diff base" in proc.stderr
    assert "git fetch origin dev" in proc.stderr
    assert "--base" in proc.stderr
    assert len(proc.stderr.strip().splitlines()) == 1

    # Control: the same range judged against the true base is blocked on the regression itself,
    # so the diagnostic above is not masking a clean pass.
    deep = tmp_path / "deep"
    _git(tmp_path, "clone", "-q", "--single-branch", "--branch", "feature", "--depth", "3", f"file://{src}", str(deep))
    control = _hook_run(deep, tip, "--base", dev_sha)
    assert control.returncode == 1
    assert "pkg/bad.py" in control.stdout


def test_code_health_on_the_push_base_ignores_dev_drift_but_blocks_new_violations(
    tmp_path, monkeypatch, capsys
):
    # pre_push hands its resolved base to the ratchet (`scripts/check --only health --base <b>`).
    repo, main_sha, _dev_sha = _fork_repo(tmp_path)
    monkeypatch.chdir(repo)
    assert health_cli.main(["--base", main_sha]) == 1  # the drift is real against main
    capsys.readouterr()
    base = pre_push._resolve_push_base(
        repo, None, _git(repo, "rev-parse", "HEAD"), _ZERO
    )
    assert health_cli.main(["--base", base]) == 0
    assert "no measured files changed" in capsys.readouterr().out
    tip = _commit(repo, {"pkg/c.py": _SWALLOW})
    base = pre_push._resolve_push_base(repo, None, tip, _ZERO)
    assert health_cli.main(["--base", base]) == 1
    assert "pkg/c.py" in capsys.readouterr().out
