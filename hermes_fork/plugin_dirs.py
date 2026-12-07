"""Extra plugin source directories, so a plugin kept in a checkout needs no symlink per home.

Upstream discovers user plugins only in ``<HERMES_HOME>/plugins`` of the active home, and each
profile is its own home. A plugin developed in a checkout (this fork's
``hermes-customizations/plugins/<name>``) therefore reached a backend only after someone ran
``ln -s <checkout>/<name> ~/.hermes/plugins/<name>`` — once per home: the default home, and again in
``profiles/<p>/plugins`` for every profile whose chats should have it. A Desktop half kept beside it
(``hermes-customizations/desktop-plugins/<name>``) needed a second manual copy into the app-level
``desktop-plugins/`` folder the Webapp loader reads. ``hermes plugins enable/install`` activation
(``hermes_fork/serve_peers.py``) only ever reaches plugins already on disk under a home, so every
new plugin kept needing that symlink before the web Desktop saw it.

Opt-in config (fork-owned key, read from the active home's ``config.yaml`` AND the root home's, so
one root entry covers every profile)::

    fork:
      plugin_dirs:            # agent plugins: <dir>/<name>/plugin.yaml
        - ~/projects/hermes/hermes-customizations/plugins
      desktop_plugin_dirs:    # desktop plugins: <dir>/<name>/plugin.js
        - ~/projects/hermes/hermes-customizations/desktop-plugins

* ``fork-plugin-dirs`` FORK ANCHOR (``hermes_cli.plugins_discovery.collect_directory_manifests``):
  :func:`scan_fork_plugin_dirs` scans each ``plugin_dirs`` entry as source ``user`` BEFORE the
  home's own ``plugins/`` (later sources win, so a real install or override in the home still wins).
  Nothing is enabled by this: ``plugins.enabled`` of each home still gates loading.
* ``fork-desktop-plugin-dirs`` FORK ANCHOR (``hermes_cli.desktop_plugin_halves.
  reconcile_desktop_halves_report``): :func:`reconcile_fork_desktop_halves` publishes the
  ``desktop/`` half of each ``plugin_dirs`` package, then each ``desktop_plugin_dirs`` plugin, into
  the app root with the same copy + marker upstream uses for unified packages, so the existing prune
  removes them when the source goes. A home's own package and a hand-placed plugin keep precedence.

No config, no change: both functions return at once when the keys are absent.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Iterable, List, Optional

logger = logging.getLogger(__name__)

AGENT_KEY = "plugin_dirs"
DESKTOP_KEY = "desktop_plugin_dirs"


def _raw_fork_block(config_path: Path) -> dict:
    """The ``fork:`` mapping of one ``config.yaml`` as written, ``{}`` when absent or unreadable."""
    try:
        from hermes_cli.config_backend import read_config_doc_readonly

        data = read_config_doc_readonly(config_path) or {}
    except FileNotFoundError:
        return {}
    except Exception:
        logger.debug("fork plugin dirs: cannot read %s", config_path, exc_info=True)
        return {}
    fork = data.get("fork") if isinstance(data, dict) else None
    return fork if isinstance(fork, dict) else {}


def _homes() -> list[Path]:
    """The root home first, then the active home when it differs (a profile)."""
    from hermes_constants import get_default_hermes_root, get_hermes_home

    homes = [Path(get_default_hermes_root())]
    active = Path(get_hermes_home())
    try:
        if active.resolve() != homes[0].resolve():
            homes.append(active)
    except OSError:
        homes.append(active)
    return homes


def configured_dirs(key: str) -> list[Path]:
    """Existing directories named by ``fork.<key>`` in the root and active configs, resolved, in
    order (root first), without duplicates. A relative entry is relative to its config's home."""
    out: list[Path] = []
    seen: set = set()
    for home in _homes():
        entries = _raw_fork_block(home / "config.yaml").get(key)
        if isinstance(entries, str):
            entries = [entries]
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, str) or not entry.strip():
                continue
            path = Path(entry.strip()).expanduser()
            if not path.is_absolute():
                path = home / path
            try:
                path = path.resolve()
            except OSError:
                continue
            if path in seen or not path.is_dir():
                continue
            seen.add(path)
            out.append(path)
    return out


def scan_fork_plugin_dirs(scan: Callable[..., Any], user_dir: Path) -> None:
    """Feed each ``fork.plugin_dirs`` entry to discovery's ``_scan`` as user plugins. The home's own
    ``plugins/`` is skipped (it is scanned next, and wins). Never raises."""
    try:
        dirs = configured_dirs(AGENT_KEY)
        try:
            own = Path(user_dir).resolve()
        except OSError:
            own = Path(user_dir)
        for directory in dirs:
            if directory == own:
                continue
            scan(f"fork plugin dir {directory}", directory, "user")
    except Exception:
        logger.warning("fork plugin dirs: discovery of extra plugin dirs failed", exc_info=True)


def list_fork_plugin_dirs(scan_level: Callable[..., Any], seen: dict, user_dir: Path) -> None:
    """``hermes plugins list/enable/disable`` read plugins through their own scanner
    (``plugins_cmd._discover_all_plugins``), not discovery's. Add the ``fork.plugin_dirs`` plugins
    to its *seen* map without displacing a key the home already lists (a home install wins, as in
    :func:`scan_fork_plugin_dirs`). Never raises."""
    try:
        try:
            own = Path(user_dir).resolve()
        except OSError:
            own = Path(user_dir)
        for directory in configured_dirs(AGENT_KEY):
            if directory == own:
                continue
            found: dict = {}
            scan_level(directory, "user", set(), "", 0, found)
            for key, row in found.items():
                seen.setdefault(key, row)
    except Exception:
        logger.warning("fork plugin dirs: listing extra plugin dirs failed", exc_info=True)


