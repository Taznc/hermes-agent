"""``hermes_fork.plugin_dirs``: plugins kept in a checkout reach a home with no hand-made symlink.

Live symptom (2026-12-06, ``fork-session-message``): the plugin sat in
``hermes-customizations/plugins`` and the fork code was released, but no chat had the tool until
someone ran ``ln -s .../fork-session-message ~/.hermes/plugins/`` (and ``profiles/<p>/plugins/``
per profile) and then ``hermes plugins enable``; its Desktop half needed a hand copy into
``desktop-plugins/``. ``hermes plugins enable`` refused the name before the link existed.

These run the REAL CLI scanner (``plugins_cmd._discover_all_plugins`` through the
``fork-plugin-dirs`` anchor), the real ``cmd_enable``, the real discovery sweep and the real Webapp
desktop-plugins listing on scratch homes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from hermes_cli import plugins_cmd
from hermes_cli.plugins_discovery import collect_directory_manifests, resolve_manifest_winners
from hermes_fork import plugin_dirs


def _agent_plugin(parent: Path, name: str) -> Path:
    folder = parent / name
    folder.mkdir(parents=True)
    (folder / "plugin.yaml").write_text(f"name: {name}\nversion: 0.1.0\ndescription: test\n")
    (folder / "__init__.py").write_text("def register(ctx):\n    pass\n")
    return folder


def _desktop_plugin(parent: Path, name: str, body: str) -> Path:
    folder = parent / name
    folder.mkdir(parents=True)
    (folder / "plugin.js").write_text(body)
    return folder


def _write_fork_config(home: Path, **keys) -> None:
    """JSON is YAML: written without a YAML library (the test interpreter may lack one)."""
    home.mkdir(parents=True, exist_ok=True)
    path = home / "config.yaml"
    data = json.loads(path.read_text()) if path.exists() else {}
    data.setdefault("fork", {}).update({k: [str(v) for v in vals] for k, vals in keys.items()})
    path.write_text(json.dumps(data))


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "root-home"
    (home / "plugins").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    from hermes_constants import get_default_hermes_root, get_hermes_home

    assert Path(get_default_hermes_root()).resolve() == home.resolve(), "scratch root not isolated"
    assert Path(get_hermes_home()).resolve() == home.resolve()
    return home


@pytest.fixture
def checkout(tmp_path) -> Path:
    repo = tmp_path / "customizations"
    (repo / "plugins").mkdir(parents=True)
    (repo / "desktop-plugins").mkdir(parents=True)
    return repo


def _listed() -> dict:
    return {row[5]: row for row in plugins_cmd._discover_all_plugins()}


# ── agent half ────────────────────────────────────────────────────────────────


def test_no_config_changes_nothing(root, checkout):
    _agent_plugin(checkout / "plugins", "fork-new")
    assert "fork-new" not in _listed()
    assert sorted(p.name for p in (root / "plugins").iterdir()) == []


def test_new_checkout_plugin_is_listed_and_discovered_without_a_hand_link(root, checkout):
    """RED on dev: a plugin added to the checkout is invisible until linked into <home>/plugins."""
    source = _agent_plugin(checkout / "plugins", "fork-new")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    row = _listed()["fork-new"]
    assert row[3] == "user"
    link = root / "plugins" / "fork-new"
    assert link.is_symlink() and Path(os.readlink(link)) == source.resolve()
    # Every backend's discovery now sees it the upstream way (a linked user plugin).
    winner = resolve_manifest_winners(collect_directory_manifests())["fork-new"]
    assert winner.source == "user" and Path(winner.path).resolve() == source.resolve()


def test_enable_resolves_a_checkout_plugin(root, checkout):
    """RED on dev: ``hermes plugins enable fork-new`` answered "No plugin named 'fork-new'" — the
    name gate ``_resolve_plugin_key_and_source`` found nothing outside <home>/plugins."""
    _agent_plugin(checkout / "plugins", "fork-new")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    assert plugins_cmd._resolve_plugin_key_and_source("fork-new") == ("fork-new", "user")


def test_listing_does_not_enable(root, checkout):
    _agent_plugin(checkout / "plugins", "fork-new")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    _listed()
    enabled, disabled = set(), set()
    assert plugins_cmd._plugin_status("fork-new", enabled, disabled) == "not enabled"


def test_root_config_covers_every_profile(root, checkout, monkeypatch):
    """One root entry replaces the per-profile ``profiles/<p>/plugins/<name>`` hand links."""
    source = _agent_plugin(checkout / "plugins", "fork-new")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    profile = root / "profiles" / "homelab"
    (profile / "plugins").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(profile))
    assert "fork-new" in _listed()
    assert Path(os.readlink(profile / "plugins" / "fork-new")) == source.resolve()


def test_root_plugins_dir_shared_with_profiles(root, monkeypatch):
    """``fork.plugin_dirs: [<root>/plugins]`` gives profiles the root's installs (hindsight,
    switchboard-alerts), the other kind of profile hand link; the root itself is not self-linked."""
    shared = _agent_plugin(root / "plugins", "shared-one")
    _write_fork_config(root, plugin_dirs=[root / "plugins"])
    assert _listed()["shared-one"]  # root: its own install, no link
    assert not (root / "plugins" / "shared-one").is_symlink()
    profile = root / "profiles" / "coder"
    (profile / "plugins").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(profile))
    assert "shared-one" in _listed()
    assert Path(os.readlink(profile / "plugins" / "shared-one")) == shared.resolve()


def test_existing_entries_are_never_touched(root, checkout, tmp_path):
    _agent_plugin(checkout / "plugins", "dup")
    _agent_plugin(checkout / "plugins", "hand")
    own = _agent_plugin(root / "plugins", "dup")
    elsewhere = _agent_plugin(tmp_path / "elsewhere", "hand")
    os.symlink(elsewhere, root / "plugins" / "hand")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    rows = _listed()
    assert Path(rows["dup"][4]).resolve() == own.resolve() and not (root / "plugins" / "dup").is_symlink()
    assert Path(os.readlink(root / "plugins" / "hand")) == elsewhere


def test_removal_sticks_and_deleted_sources_are_unlinked(root, checkout):
    keep = _agent_plugin(checkout / "plugins", "keep")
    gone = _agent_plugin(checkout / "plugins", "gone")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    _listed()
    (root / "plugins" / "keep").unlink()  # what `hermes plugins remove keep` does to a link
    for f in gone.iterdir():
        f.unlink()
    gone.rmdir()
    rows = _listed()
    assert "keep" not in rows and not (root / "plugins" / "keep").exists()
    assert not (root / "plugins" / "gone").is_symlink()
    assert keep.is_dir()  # the checkout itself is never touched


def test_bad_entries_are_ignored(root, checkout):
    _write_fork_config(root, plugin_dirs=[checkout / "missing", checkout / "plugins"])
    assert plugin_dirs.configured_dirs(plugin_dirs.AGENT_KEY) == [(checkout / "plugins").resolve()]
    (root / "config.yaml").write_text("fork: [not, a, mapping]\n")
    assert plugin_dirs.configured_dirs(plugin_dirs.AGENT_KEY) == []
    (root / "config.yaml").write_text(": : broken yaml {\n")
    assert plugin_dirs.configured_dirs(plugin_dirs.AGENT_KEY) == []
    assert _listed() is not None  # listing still works


# ── desktop half: the Webapp's desktop-plugins routes ─────────────────────────


def test_desktop_plugin_reaches_the_webapp_listing(root, checkout):
    """RED on dev: a checkout desktop plugin never reached ``desktop-plugins/`` without a hand copy."""
    from hermes_cli.web_routers import desktop_plugins as routes

    source = _desktop_plugin(checkout / "desktop-plugins", "fork-card", "export default 1\n")
    _write_fork_config(root, desktop_plugin_dirs=[checkout / "desktop-plugins"])
    _listed()
    app = routes.desktop_plugins_root()
    entries = {e["name"]: e for e in routes._list(str(app))["entries"]}
    assert entries["fork-card"]["isDirectory"] is True
    assert Path(os.readlink(app / "fork-card")) == source.resolve()
    read = routes._read(str(app / "fork-card" / "plugin.js"))
    assert read["text"] == "export default 1\n"


def test_hand_placed_desktop_plugin_is_never_replaced(root, checkout):
    _desktop_plugin(checkout / "desktop-plugins", "fork-card", "repo\n")
    _write_fork_config(root, desktop_plugin_dirs=[checkout / "desktop-plugins"])
    hand = _desktop_plugin(root / "desktop-plugins", "fork-card", "hand copy\n")
    _listed()
    assert not hand.is_symlink() and (hand / "plugin.js").read_text() == "hand copy\n"
