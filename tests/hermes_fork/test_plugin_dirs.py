"""``hermes_fork.plugin_dirs``: plugins kept in a checkout reach every home with no symlink.

Live symptom (2026-12-06, ``fork-session-message``): the plugin sat in
``hermes-customizations/plugins`` and the fork code was released, but no chat had the tool until
someone ran ``ln -s .../fork-session-message ~/.hermes/plugins/`` (and ``profiles/<p>/plugins/``
per profile), and its Desktop half needed a hand copy into ``desktop-plugins/``. Discovery only
reads ``<home>/plugins``; activation (``serve_peers``) only reaches what discovery finds.

These tests run the REAL discovery sweep (``collect_directory_manifests`` through the
``fork-plugin-dirs`` anchor) and the REAL reconcile pass (``reconcile_desktop_halves_report``
through the ``fork-desktop-plugin-dirs`` anchor) on scratch homes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from hermes_cli.desktop_plugin_halves import INSTALL_ORIGIN, PACKAGE_MARKER, reconcile_desktop_halves_report
from hermes_cli.plugins_discovery import collect_directory_manifests, resolve_manifest_winners
from hermes_fork import plugin_dirs


def _agent_plugin(parent: Path, name: str, *, desktop: str | None = None) -> Path:
    folder = parent / name
    folder.mkdir(parents=True)
    (folder / "plugin.yaml").write_text(f"name: {name}\nversion: 0.1.0\ndescription: test\n")
    (folder / "__init__.py").write_text("def register(ctx):\n    pass\n")
    if desktop is not None:
        (folder / "desktop").mkdir()
        (folder / "desktop" / "plugin.js").write_text(desktop)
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
    from hermes_constants import get_default_hermes_root

    assert Path(get_default_hermes_root()).resolve() == home.resolve(), "scratch root not isolated"
    return home


@pytest.fixture
def checkout(tmp_path) -> Path:
    repo = tmp_path / "customizations"
    (repo / "plugins").mkdir(parents=True)
    (repo / "desktop-plugins").mkdir(parents=True)
    return repo


def _winners(home: Path | None = None) -> dict:
    return resolve_manifest_winners(collect_directory_manifests(home))


# ── agent half: discovery ─────────────────────────────────────────────────────


def test_no_config_changes_nothing(root, checkout):
    _agent_plugin(checkout / "plugins", "fork-new")
    assert "fork-new" not in _winners()
    assert plugin_dirs.configured_dirs(plugin_dirs.AGENT_KEY) == []


def test_new_checkout_plugin_is_discovered_without_a_symlink(root, checkout):
    """RED on dev: a plugin added to the checkout is invisible until linked into <home>/plugins."""
    source = _agent_plugin(checkout / "plugins", "fork-new")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    winner = _winners()["fork-new"]
    assert winner.source == "user"
    assert Path(winner.path).resolve() == source.resolve()
    assert not (root / "plugins" / "fork-new").exists()


def test_root_config_covers_every_profile(root, checkout, monkeypatch):
    """One root entry replaces the per-profile ``profiles/<p>/plugins/<name>`` symlinks."""
    _agent_plugin(checkout / "plugins", "fork-new")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    profile = root / "profiles" / "homelab"
    (profile / "plugins").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(profile))
    assert "fork-new" in _winners()


def test_root_plugins_dir_shared_with_profiles(root, monkeypatch):
    """``fork.plugin_dirs: [<root>/plugins]`` gives profiles the root's installs (hindsight,
    switchboard-alerts) — the other half of the profile symlinks."""
    _agent_plugin(root / "plugins", "shared-one")
    _write_fork_config(root, plugin_dirs=[root / "plugins"])
    profile = root / "profiles" / "coder"
    (profile / "plugins").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(profile))
    assert Path(_winners()["shared-one"].path).resolve() == (root / "plugins" / "shared-one").resolve()


def test_home_install_wins_over_checkout(root, checkout):
    _agent_plugin(checkout / "plugins", "dup")
    own = _agent_plugin(root / "plugins", "dup")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    assert Path(_winners()["dup"].path).resolve() == own.resolve()


def test_bad_entries_are_ignored(root, checkout):
    _write_fork_config(root, plugin_dirs=[checkout / "missing", checkout / "plugins"])
    (root / "config.yaml").write_text((root / "config.yaml").read_text())
    assert plugin_dirs.configured_dirs(plugin_dirs.AGENT_KEY) == [(checkout / "plugins").resolve()]
    (root / "config.yaml").write_text("fork: [not, a, mapping]\n")
    assert plugin_dirs.configured_dirs(plugin_dirs.AGENT_KEY) == []
    (root / "config.yaml").write_text(": : broken yaml {")
    assert plugin_dirs.configured_dirs(plugin_dirs.AGENT_KEY) == []


def test_discovered_plugin_still_needs_enable(root, checkout):
    """Discovery is not activation: plugins stay opt-in through ``plugins.enabled``."""
    from hermes_cli.plugins_discovery import _get_enabled_plugins

    _agent_plugin(checkout / "plugins", "fork-new")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    assert "fork-new" in _winners()
    assert "fork-new" not in (_get_enabled_plugins() or set())


# ── desktop half: the Webapp's reconcile pass ─────────────────────────────────


def test_cli_listing_sees_checkout_plugins_and_home_wins(root, checkout):
    """RED on dev: ``hermes plugins enable fork-new`` said "No plugin named" — the CLI lists
    plugins through its own scanner (``_discover_all_plugins``), not discovery's."""
    from hermes_cli import plugins_cmd

    source = _agent_plugin(checkout / "plugins", "fork-new")
    _agent_plugin(checkout / "plugins", "dup")
    own_dup = _agent_plugin(root / "plugins", "dup")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    rows = {row[5]: row for row in plugins_cmd._discover_all_plugins()}
    assert Path(rows["fork-new"][4]).resolve() == source.resolve()
    assert rows["fork-new"][3] == "user"
    assert Path(rows["dup"][4]).resolve() == own_dup.resolve()


