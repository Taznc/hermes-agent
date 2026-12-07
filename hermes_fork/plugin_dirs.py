"""Plugins kept in a checkout reach a home with no hand-made symlink.

Upstream discovers user plugins only in ``<HERMES_HOME>/plugins`` of the active home (each profile
is its own home), and ``hermes plugins list/enable`` resolve names through the same folder. A plugin
developed in a checkout (this fork's ``hermes-customizations/plugins/<name>``) is installed the way
upstream documents for in-place development: ``ln -s <checkout>/<name> <home>/plugins/<name>``. Every
new plugin therefore stayed invisible to every backend, the web Desktop included, until someone ran
that ``ln -s`` by hand, once per home (``profiles/<p>/plugins`` too), plus a second link or copy of
its Desktop half into the app-level ``desktop-plugins/`` folder. ``hermes plugins enable/install``
activation (``hermes_fork/serve_peers.py``, t_d3791089) only reaches plugins already in a home.

Opt-in config (fork-owned key, read from the active home's ``config.yaml`` AND the root home's, so
one root entry covers every profile)::

    fork:
      plugin_dirs:            # agent plugins: <dir>/<name>/plugin.yaml
        - ~/projects/hermes/hermes-customizations/plugins
      desktop_plugin_dirs:    # desktop plugins: <dir>/<name>/plugin.js
        - ~/projects/hermes/hermes-customizations/desktop-plugins

``fork-plugin-dirs`` FORK ANCHOR (``hermes_cli.plugins_cmd._discover_all_plugins``, the one scanner
behind ``hermes plugins list/enable/disable/remove``, the dashboard and the Desktop plugin page):
:func:`link_fork_plugin_dirs` creates the upstream dev-install link for each configured plugin the
home does not have yet, so the listing, ``enable`` and every backend's discovery (including the
gateway's ``reload-plugins`` and the Webapp's desktop-plugins routes, which follow linked folders)
see it with no other change to upstream code. Nothing is enabled: ``plugins.enabled`` still gates
loading.

Rules: an existing entry (a real install, an override, a hand link) is never touched; a name linked
once is recorded in ``<folder>/.fork-plugin-dirs.json`` and NOT re-linked after the user removes it
(``hermes plugins remove`` unlinks it), so removal sticks; a link this module made whose target is
gone (deleted from the checkout, or its dir left the config) is removed. No config, no change.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
from collections.abc import Iterable
from pathlib import Path

logger = logging.getLogger(__name__)

AGENT_KEY = "plugin_dirs"
DESKTOP_KEY = "desktop_plugin_dirs"
STATE_FILE = ".fork-plugin-dirs.json"
_MANIFESTS = ("plugin.yaml", "plugin.yml", "plugin.json")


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


def _children(directory: Path, entry_files: Iterable[str]) -> list[Path]:
    """Plugin folders in *directory*: real (non-link) folders holding one of *entry_files*."""
    try:
        children = sorted(directory.iterdir())
    except OSError:
        return []
    out = []
    for child in children:
        if child.name.startswith((".", "__")) or child.is_symlink() or not child.is_dir():
            continue
        if any((child / name).is_file() for name in entry_files):
            out.append(child)
    return out


def _load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(path: Path, state: dict) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        logger.debug("fork plugin dirs: cannot write %s", path, exc_info=True)
        with contextlib.suppress(OSError):
            tmp.unlink()


def _sync_links(target_root: Path, sources: list[Path], configured: list[Path]) -> list[str]:
    """Link each source folder into *target_root* under its own name, by the module rules.
    Returns the names linked or unlinked this pass."""
    state_path = target_root / STATE_FILE
    state = _load_state(state_path)
    raw = state.get("linked")
    linked: dict = dict(raw) if isinstance(raw, dict) else {}
    changed: list[str] = []

    # A link we made whose target left the checkout (or whose dir left the config) goes. Only a link
    # still pointing exactly where we pointed it: anything else at that name is the user's.
    for name, source in list(linked.items()):
        link = target_root / name
        source_path = Path(str(source))
        if source_path.parent in configured and source_path.is_dir():
            continue
        if link.is_symlink() and os.readlink(link) == str(source_path):
            with contextlib.suppress(OSError):
                link.unlink()
        del linked[name]
        changed.append(name)

    for source in sources:
        name = source.name
        link = target_root / name
        if name in linked:  # linked once: present, or removed by the user (removal sticks)
            continue
        if link.exists() or link.is_symlink():  # a real install, an override or a hand link
            continue
        try:
            target_root.mkdir(parents=True, exist_ok=True)
            os.symlink(str(source), str(link), target_is_directory=True)
        except OSError as exc:
            logger.warning("fork plugin dirs: cannot link %s -> %s: %s", link, source, exc)
            continue
        linked[name] = str(source)
        changed.append(name)
        logger.info("fork plugin dirs: linked %s -> %s", link, source)

    if changed:
        _save_state(state_path, {"linked": linked})
    return changed


def link_fork_plugin_dirs(user_dir: Path) -> list[str]:
    """Make every ``fork.plugin_dirs`` plugin visible in *user_dir* (the active home's ``plugins/``)
    and every ``fork.desktop_plugin_dirs`` plugin in the root's ``desktop-plugins/``, as upstream
    dev-install links. Returns the names changed. Never raises."""
    changed: list[str] = []
    try:
        agent_dirs = configured_dirs(AGENT_KEY)
        if agent_dirs:
            try:
                own = Path(user_dir).resolve()
            except OSError:
                own = Path(user_dir)
            sources = [child for d in agent_dirs if d != own for child in _children(d, _MANIFESTS)]
            changed += _sync_links(Path(user_dir), sources, agent_dirs)
        desktop_dirs = configured_dirs(DESKTOP_KEY)
        if desktop_dirs:
            from hermes_constants import get_default_hermes_root

            app_root = Path(get_default_hermes_root()) / "desktop-plugins"
            try:
                own_app = app_root.resolve()
            except OSError:
                own_app = app_root
            sources = [child for d in desktop_dirs if d != own_app for child in _children(d, ("plugin.js",))]
            changed += _sync_links(app_root, sources, desktop_dirs)
    except Exception:
        logger.warning("fork plugin dirs: linking configured plugin dirs failed", exc_info=True)
    return changed
