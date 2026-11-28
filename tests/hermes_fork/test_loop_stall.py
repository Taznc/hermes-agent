"""``hermes_fork.loop_stall``: all-thread stack dump while the serve event loop is stalled (t_edf976ab)."""

from __future__ import annotations

import asyncio
import inspect
import subprocess
import sys
import textwrap
import time
from pathlib import Path


from hermes_fork import loop_stall as ls

REPO = Path(__file__).resolve().parents[2]


def _run(script: str, timeout: float = 60.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


PRELUDE = f"""
import asyncio, logging, sys, time
from pathlib import Path
sys.path.insert(0, {str(REPO)!r})
from hermes_fork import loop_stall as ls
logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="LOG %(levelname)s %(message)s")
"""


def test_stall_dumps_stuck_frame_to_file_and_log(tmp_path):
    out = tmp_path / "stall.log"
    proc = _run(
        PRELUDE
        + f"""
def stuck_in_blocking_call():
    time.sleep(2.5)

async def main():
    loop = asyncio.get_running_loop()
    wd = ls.start_for_loop(loop, Path({str(out)!r}), timeout=1.0, tick=0.2, cooldown=60)
    await asyncio.sleep(1.5)            # healthy: ticks re-arm, nothing fires
    assert wd.dumps == 0
    assert not Path({str(out)!r}).read_text()
    stuck_in_blocking_call()            # stall the loop thread longer than the timeout
    await asyncio.sleep(0.6)            # first tick relays the dump
    print("DUMPS", wd.dumps)

asyncio.run(main())
"""
    )
    assert proc.returncode == 0, proc.stderr
    dump = out.read_text()
    assert "stuck_in_blocking_call" in dump
    assert "Thread 0x" in dump or "Current thread" in dump
    assert "DUMPS 1" in proc.stdout
    assert "LOG WARNING event loop made no progress" in proc.stdout
    assert "stuck_in_blocking_call" in proc.stdout  # relayed into the normal log


def test_healthy_loop_never_fires(tmp_path):
    out = tmp_path / "stall.log"
    proc = _run(
        PRELUDE
        + f"""
async def main():
    wd = ls.start_for_loop(asyncio.get_running_loop(), Path({str(out)!r}), timeout=0.8, tick=0.1, cooldown=60)
    await asyncio.sleep(3.0)            # 3.7x the timeout, many re-arms
    print("DUMPS", wd.dumps)

asyncio.run(main())
"""
    )
    assert proc.returncode == 0, proc.stderr
    assert "DUMPS 0" in proc.stdout
    assert out.read_text() == ""


def test_rate_limited_and_rearms_after_cooldown(tmp_path):
    out = tmp_path / "stall.log"
    proc = _run(
        PRELUDE
        + f"""
def stall_one():
    time.sleep(1.3)
def stall_two():
    time.sleep(1.3)
def stall_three():
    time.sleep(1.3)

async def main():
    wd = ls.start_for_loop(asyncio.get_running_loop(), Path({str(out)!r}), timeout=0.6, tick=0.1, cooldown=2.5)
    await asyncio.sleep(0.3)
    stall_one()
    await asyncio.sleep(0.3)            # relay -> cooldown starts
    stall_two()                         # inside the cooldown: must NOT dump
    await asyncio.sleep(0.3)
    print("DUMPS_AFTER_COOLDOWN_STALL", wd.dumps)
    await asyncio.sleep(2.6)            # cooldown over, re-armed from a tick
    stall_three()
    await asyncio.sleep(0.3)
    print("DUMPS_FINAL", wd.dumps)

asyncio.run(main())
"""
    )
    assert proc.returncode == 0, proc.stderr
    assert "DUMPS_AFTER_COOLDOWN_STALL 1" in proc.stdout
    assert "DUMPS_FINAL 2" in proc.stdout
    dump = out.read_text()
    assert "stall_one" in dump and "stall_three" in dump
    assert "stall_two" not in dump


def test_rearm_is_cancel_then_arm(tmp_path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(ls.faulthandler, "cancel_dump_traceback_later", lambda: calls.append("cancel"))
    monkeypatch.setattr(
        ls.faulthandler, "dump_traceback_later", lambda t, **kw: calls.append(("arm", t, kw["repeat"]))
    )

    class FakeLoop:
        def call_later(self, *_a):
            calls.append("call_later")

    wd = ls.LoopStallWatchdog(FakeLoop(), tmp_path / "s.log", timeout=10.0, tick=2.0, cooldown=300.0)
    wd._arm()
    wd._on_tick()
    assert calls == ["cancel", ("arm", 10.0, False), "cancel", ("arm", 10.0, False), "call_later"]
    wd._file.close()


def test_active_gates(monkeypatch):
    from hermes_fork import terminal_scope

    monkeypatch.delenv(ls.ENABLE_ENV, raising=False)
    monkeypatch.setattr(terminal_scope, "_service_unit", lambda: None)
    assert ls.active() is False  # off by default outside a service
    monkeypatch.setattr(terminal_scope, "_service_unit", lambda: "hermes-webdesktop-backend.service")
    assert ls.active() is True
    monkeypatch.setenv(ls.ENABLE_ENV, "off")
    assert ls.active() is False  # kill switch wins
    monkeypatch.setattr(terminal_scope, "_service_unit", lambda: None)
    monkeypatch.setenv(ls.ENABLE_ENV, "1")
    assert ls.active() is True  # explicit opt-in outside a service


def test_install_wraps_loop_noise_filter_and_arms(tmp_path, monkeypatch):
    from tui_gateway import loop_noise

    original = loop_noise.install_loop_noise_filter
    monkeypatch.setattr(ls, "_installed_pid", None)
    monkeypatch.setenv(ls.ENABLE_ENV, "1")
    monkeypatch.setattr(ls, "start_for_loop", lambda loop: armed.append(loop))
    armed: list = []
    monkeypatch.setattr(loop_noise, "install_loop_noise_filter", original)  # restored on teardown
    ls.install()
    ls.install()  # idempotent
    wrapped = loop_noise.install_loop_noise_filter
    assert wrapped is not original and wrapped.__wrapped__ is original

    async def go():
        loop = asyncio.get_running_loop()
        wrapped(loop)
        return loop

    loop = asyncio.run(go())
    assert armed == [loop]
    assert getattr(loop, "_hermes_noise_filter_installed", False)  # upstream behaviour kept


def test_install_noop_when_inactive(monkeypatch):
    from tui_gateway import loop_noise

    original = loop_noise.install_loop_noise_filter
    monkeypatch.setattr(ls, "_installed_pid", None)
    monkeypatch.setenv(ls.ENABLE_ENV, "0")
    ls.install()
    assert loop_noise.install_loop_noise_filter is original


def test_registry_seam_and_upstream_call_site_pinned():
    """The wrap only works while serve boot calls ``loop_noise.install_loop_noise_filter`` on the
    running loop, importing the name at call time, and the fork seam calls ``install``."""
    from hermes_cli import web_server

    src = inspect.getsource(web_server)
    assert "from tui_gateway.loop_noise import install_loop_noise_filter" in src
    assert "install_loop_noise_filter(asyncio.get_running_loop())" in src
    from hermes_fork.gateway import registry

    assert "hermes_fork.loop_stall" in inspect.getsource(registry._install_gateway_seams)
