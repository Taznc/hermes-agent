"""Fork-owned CI routing entries (tier T1, see FORK.md).

``scripts/ci/classify_changes.py`` routes every module an update entry point
imports to the ``e2e_upgrade`` lane, and ``tests/ci/test_update_ci_routing.py``
fails when one is missing. Fork modules reached from upstream's update path
through a FORK ANCHOR are listed here instead of inline in upstream's table,
so the upstream file carries only the anchor.
"""

from __future__ import annotations

#: Fork modules imported by an update entry point (via a FORK ANCHOR).
#: hermes_cli/source_check.py -> anchor ``update-pin-check`` -> update_pin.py.
#: The package ``__init__`` is added by classify_changes' own init expansion.
UPDATE_LANE_OWNERS: tuple[str, ...] = (
    "hermes_fork/update_pin.py",
)


def fork_update_owners() -> tuple[str, ...]:
    """Paths the ``e2e_upgrade`` lane must own on the fork branch."""
    return UPDATE_LANE_OWNERS
