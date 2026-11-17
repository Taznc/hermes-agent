"""Fork-owned tests for ``hermes_fork.worktree_pr_merged`` (rides anchor ``worktree-prune-ownership``).

Ported from t_559a2239 / commit 5083b30e0dd (``tests/cli/test_worktree.py::TestPrMergedEscapeHatch``),
whose inline fix an upstream sync silently reverted. Every test goes through the BOUND name
``worktree_ops._worktree_branch_pr_merged`` (what the reclaim sweep, the startup pruner's recheck and
``kanban-worktree-gc.py`` all call), so removing the binding turns these red.

``gh`` is replaced on PATH by a fake that behaves like ``gh pr list``: it filters by ``--head``,
honours ``--limit``, and returns ONLY the fields named in ``--json`` (a name-only query gets no
``headRefOid`` back, exactly like the real CLI).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time

import pytest

from hermes_cli import worktree_ops
from hermes_fork import worktree_pr_merged as prm
from hermes_fork import worktree_prune_ownership as prune
from hermes_fork.worktree_prune_ownership import mark_prune_owned_worktree

pytestmark = pytest.mark.platforms("linux")

_FAKE_GH = '''#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
exit_code = int(os.environ.get("FAKE_GH_EXIT", "0"))
if exit_code:
    sys.stderr.write("gh: HTTP 502: Bad Gateway\\n")
    sys.exit(exit_code)
raw = os.environ.get("FAKE_GH_RAW")
if raw is not None:
    sys.stdout.write(raw)
    sys.exit(0)
if args[:2] != ["pr", "list"]:
    sys.exit(1)
opt = {{args[i]: args[i + 1] for i in range(2, len(args) - 1) if args[i].startswith("--")}}
prs = json.loads(os.environ.get("FAKE_GH_PRS", "[]"))
prs = [p for p in prs if p.get("headRefName") == opt.get("--head")]
fields = opt.get("--json", "").split(",")
out = [{{f: p[f] for f in fields if f in p}} for p in prs][: int(opt.get("--limit", "30"))]
print(json.dumps(out))
'''


@pytest.fixture
def git_repo(tmp_path):
    """Same shape as tests/hermes_cli/test_worktree.py::git_repo (initial commit counts as pushed)."""
    repo = tmp_path / "test-repo"
    repo.mkdir()
    for args in (["init"], ["config", "user.email", "test@test.com"], ["config", "user.name", "Test"]):
        subprocess.run(["git", *args], cwd=repo, capture_output=True, check=True)
    (repo / "README.md").write_text("# Test Repo\n")
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=repo, capture_output=True, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://example.com/test-repo.git"], cwd=repo,
                   capture_output=True, check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo, capture_output=True, check=True)
    return repo


class FakeGh:
    def __init__(self, tmp_path, monkeypatch):
        self.bin = tmp_path / "fake-gh-bin"
        self.bin.mkdir()
        self.log = tmp_path / "gh-argv.log"
        self.log.touch()
        gh = self.bin / "gh"
        gh.write_text(_FAKE_GH.format(python=sys.executable))
        gh.chmod(0o755)
        self._mp = monkeypatch
        monkeypatch.setenv("FAKE_GH_LOG", str(self.log))
        monkeypatch.setenv("PATH", f"{self.bin}{os.pathsep}{os.environ['PATH']}")
        self.merged([], branch="")

    def merged(self, head_oids, branch):
        """Merged PRs on *branch*, newest first, one per head OID."""
        prs = [{"number": 100 + i, "headRefOid": oid, "headRefName": branch} for i, oid in enumerate(head_oids)]
        self._mp.setenv("FAKE_GH_PRS", json.dumps(prs))
        self._mp.delenv("FAKE_GH_RAW", raising=False)
        self._mp.setenv("FAKE_GH_EXIT", "0")

    def raw(self, stdout):
        self._mp.setenv("FAKE_GH_RAW", stdout)

    def fail(self, code=1):
        self._mp.setenv("FAKE_GH_EXIT", str(code))

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines() if line.strip()]


@pytest.fixture
def gh(tmp_path, monkeypatch):
    return FakeGh(tmp_path, monkeypatch)


def _head(wt) -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=wt, capture_output=True, text=True,
                          check=True).stdout.strip()


def _asked_for_head_oid(gh) -> bool:
    """Every gh query requested ``headRefOid`` (a name-only query can never correlate)."""
    calls = gh.calls()
    return bool(calls) and all("headRefOid" in c[c.index("--json") + 1].split(",") for c in calls)


def _commit(wt, name, text):
    (wt / name).write_text(text)
    subprocess.run(["git", "add", name], cwd=wt, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", name], cwd=wt, capture_output=True, check=True)


def _mk_diverged(repo, name, age_h=100):
    """Marked Hermes tree on ``hermes/<name>`` with a commit no ``git cherry`` can call merged."""
    p = repo / ".worktrees" / name
    (repo / ".worktrees").mkdir(exist_ok=True)
    r = subprocess.run(["git", "worktree", "add", str(p), "-b", f"hermes/{name}", "HEAD"], cwd=repo,
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    mark_prune_owned_worktree(str(p), f"hermes/{name}")
    _commit(p, "salvaged.txt", "diff that was reworked during salvage\n")
    t = time.time() - age_h * 3600
    os.utime(p, (t, t))
    return p


# --------------------------------------------------------------------------------------- the binding


def test_anchor_binds_the_head_correlated_predicate():
    """Fails if the binding (REPLACEMENTS entry under anchor ``worktree-prune-ownership``) is dropped."""
    assert prune.REPLACEMENTS.get("_worktree_branch_pr_merged") is prm.worktree_branch_pr_merged
    assert worktree_ops._worktree_branch_pr_merged is prm.worktree_branch_pr_merged, (
        "hermes_cli.worktree_ops._worktree_branch_pr_merged is upstream's name-only body again"
    )


# ------------------------------------------------------------------------------------------ contract


def test_reused_branch_name_with_new_commits_is_not_merged(git_repo, gh):
    """A historical merged PR on a recycled branch NAME is no proof about the commit in the tree now."""
    wt = _mk_diverged(git_repo, "reused-name")
    historical = "0" * 40
    assert historical != _head(wt)
    gh.merged([historical], branch="hermes/reused-name")
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is False


def test_head_advanced_after_the_merge_is_not_merged(git_repo, gh):
    """Genuinely merged once, then grew new work: the PR head is an ANCESTOR, which is not enough."""
    wt = _mk_diverged(git_repo, "advanced")
    merged_head = _head(wt)
    _commit(wt, "after-the-merge.txt", "work done after the PR merged\n")
    assert _head(wt) != merged_head
    gh.merged([merged_head], branch="hermes/advanced")
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is False


def test_merged_pr_at_head_is_merged_and_query_asks_for_head_oid(git_repo, gh):
    wt = _mk_diverged(git_repo, "at-head")
    gh.merged([_head(wt)], branch="hermes/at-head")
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is True
    (argv,) = gh.calls()
    assert argv[:2] == ["pr", "list"]
    assert argv[argv.index("--head") + 1] == "hermes/at-head"
    assert argv[argv.index("--state") + 1] == "merged"
    assert "headRefOid" in argv[argv.index("--json") + 1].split(","), argv


def test_correlating_pr_behind_a_newer_historical_one_is_found(git_repo, gh):
    """Newest-first listing: a reused name's latest merged PR may be the unrelated one."""
    wt = _mk_diverged(git_repo, "multi")
    gh.merged(["1" * 40, _head(wt), "2" * 40], branch="hermes/multi")
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is True
    assert _asked_for_head_oid(gh)
    (argv,) = gh.calls()
    assert int(argv[argv.index("--limit") + 1]) >= 3, "--limit 1 would hide the correlating PR"


