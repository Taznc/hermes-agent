"""A HERMES_HOME nested deep under the native home is its own root (fork anchor ``hermes-root-nested-home``).

Hermes points TMPDIR at ``<home>/cache/scratch``, so pytest's ``tmp_path`` lives under the native
home. Upstream's ``_hermes_root_of`` collapsed every path under ``~/.hermes`` to ``~/.hermes``, so a
fixture's sandboxed ``HERMES_HOME`` resolved ``kanban_home()`` to the LIVE home: plugin tests wrote
boards, cards and a pause-all file into the real Kanban fleet (2026-11-29).

Every test uses a fake native home under ``tmp_path``; the real one is never read or written.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import hermes_constants
from hermes_cli.kanban_db import kanban_home
from hermes_constants import get_default_hermes_root, hermes_root_for_environment


@pytest.fixture()
def native(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "user" / ".hermes"
    (home / "profiles" / "foo").mkdir(parents=True)
    monkeypatch.setattr(hermes_constants, "_get_platform_default_hermes_home", lambda: home)
    monkeypatch.delenv("HERMES_KANBAN_HOME", raising=False)
    return home


def _root(monkeypatch, hermes_home: Path) -> Path:
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    return get_default_hermes_root()


def test_sandbox_home_under_native_scratch_is_its_own_root(native, monkeypatch):
    sandbox = native / "cache" / "scratch" / "pytest-of-hermes" / "pytest-1" / "t0" / ".hermes"
    sandbox.mkdir(parents=True)
    assert _root(monkeypatch, sandbox) == sandbox
    assert kanban_home() == sandbox


def test_profile_of_a_nested_sandbox_root_resolves_to_that_root(native, monkeypatch):
    sandbox = native / "profiles" / "coder" / "cache" / "scratch" / "x" / ".hermes"
    profile = sandbox / "profiles" / "worker"
    profile.mkdir(parents=True)
    assert _root(monkeypatch, profile) == sandbox
    assert kanban_home() == sandbox


def test_native_home_and_its_direct_profiles_keep_the_native_root(native, monkeypatch):
    assert _root(monkeypatch, native) == native
    assert _root(monkeypatch, native / "profiles" / "foo") == native
    # A profile dir that does not exist yet (``profile create`` staging) is still native mode.
    assert _root(monkeypatch, native / "profiles" / ".new.staging-42") == native
    monkeypatch.delenv("HERMES_HOME")
    assert get_default_hermes_root() == native


@pytest.mark.platforms("posix")
def test_symlinked_native_home_is_unchanged(tmp_path, monkeypatch):
    """``~/.hermes -> ~/.hermes-next``: the real target and its profiles answer the symlink root."""
    real = tmp_path / "user" / ".hermes-next"
    (real / "profiles" / "coder").mkdir(parents=True)
    link = tmp_path / "user" / ".hermes"
    link.symlink_to(real)
    monkeypatch.setattr(hermes_constants, "_get_platform_default_hermes_home", lambda: link)
    monkeypatch.delenv("HERMES_KANBAN_HOME", raising=False)

    assert _root(monkeypatch, real) == link
    assert _root(monkeypatch, real / "profiles" / "coder") == link
    assert _root(monkeypatch, link / "profiles" / "coder") == link
    sandbox = real / "profiles" / "coder" / "cache" / "scratch" / "s" / ".hermes"
    sandbox.mkdir(parents=True)
    assert _root(monkeypatch, sandbox) == sandbox
    assert kanban_home() == sandbox


def test_custom_roots_outside_native_are_unchanged(native, tmp_path, monkeypatch):
    docker = tmp_path / "opt" / "data"
    (docker / "profiles" / "coder").mkdir(parents=True)
    assert _root(monkeypatch, docker) == docker
    assert _root(monkeypatch, docker / "profiles" / "coder") == docker


@pytest.mark.platforms("posix")
def test_root_for_another_environment_applies_the_same_rule(tmp_path):
    user = tmp_path / "user"
    native = user / ".hermes"
    sandbox = native / "cache" / "scratch" / "x" / ".hermes"
    assert hermes_root_for_environment({"HOME": str(user), "HERMES_HOME": str(sandbox)}) == sandbox
    assert hermes_root_for_environment({"HOME": str(user), "HERMES_HOME": str(native / "profiles" / "a")}) == native
    assert hermes_root_for_environment({"HOME": str(user), "HERMES_HOME": "~/.hermes"}) == native
