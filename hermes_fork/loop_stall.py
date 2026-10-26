"""Stack dump of every thread when the serve backend's event loop stalls (t_edf976ab).

Why: the loop heartbeat in ``hermes_cli/web_server.py`` logs "event loop stalled N s" only after the
stall has ended, and never says which thread or frame held the loop. The 2026-10-24 wedge
(t_5efd7328 / t_393a599c) was undiagnosable for that reason until a cgroup probe found the cause.

How: a tick on the running loop re-arms ``faulthandler.dump_traceback_later(timeout)`` every
``TICK_S`` seconds (cancel + arm). While the loop ticks, the timer never expires. When the loop stops
ticking for ``timeout`` seconds, faulthandler's C watchdog thread writes all thread stacks, without the
GIL and with the loop thread still stuck, to ``<HERMES_HOME>/logs/serve_loop_stall.log``. The first tick
after the stall relays the new dump text into the normal backend log, so ``agent.log`` carries it too.

Rate limit: after a dump the watchdog is left disarmed for ``COOLDOWN_S`` (default 5 min), so a
persistent stall cannot flood the log. The faulthandler timer cannot be rate limited from C, so the
tick simply does not re-arm it during the cooldown.

Seam: ``tui_gateway.loop_noise.install_loop_noise_filter(loop)`` is the one upstream call
``hermes_cli.web_server`` makes on the *running* loop at serve boot (it imports the name at call
time). :func:`install` wraps that function, so no extra anchor is needed in ``web_server.py``.
``tests/hermes_fork/test_loop_stall.py`` pins that upstream call site so a refactor cannot silently
disarm this.

Active only inside a systemd service (placement test, as in ``terminal_scope``). ``HERMES_FORK_LOOP_STALL_DUMP``:
``0/off/false/no`` disables, ``1/on/true/yes`` forces it on outside a service.
"""

from __future__ import annotations

import atexit
import faulthandler
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

ENABLE_ENV = "HERMES_FORK_LOOP_STALL_DUMP"
TIMEOUT_ENV = "HERMES_FORK_LOOP_STALL_TIMEOUT"
COOLDOWN_ENV = "HERMES_FORK_LOOP_STALL_COOLDOWN"
TIMEOUT_S = 10.0
TICK_S = 2.0
COOLDOWN_S = 300.0
LOG_NAME = "serve_loop_stall.log"
_OFF_VALUES = frozenset({"0", "off", "false", "no"})
_ON_VALUES = frozenset({"1", "on", "true", "yes"})
_MAX_FILE_BYTES = 2 * 1024 * 1024
_MAX_RELAY_BYTES = 64 * 1024
_WATCHDOG_ATTR = "_hermes_fork_loop_stall"


def _float_env(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, "").strip())
    except ValueError:
        return default
    return value if value > 0 else default


def active() -> bool:
    """Kill switch first, then explicit opt-in, else only inside a systemd service."""
    raw = os.environ.get(ENABLE_ENV, "").strip().lower()
    if raw in _OFF_VALUES:
        return False
    if raw in _ON_VALUES:
        return True
    from hermes_fork import terminal_scope

    return terminal_scope._service_unit() is not None