def test_several_merged_prs_none_at_head_is_not_merged(git_repo, gh):
    wt = _mk_diverged(git_repo, "multi-miss")
    gh.merged(["1" * 40, "2" * 40, "3" * 40], branch="hermes/multi-miss")
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is False


def test_head_oid_match_is_case_insensitive(git_repo, gh):
    wt = _mk_diverged(git_repo, "upper")
    gh.merged([_head(wt).upper()], branch="hermes/upper")
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is True
    assert _asked_for_head_oid(gh)


@pytest.mark.parametrize("code", [1, 4])
def test_gh_error_is_not_merged(git_repo, gh, code):
    """gh failing (API/network error, auth) proves nothing, even when a merged PR exists at HEAD."""
    wt = _mk_diverged(git_repo, f"gh-error-{code}")
    gh.merged([_head(wt)], branch=f"hermes/gh-error-{code}")
    gh.fail(code)
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is False
    assert _asked_for_head_oid(gh), "the query that failed must be the head-correlated one"


def test_gh_missing_is_not_merged(git_repo, monkeypatch, tmp_path):
    wt = _mk_diverged(git_repo, "gh-absent")
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    git = shutil.which("git")
    assert git, "git must be on PATH for the fixture"
    git_dir = os.path.dirname(git)
    monkeypatch.setenv("PATH", f"{empty}{os.pathsep}{git_dir}")
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is False


