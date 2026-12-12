"""The ``tui prompt accepted`` line names its process and code (installed from the
``gateway-fork-methods`` anchor, no upstream line touched), so gateway turns and
Desktop-SSH ``serve --isolated`` turns sharing ``agent.log`` can be told apart, and a
backend still on an old release shows it (2026-12-12: one ran 4+ days on 7a16310ed536
unnoticed)."""

from __future__ import annotations

import logging
import os
import re
import subprocess
import types

from hermes_fork import process_identity as pid_mod
from tests.tui_gateway.test_prompt_accept_logging import (  # noqa: F401 - fixtures
    _records,
    _session,
    turn_env,
    turn_stubs,
)
from tui_gateway import server


def test_release_tree_is_named_by_its_directory(tmp_path):
    release = tmp_path / ".hermes-releases" / "7a16310ed536"
    release.mkdir(parents=True)
    assert pid_mod.code_release(release) == "7a16310ed536"


def test_checkout_falls_back_to_head_sha(tmp_path):
    repo = tmp_path / "hermes-agent-next"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True,  # noqa: E731
                                    capture_output=True, text=True).stdout.strip()
    run("init", "-q", "-b", "dev")
    run("-c", "user.email=t@example.invalid", "-c", "user.name=t",
        "commit", "-q", "--allow-empty", "-m", "x")
    assert pid_mod.code_release(repo) == run("rev-parse", "HEAD")[:12]
    # A linked worktree (`.git` file -> gitdir, refs in the common dir), packed refs too.
    run("worktree", "add", "-q", "-b", "wt", str(tmp_path / "wt"))
    run("pack-refs", "--all")
    pid_mod.code_release.cache_clear()
    assert pid_mod.code_release(tmp_path / "wt") == run("rev-parse", "HEAD")[:12]


def test_unknown_when_neither(tmp_path):
    assert pid_mod.code_release(tmp_path) == "unknown"


def test_identity_is_pid_and_release(monkeypatch):
    monkeypatch.setattr(pid_mod, "code_release", lambda: "4338e2a6ce05")
    assert pid_mod.process_identity() == f"pid={os.getpid()} release=4338e2a6ce05"


def _record(msg, args):
    return logging.LogRecord("tui_gateway.server", logging.INFO, __file__, 1, msg, args, None)


def test_filter_tags_only_the_accepted_record_once(monkeypatch):
    monkeypatch.setattr(pid_mod, "code_release", lambda: "7a16310ed536")
    f = pid_mod.TurnLogIdentityFilter()
    accepted = _record("tui prompt accepted: ui_session=%s images=%d", ("u1", 0))
    assert f.filter(accepted) and f.filter(accepted)  # a second handler pass must not re-append
    assert accepted.getMessage() == f"tui prompt accepted: ui_session=u1 images=0 pid={os.getpid()} release=7a16310ed536"
    finished = _record("tui turn finished: ui_session=%s", ("u1",))
    assert f.filter(finished)
    assert finished.getMessage() == "tui turn finished: ui_session=u1"


def test_the_gateway_anchor_installed_it_once():
    # Only the import-time `gateway-fork-methods` seam installs on the real server logger;
    # no test in this module does.
    target = logging.getLogger(server.logger.name)
    assert sum(isinstance(f, pid_mod.TurnLogIdentityFilter) for f in target.filters) == 1


def test_install_is_idempotent():
    fake = types.SimpleNamespace(logger=logging.getLogger("test.process_identity.idempotent"))
    pid_mod.install(fake)
    pid_mod.install(fake)
    assert sum(isinstance(f, pid_mod.TurnLogIdentityFilter) for f in fake.logger.filters) == 1


def test_accepted_line_carries_pid_and_release(turn_env, caplog, monkeypatch):
    monkeypatch.setattr(pid_mod, "code_release", lambda: "7a16310ed536")
    agent = types.SimpleNamespace(
        session_id="agent-sid-1",
        run_conversation=lambda *a, **k: {"final_response": "done"},
        clear_interrupt=lambda: None,
    )
    with caplog.at_level(logging.INFO, logger="tui_gateway.server"):
        server._run_prompt_submit("rid", "ui-sid", _session(agent=agent, running=True), "hi")

    (accepted,) = _records(caplog, "tui prompt accepted")
    msg = accepted.getMessage()
    assert re.search(rf"images=0 pid={os.getpid()} release=7a16310ed536$", msg), msg