def _app_root(root: Path) -> Path:
    app = root / "desktop-plugins"
    app.mkdir(exist_ok=True)
    return app


def test_standalone_desktop_plugin_published_without_marker(root, checkout):
    """RED on dev: a checkout desktop plugin never reaches ``desktop-plugins/`` without a copy/link."""
    _desktop_plugin(checkout / "desktop-plugins", "fork-card", "export default 1\n")
    _write_fork_config(root, desktop_plugin_dirs=[checkout / "desktop-plugins"])
    app = _app_root(root)
    report = reconcile_desktop_halves_report(root, app)
    target = app / "fork-card"
    assert (target / "plugin.js").read_text() == "export default 1\n"
    assert not target.is_symlink()
    # Standalone: no package marker (it would make the Desktop default it OFF as a package half).
    assert not (target / PACKAGE_MARKER).exists()
    origin = json.loads((target / INSTALL_ORIGIN).read_text())
    assert origin == {plugin_dirs.ORIGIN_KEY: str((checkout / "desktop-plugins" / "fork-card").resolve())}
    assert str(target) in report["touched"] and report["refused"] == []


def test_standalone_copy_follows_source_and_is_pruned(root, checkout):
    source = _desktop_plugin(checkout / "desktop-plugins", "fork-card", "v1\n")
    _write_fork_config(root, desktop_plugin_dirs=[checkout / "desktop-plugins"])
    app = _app_root(root)
    reconcile_desktop_halves_report(root, app)
    assert reconcile_desktop_halves_report(root, app)["touched"] == []  # current: no rewrite
    (source / "plugin.js").write_text("v2\n")
    reconcile_desktop_halves_report(root, app)
    assert (app / "fork-card" / "plugin.js").read_text() == "v2\n"
    (source / "plugin.js").unlink()
    source.rmdir()
    reconcile_desktop_halves_report(root, app)
    assert not (app / "fork-card").exists()


def test_hand_placed_plugin_is_never_replaced_or_pruned(root, checkout):
    _desktop_plugin(checkout / "desktop-plugins", "fork-card", "repo\n")
    _write_fork_config(root, desktop_plugin_dirs=[checkout / "desktop-plugins"])
    app = _app_root(root)
    hand = _desktop_plugin(app, "fork-card", "hand edited\n")
    reconcile_desktop_halves_report(root, app)
    assert (hand / "plugin.js").read_text() == "hand edited\n"
    assert not (hand / INSTALL_ORIGIN).exists()
    _write_fork_config(root, desktop_plugin_dirs=[])
    reconcile_desktop_halves_report(root, app)
    assert (hand / "plugin.js").read_text() == "hand edited\n"


def test_desktop_tree_with_a_link_is_refused(root, checkout, tmp_path):
    source = _desktop_plugin(checkout / "desktop-plugins", "fork-card", "x\n")
    (tmp_path / "secret").write_text("s")
    os.symlink(tmp_path / "secret", source / "leak")
    _write_fork_config(root, desktop_plugin_dirs=[checkout / "desktop-plugins"])
    app = _app_root(root)
    report = reconcile_desktop_halves_report(root, app)
    assert not (app / "fork-card").exists()
    assert [entry["name"] for entry in report["refused"]] == ["fork-card"]


def test_agent_package_desktop_half_from_plugin_dir(root, checkout):
    """A checkout package with ``desktop/`` goes through upstream's unified-package copy (marker)."""
    _agent_plugin(checkout / "plugins", "fork-pkg", desktop="pkg\n")
    _write_fork_config(root, plugin_dirs=[checkout / "plugins"])
    app = _app_root(root)
    reconcile_desktop_halves_report(root, app)
    assert (app / "fork-pkg" / "plugin.js").read_text() == "pkg\n"
    assert json.loads((app / "fork-pkg" / PACKAGE_MARKER).read_text())["package"] == "fork-pkg"


def test_home_package_keeps_precedence(root, checkout):
    _agent_plugin(root / "plugins", "fork-pkg", desktop="home\n")
    _desktop_plugin(checkout / "desktop-plugins", "fork-pkg", "checkout\n")
    _write_fork_config(root, desktop_plugin_dirs=[checkout / "desktop-plugins"])
    app = _app_root(root)
    reconcile_desktop_halves_report(root, app)
    assert (app / "fork-pkg" / "plugin.js").read_text() == "home\n"


def test_reconcile_without_config_is_upstream_behaviour(root, checkout):
    _desktop_plugin(checkout / "desktop-plugins", "fork-card", "x\n")
    app = _app_root(root)
    assert reconcile_desktop_halves_report(root, app) == {"touched": [], "refused": []}
    assert list(app.iterdir()) == []