def _open_dump_file(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.stat().st_size > _MAX_FILE_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    return os.fdopen(fd, "ab", buffering=0)


class LoopStallWatchdog:
    """Re-arms the faulthandler timer from a loop tick; relays and rate-limits dumps."""

    def __init__(
        self,
        loop: Any,
        path: Path,
        *,
        timeout: float = TIMEOUT_S,
        tick: float = TICK_S,
        cooldown: float = COOLDOWN_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.loop = loop
        self.path = path
        self.timeout = timeout
        self.tick = tick
        self.cooldown = cooldown
        self._clock = clock
        self._file = _open_dump_file(path)
        self._size = os.fstat(self._file.fileno()).st_size
        self._last_tick = clock()
        self._quiet_until = 0.0
        self._armed = False
        self.dumps = 0

    def start(self) -> None:
        self._arm()
        self.loop.call_later(self.tick, self._on_tick)
        atexit.register(self.stop)

    def stop(self) -> None:
        if self._armed:
            faulthandler.cancel_dump_traceback_later()
            self._armed = False

    def _arm(self) -> None:
        faulthandler.cancel_dump_traceback_later()
        faulthandler.dump_traceback_later(self.timeout, repeat=False, file=self._file, exit=False)
        self._armed = True

    def _on_tick(self) -> None:
        now = self._clock()
        gap = now - self._last_tick
        self._last_tick = now
        try:
            self._relay_if_dumped(now, gap)
            if now >= self._quiet_until:
                self._arm()
            else:
                self.stop()
        except Exception:
            logger.debug("loop stall watchdog tick failed", exc_info=True)
        self.loop.call_later(self.tick, self._on_tick)

    def _relay_if_dumped(self, now: float, gap: float) -> None:
        size = os.fstat(self._file.fileno()).st_size
        if size <= self._size:
            return
        with open(self.path, "rb") as fh:
            fh.seek(self._size)
            text = fh.read(min(size - self._size, _MAX_RELAY_BYTES)).decode("utf-8", "replace")
        self.dumps += 1
        self._quiet_until = now + self.cooldown
        marker = f"--- event loop resumed after {gap:.1f}s without a tick (pid {os.getpid()}) ---\n"
        self._file.write(marker.encode())
        self._size = os.fstat(self._file.fileno()).st_size
        logger.warning(
            "event loop made no progress for %.1fs; thread stacks at the %.0fs mark (also in %s, "
            "further dumps paused %.0fs):\n%s",
            gap,
            self.timeout,
            self.path,
            self.cooldown,
            text.rstrip(),
        )


def start_for_loop(loop: Any, path: Optional[Path] = None, **kwargs: Any) -> Optional[LoopStallWatchdog]:
    """Arm the watchdog on *loop* (idempotent per loop). Call it from the loop's thread."""
    existing = getattr(loop, _WATCHDOG_ATTR, None)
    if existing is not None:
        return existing
    if path is None:
        from hermes_constants import get_hermes_home

        path = get_hermes_home() / "logs" / LOG_NAME
    kwargs.setdefault("timeout", _float_env(TIMEOUT_ENV, TIMEOUT_S))
    kwargs.setdefault("cooldown", _float_env(COOLDOWN_ENV, COOLDOWN_S))
    watchdog = LoopStallWatchdog(loop, path, **kwargs)
    watchdog.start()
    try:
        setattr(loop, _WATCHDOG_ATTR, watchdog)
    except (AttributeError, TypeError):  # pragma: no cover - exotic loop impls
        pass
    logger.info("event loop stall dump armed: >%.0fs stall writes thread stacks to %s", watchdog.timeout, path)
    return watchdog


_installed_pid: Optional[int] = None


def install() -> None:
    """Idempotent per process. Wraps ``tui_gateway.loop_noise.install_loop_noise_filter`` so the
    serve boot's call on the running loop also arms the watchdog. No-op outside a service."""
    global _installed_pid
    if _installed_pid == os.getpid() or not active():
        return
    _installed_pid = os.getpid()
    from tui_gateway import loop_noise

    upstream = loop_noise.install_loop_noise_filter
    if getattr(upstream, "_fork_loop_stall", False):
        return

    def install_loop_noise_filter(loop):
        upstream(loop)
        try:
            start_for_loop(loop)
        except Exception:
            logger.warning("event loop stall dump failed to arm", exc_info=True)

    install_loop_noise_filter._fork_loop_stall = True  # type: ignore[attr-defined]
    install_loop_noise_filter.__wrapped__ = upstream  # type: ignore[attr-defined]
    loop_noise.install_loop_noise_filter = install_loop_noise_filter
