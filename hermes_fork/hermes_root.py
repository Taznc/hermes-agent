"""Hermes root of a HERMES_HOME nested deep under the native home (tier T1, see FORK.md).

Upstream's ``hermes_constants._hermes_root_of`` collapses every HERMES_HOME *anywhere* under
``~/.hermes`` to ``~/.hermes``. Hermes points TMPDIR at ``<home>/cache/scratch``, so pytest's
``tmp_path`` lives under the native home and a fixture's ``HERMES_HOME=tmp_path/.hermes``
resolved ``get_default_hermes_root()`` / ``kanban_home()`` to the LIVE home: plugin tests wrote
boards, cards and a pause-all file into the real Kanban fleet (2026-11-29). Upstream shares the
bug; the fork keeps the fix here.

Native mode is only the native home itself and a direct ``profiles/<name>`` dir. Any other path
under it is a custom root, resolved exactly like upstream's custom-root branch.
Anchor: ``hermes-root-nested-home`` in ``hermes_constants._hermes_root_of``.
"""

from __future__ import annotations

from pathlib import Path


def nested_custom_root(native_home: Path, env_path: Path) -> Path | None:
    """The custom root of *env_path* (known to sit under *native_home*), or None in native mode."""
    parts = env_path.resolve().relative_to(native_home.resolve()).parts
    if not parts or (len(parts) == 2 and parts[0].lower() == "profiles"):
        return None
    return env_path.parent.parent if env_path.parent.name == "profiles" else env_path