@pytest.mark.parametrize(
    "stdout, why",
    [
        ('[{"number": 1}]', "no headRefOid: the name-only shape upstream's query gets back"),
        ('[{"number": 1, "headRefOid": null}]', "null head oid"),
        ('[{"number": 1, "headRefOid": ""}]', "empty head oid"),
        ('[{"number": 1, "headRefOid": 12345}]', "non-string head oid"),
        ('{"number": 1}', "object instead of the documented list"),
        ("not json at all", "malformed output"),
        ("", "empty output"),
    ],
)
def test_uncorrelatable_gh_output_is_not_merged(git_repo, gh, stdout, why):
    wt = _mk_diverged(git_repo, "bad-output")
    gh.raw(stdout)
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is False, why
    assert _asked_for_head_oid(gh)


def test_abbreviated_oid_does_not_correlate(git_repo, gh):
    wt = _mk_diverged(git_repo, "abbrev")
    gh.merged([_head(wt)[:12]], branch="hermes/abbrev")
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is False


def test_detached_head_is_not_merged(git_repo, gh):
    wt = _mk_diverged(git_repo, "detached")
    gh.merged([_head(wt)], branch="hermes/detached")
    subprocess.run(["git", "checkout", "--detach"], cwd=wt, capture_output=True, check=True)
    assert worktree_ops._worktree_branch_pr_merged(str(wt)) is False
    assert gh.calls() == [], "no branch means nothing to ask GitHub about"


# -------------------------------------------------------------------------------------------- cache


def test_true_verdict_memoized_by_branch_and_head(git_repo, gh):
    wt = _mk_diverged(git_repo, "memo")
    gh.merged([_head(wt)], branch="hermes/memo")
    cache: dict = {}
    assert worktree_ops._worktree_branch_pr_merged(str(wt), cache=cache) is True
    assert cache == {f"pr-merged:hermes/memo:{_head(wt)}": True}
    assert _asked_for_head_oid(gh)
    gh.fail()
    assert worktree_ops._worktree_branch_pr_merged(str(wt), cache=cache) is True
    assert len(gh.calls()) == 1, "a cached True must not re-consult gh"


def test_uncorrelated_verdict_not_cached(git_repo, gh):
    wt = _mk_diverged(git_repo, "nocache")
    gh.merged(["0" * 40], branch="hermes/nocache")
    cache: dict = {}
    assert worktree_ops._worktree_branch_pr_merged(str(wt), cache=cache) is False
    assert cache == {}


# ------------------------------------------------------------------------------------ through callers


def test_reclaim_sweep_preserves_reused_name_and_reaps_merged_head(git_repo, gh, monkeypatch):
    """The startup pruner (classify + reap recheck) consumes the bound predicate end to end."""
    import cli

    reused = _mk_diverged(git_repo, "sweep-reused")
    merged = _mk_diverged(git_repo, "sweep-merged")
    prs = [{"number": 1, "headRefOid": "0" * 40, "headRefName": "hermes/sweep-reused"},
           {"number": 2, "headRefOid": _head(merged), "headRefName": "hermes/sweep-merged"}]
    monkeypatch.setenv("FAKE_GH_PRS", json.dumps(prs))
    assert worktree_ops._worktree_commits_all_merged_upstream(str(reused)) is False
    cli._prune_stale_worktrees(str(git_repo))
    assert reused.exists(), "unique work on a reused branch name must survive a historical merged PR"
    assert not merged.exists(), "a clean tree whose HEAD is a merged PR's recorded head is reclaimable"
