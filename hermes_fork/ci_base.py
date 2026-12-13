"""Fork default diff base for the pre-push gate (tier T1, see FORK.md).

Upstream's pre-push gate (``scripts/pre_push.py``) judges a push against
``merge-base(tip, origin/main)`` when no ``--base`` is given or the pushed ref is
new. On this fork ``origin/main`` is the upstream mirror and ``dev`` carries every
fork commit on top of it, so that base charged the whole fork drift (hundreds of
files) to every dev-based push, and an unmodified branch failed the gate.

The fork's baseline is ``dev``: a branch is judged only on what it adds over
``merge-base(tip, origin/dev)``. ``scripts/pre_push.py`` reaches this through the
``fork-diff-base`` anchor and hands the base to every check it runs (the
code-health ratchet included, via ``scripts/check --base``). ``None`` (no
``origin/dev``, or no common history) falls through to upstream's ``origin/main``
logic unchanged. A bare ``scripts/check`` / ``scripts/code_health`` run without
``--base`` still uses upstream's ``origin/main`` default; pass ``--base origin/dev``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

#: The fork branch every fork change is judged against (FORK.md: ``dev`` is the sole fork branch).
FORK_BASE_REF = "origin/dev"


def fork_merge_base(repo: Path | str, tip: str, ref: str = FORK_BASE_REF) -> str | None:
    """``merge-base(tip, ref)`` as a full sha, or ``None`` when ``ref`` is absent or unrelated."""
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
