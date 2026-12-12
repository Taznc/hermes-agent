"""Kanban worker scopes join ``kanban.worker_slice``; nothing else changes.

``hermes_fork.kanban.worker_slice`` via the ``worker-slice`` FORK ANCHOR in
``_default_spawn``. The slice is the user unit the infra repo's Ansible role ``hermes``
installs (``hermes-workers.slice``, aggregate MemoryHigh/MemoryMax); the per-scope
``TimeoutStopSec=30s`` matches the role's ``hermes_workers_scope_timeout_stop_sec``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from hermes_fork.kanban.worker_slice import place_in_slice, with_slice
from gateway.systemd_scope import _systemd_scope_argv

SLICE = "hermes-workers.slice"
WORKER = [sys.executable, "-P", "-m", "hermes_cli.kanban_worker_client"]


def _scope_argv() -> list[str]:
    """The exact argv upstream's restart-safe wrapper builds for a Kanban worker."""
    return _systemd_scope_argv("/usr/bin/systemd-run", "hermes-worker-kanban-t_x-run-7", *WORKER)


@pytest.fixture
def config(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    def write(body: str) -> None:
        (home / "config.yaml").write_text(body, encoding="utf-8")

    return write


def test_slice_and_stop_grace_go_right_after_user_scope():
    argv = _scope_argv()
    placed = with_slice(argv, SLICE)

    assert placed[:6] == [
        "/usr/bin/systemd-run", "--user", "--scope",
        f"--slice={SLICE}", "--property", "TimeoutStopSec=30s",
    ]
    # Everything upstream built survives in order, the worker command included.
    assert placed[6:] == argv[3:]
    assert placed[placed.index("--") + 1:] == WORKER
    assert "--property" in placed and "MemoryMax=" in " ".join(placed)


def test_unset_config_is_a_byte_identical_noop(config):
    config("kanban:\n  dispatch_start_budget: 2\n")
    argv = _scope_argv()
    assert place_in_slice(argv) == argv


@pytest.mark.parametrize("value", ['""', "null", "42", "not-a-slice", "'evil.slice --property=x'"])
def test_empty_or_invalid_slice_leaves_argv_alone(config, value):
    config(f"kanban:\n  worker_slice: {value}\n")
    argv = _scope_argv()
    assert place_in_slice(argv) == argv


def test_configured_slice_is_read_from_config_yaml(config):
    config(f"kanban:\n  worker_slice: {SLICE}\n")
    placed = place_in_slice(_scope_argv())
    assert placed[3] == f"--slice={SLICE}"


def test_never_double_wraps_or_overrides_an_existing_slice():
    once = with_slice(_scope_argv(), SLICE)
    assert with_slice(once, SLICE) == once
    assert once.count("--scope") == 1
    assert sum(a.startswith("--slice") for a in once) == 1

    pinned = [*_scope_argv()[:3], "--slice", "other.slice", *_scope_argv()[3:]]
    assert with_slice(pinned, SLICE) == pinned


@pytest.mark.parametrize("argv", [
    WORKER,  # in-process dispatch: not under a managed gateway, no scope at all
    ["/usr/bin/systemd-run", "--user", "--unit", "x", "--", *WORKER],  # not a scope
    ["/usr/bin/systemd-run", "--scope", "--", *WORKER],  # system manager, not --user
    [],
])
def test_non_scope_launches_pass_through(argv):
    assert with_slice(argv, SLICE) == argv


def _spawned_argv(monkeypatch, tmp_path, config_body: str, scoped: bool) -> list[str]:
    """argv ``_default_spawn`` hands to Popen; *scoped* simulates a managed-gateway dispatcher."""
    import subprocess

    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_dispatch as kbd

    home = tmp_path / ".hermes"
    (home / "profiles" / "elias").mkdir(parents=True)
    (home / "config.yaml").write_text(config_body, encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    if scoped:
        monkeypatch.setattr(kbd, "_restart_safe_worker_argv", lambda task, cmd: _systemd_scope_argv(
            "/usr/bin/systemd-run", f"hermes-worker-kanban-{task.id}-run-{task.current_run_id}", *cmd))
    else:  # in-process dispatch (no managed gateway), independent of the host running the test
        monkeypatch.setattr(kbd, "_restart_safe_worker_argv", lambda task, cmd: cmd)
    captured: list[list[str]] = []

    class FakeProc:
        pid = 4242

    def fake_popen(cmd, *args, **kwargs):
        captured.append(list(cmd))
        return FakeProc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    task = kb.Task(
        id="t_slice", title="slice", body=None, assignee="elias", status="running", priority=0,
        created_by="test", created_at=1, started_at=None, completed_at=None, workspace_kind="dir",
        workspace_path=None, claim_lock="lock", claim_expires=None, tenant=None, current_run_id=7,
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    kbd._default_spawn(task, str(workspace))
    return captured[0]


@pytest.mark.parametrize("scoped", [True, False])
def test_spawn_site_unset_slice_leaves_worker_argv_unchanged(monkeypatch, tmp_path, scoped):
    argv = _spawned_argv(monkeypatch, tmp_path, "{}\n", scoped)
    assert not any(a.startswith("--slice") for a in argv)
    assert "TimeoutStopSec=30s" not in argv
    assert (argv[:3] == ["/usr/bin/systemd-run", "--user", "--scope"]) is scoped


def test_spawn_site_puts_a_scoped_worker_in_the_configured_slice(monkeypatch, tmp_path):
    argv = _spawned_argv(monkeypatch, tmp_path, f"kanban:\n  worker_slice: {SLICE}\n", scoped=True)
    assert argv[:6] == [
        "/usr/bin/systemd-run", "--user", "--scope",
        f"--slice={SLICE}", "--property", "TimeoutStopSec=30s",
    ]
    assert argv[-3:] == ["-P", "-m", "hermes_cli.kanban_worker_client"]


def test_spawn_site_leaves_an_unscoped_worker_alone_even_with_a_slice(monkeypatch, tmp_path):
    argv = _spawned_argv(monkeypatch, tmp_path, f"kanban:\n  worker_slice: {SLICE}\n", scoped=False)
    assert not any(a.startswith("--slice") for a in argv)
    assert argv[-3:] == ["-P", "-m", "hermes_cli.kanban_worker_client"]


def test_a_worker_arg_named_slice_does_not_count_as_pinned():
    argv = _systemd_scope_argv("/usr/bin/systemd-run", "u", sys.executable, "--slice=foo.slice")
    assert with_slice(argv, SLICE)[3] == f"--slice={SLICE}"