def _child_dirs(directory: Path) -> Iterable[str]:
    try:
        return sorted(child.name for child in directory.iterdir()
                      if child.is_dir() and not child.name.startswith((".", "__")))
    except OSError:
        return []


#: ``.hermes-origin.json`` key naming the ``desktop_plugin_dirs`` folder a standalone copy came from.
#: The renderer reads only ``repo``/``catalogName`` from that file, so this key changes nothing there;
#: it is how this pass tells its own copies from a plugin the user placed by hand.
ORIGIN_KEY = "forkDesktopPluginDir"


def _read_origin(folder: Path) -> dict:
    import json

    from hermes_cli.desktop_plugin_halves import INSTALL_ORIGIN

    try:
        data = json.loads((folder / INSTALL_ORIGIN).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _same_bytes(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def _publish_standalone(source: Path, app_root: Path, name: str) -> Optional[Path]:
    """Copy one ``desktop_plugin_dirs`` plugin to ``<app_root>/<name>/`` as a STANDALONE plugin: no
    package marker (a marker makes the Desktop treat the folder as an opt-in package half, default
    off), and an origin record naming *source*. Returns the folder when written, ``None`` when it is
    current or the folder there is not ours (a hand-placed plugin is never replaced). Raises
    :class:`OSError` when the tree is refused (a link inside it, or too large)."""
    from hermes_cli.desktop_plugin_halves import (
        ROOT_LAYOUT_SKIP, _is_link, check_desktop_tree, publish_desktop_tree, root_layout_ignore)

    target = app_root / name
    if target.exists() or _is_link(target):
        if _is_link(target) or _read_origin(target).get(ORIGIN_KEY) != str(source):
            return None
        if _same_bytes(target / "plugin.js", source / "plugin.js"):
            return None
    refused = check_desktop_tree(source, source, skip=ROOT_LAYOUT_SKIP)
    if refused:
        raise OSError(refused)
    publish_desktop_tree(source, target, None, ignore=root_layout_ignore(source, source),
                         origin={ORIGIN_KEY: str(source)})
    return target


def reconcile_fork_desktop_halves(app_root: Path, seen: set, touched: list, refused: list,
                                  materialize: Optional[Callable[..., Any]] = None) -> None:
    """Publish desktop plugins from the configured dirs into *app_root* (the Webapp's
    ``desktop-plugins/``), after the homes' own packages: a name in *seen* is never touched.
    A ``plugin_dirs`` package's ``desktop/`` half goes through upstream's unified-package copy
    (marker, opt-in like its agent half); a ``desktop_plugin_dirs`` plugin is copied standalone.
    Copies whose source is gone are removed. Updates *seen*/*touched*/*refused* in place like
    upstream's pass. Never raises."""
    try:
        if materialize is None:
            from hermes_cli.desktop_plugin_halves import materialize_desktop_half as materialize

        for directory in configured_dirs(AGENT_KEY):
            for name in _child_dirs(directory):
                # An agent package's ``desktop/`` half only: a root plugin.js is not a desktop half here.
                if name in seen or not (directory / name / "desktop" / "plugin.js").is_file():
                    continue
                try:
                    result = materialize(directory / name, app_root, name)
                except OSError as exc:
                    logger.warning("desktop-plugins: skipping fork plugin dir package %s: %s", name, exc)
                    refused.append({"name": name, "reason": str(exc)})
                    continue
                seen.add(name)
                if result is not None:
                    touched.append(str(result))

        desktop_dirs = configured_dirs(DESKTOP_KEY)
        for directory in desktop_dirs:
            for name in _child_dirs(directory):
                source = directory / name
                if name in seen or not (source / "plugin.js").is_file():
                    continue
                try:
                    result = _publish_standalone(source, app_root, name)
                except OSError as exc:
                    logger.warning("desktop-plugins: skipping fork desktop plugin %s: %s", name, exc)
                    refused.append({"name": name, "reason": str(exc)})
                    continue
                seen.add(name)
                if result is not None:
                    touched.append(str(result))
        _prune_standalone(app_root, touched)
    except Exception:
        logger.warning("fork plugin dirs: desktop half reconcile failed", exc_info=True)


def _prune_standalone(app_root: Path, touched: list) -> None:
    """Remove this pass's standalone copies whose source ``plugin.js`` is gone (the source folder
    was deleted, or its dir left ``desktop_plugin_dirs``). Only folders carrying our origin record."""
    import shutil

    from hermes_cli.desktop_plugin_halves import _is_link

    for name in _child_dirs(app_root):
        folder = app_root / name
        if _is_link(folder):
            continue
        source = _read_origin(folder).get(ORIGIN_KEY)
        if not isinstance(source, str) or not source:
            continue
        source_path = Path(source)
        if source_path.parent in configured_dirs(DESKTOP_KEY) and (source_path / "plugin.js").is_file():
            continue
        shutil.rmtree(folder, ignore_errors=True)
        touched.append(str(folder))
