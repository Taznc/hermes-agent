"""Fork default diff base for the pre-push gate (tier T1, see FORK.md).

Upstream's pre-push gate (``scripts/pre_push.py``) judges a push against
``merge-base(tip, origin/main)`` when no ``--base`` is given or the pushed ref is
new. On this fork ``origin/main`` is the upstream mirror and ``dev`` carries every
fork commit on top of it, so that base charged the whole fork drift (hundreds of
files) to every dev-based push, and an unmodified branch failed the gate.

The fork's baseline is ``dev``: a branch is judged only on what it adds over
``merge-base(tip, origin/dev)``. ``scripts/pre_push.py`` reaches this through the
``fork-diff-base`` anchor and hands the base to every check it runs (the
code-health ratchet included, via ``scripts/check --base``). ``None`` (no usable
``origin/dev`` merge-base, but ``origin/main`` / ``main`` resolves) falls through to
upstream's ``origin/main`` logic unchanged: that base is over-inclusive, so it fails
noisily, never silently. When *no* base resolves at all (shallow or single-branch
clone) upstream would fall back to the tip's first parent and never check earlier
commits of the pushed range; that is a silent pass, so ``fork_merge_base`` raises
``ForkBaseUnresolved`` instead (``pre_push.main`` prints it and exits 2). A bare
``scripts/check`` / ``scripts/code_health`` run without ``--base`` still uses
upstream's ``origin/main`` default; pass ``--base origin/dev``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

#: The fork branch every fork change is judged against (FORK.md: ``dev`` is the sole fork branch).
FORK_BASE_REF = "origin/dev"


class ForkBaseUnresolved(RuntimeError):
    """No trustworthy diff base: the gate must fail closed rather than judge a partial range."""


def _merge_base(repo: Path | str, tip: str, ref: str) -> str | None:
    proc = subprocess.run(
        ["git", "merge-base", tip, ref],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        timeout=120,
        check=False,
    )
    out = proc.stdout.strip()
    return out if proc.returncode == 0 and out else None


def fork_merge_base(repo: Path | str, tip: str, ref: str = FORK_BASE_REF) -> str | None:
    """``merge-base(tip, ref)`` as a full sha.

    ``None`` when ``ref`` is absent or unrelated but upstream's ``origin/main`` / ``main`` base
    resolves (the caller then uses it, as upstream does). Raises ``ForkBaseUnresolved`` when
    nothing resolves, so the caller never reaches upstream's first-parent fallback.
    """
    if base := _merge_base(repo, tip, ref):
        return base
    for upstream_ref in ("origin/main", "main"):
        mb = _merge_base(repo, tip, upstream_ref)
        # Mirrors upstream's ``_try_default_base``: a ``main`` that is the tip is no base.
        if mb and (upstream_ref != "main" or mb != tip):
            return None
    raise ForkBaseUnresolved(
        f"no trustworthy diff base: merge-base({tip[:12]}, {ref}) is unresolved "
        "(shallow or single-branch clone?); run `git fetch origin dev` or pass `--base <rev>`"
    )
