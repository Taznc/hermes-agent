"""Head-correlated merged-PR predicate for the worktree pruner (tier T1, see FORK.md).

Upstream's ``hermes_cli.worktree_ops._worktree_branch_pr_merged`` asks GitHub whether ANY PR on the
tree's branch NAME has merged (``gh pr list --head <branch> --state merged --json number``) and treats
a hit as proof the tree is reclaimable. Branch names are reused (``wt/<task-id>``, ``hermes/<name>``)
and a branch merged once can grow new commits, so a historical PR would license deleting fresh,
never-reviewed work. This module answers the question that is actually safe:

    is THIS worktree's HEAD the head GitHub recorded for one of the branch's merged PRs?

Anything that cannot prove that (detached HEAD, unresolvable HEAD, ``gh`` missing/failing/timing out,
any un-parseable or field-less output, an abbreviated OID) returns False: preserve the tree.

History: first landed inline as Hermes core card t_559a2239 (commit 5083b30e0dd, 2026-09-08). With no
anchor, a later upstream sync took upstream's name-only body back and the fix silently vanished;
t_b443b145 restored it here. The nightly ``kanban-worktree-gc`` job probes this contract behaviourally
and refuses to run without it.

Wiring (anchor ``worktree-prune-ownership``): ``hermes_fork.worktree_prune_ownership.REPLACEMENTS``
rebinds ``worktree_ops._worktree_branch_pr_merged`` to :func:`worktree_branch_pr_merged`, so the reclaim
sweep's module-global call, ``worktree_prune_ownership``'s ``ops.`` call and any ``getattr`` importer
all reach this body. ``worktree_ops.py`` already spends its whole 5-line T2 allowance on that anchor, so
this rides it instead of adding a second one. Pinned by ``tests/hermes_fork/test_worktree_pr_merged.py``
and by strict-xfail entries in ``hermes_fork/testing/superseded_upstream.py``.
"""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
from typing import Optional

_OPS_MODULE = "hermes_cli.worktree_ops"
_FULL_OID_RE = re.compile(r"^[0-9a-f]{40}$")
# A reused name's newest merged PR may be the historical one; look past it for the correlating head.
_PR_LIST_LIMIT = "20"


def _ops():
    """The live ``hermes_cli.worktree_ops`` module (possibly still initializing)."""
    return sys.modules.get(_OPS_MODULE) or importlib.import_module(_OPS_MODULE)


def merged_pr_heads(stdout: str) -> set[str]:
    """Full 40-hex head OIDs (lowercased) from ``gh pr list --json number,headRefOid`` stdout.

    Every un-parseable shape yields the empty set, which correlates with nothing.
    """
    try:
        prs = json.loads(stdout or "[]")
    except Exception:
        return set()
    if not isinstance(prs, list):
        return set()
    heads = set()
    for pr in prs:
        oid = pr.get("headRefOid") if isinstance(pr, dict) else None
        if isinstance(oid, str) and _FULL_OID_RE.match(oid.strip().lower()):
            heads.add(oid.strip().lower())
    return heads


def worktree_branch_pr_merged(
    worktree_path: str, timeout: int = 15, cache: Optional[dict[str, bool]] = None,
) -> bool:
    """Whether THIS HEAD was merged via one of the branch's PRs. Fails SAFE toward False.

    Same signature and cache contract as the upstream function it replaces: memoized on
    ``pr-merged:<branch>:<head>``, True-only (a PR may merge later without new commits), and written
    only after the head correlates.
    """
    try:
        ops = _ops()
        branch = ops._worktree_current_branch(worktree_path, timeout)
        if branch is None:
            return False
        head = ops._git_out(["rev-parse", "HEAD"], worktree_path, timeout=timeout)
        if not head:
            return False
        head = head.strip().lower()

        cache_key = f"pr-merged:{branch}:{head}"
        if cache is not None and cache.get(cache_key) is True:
            return True

        result = subprocess.run(
            ["gh", "pr", "list", "--head", branch, "--state", "merged",
             "--json", "number,headRefOid", "--limit", _PR_LIST_LIMIT],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            cwd=worktree_path, stdin=subprocess.DEVNULL, check=False,
        )
        if result.returncode != 0 or head not in merged_pr_heads(result.stdout):
            return False
        if cache is not None:
            cache[cache_key] = True
        return True
    except Exception:
        return False
