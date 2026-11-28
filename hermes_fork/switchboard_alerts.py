"""Fork-owned client for the switchboard-alerts plugin store (T1).

The store, its locking and its contract belong to the plugin (Taznc/switchboard
``plugins/switchboard-alerts``, CONTRACT.md). Core never re-implements the file format: the plugin
registers its writer here when it loads (``register_writer``), and callers that may run before
plugin discovery (cron delivery, the human-input presenter) trigger discovery once.
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger(__name__)

TITLE_MAX = 200
BODY_MAX = 8000

_lock = threading.Lock()
_writer = None
_discovered = False


class SwitchboardUnavailable(RuntimeError):
    """The switchboard-alerts plugin (>= 0.3.0) is not installed or not enabled here."""


def register_writer(fn):
    """Called by switchboard-alerts >= 0.3.0 at ``register(ctx)``. ``fn`` has the signature of the
    plugin's ``store.append(title, body, level, session_id, *, topic=None, request=None)``."""
    global _writer
    with _lock:
        _writer = fn


def writer():
    global _discovered
    with _lock:
        fn, tried = _writer, _discovered
        _discovered = True
    if fn is None and not tried:
        try:
            from hermes_cli.plugins import discover_plugins
            discover_plugins()
        except Exception:
            log.debug("switchboard: plugin discovery failed", exc_info=True)
        with _lock:
            fn = _writer
    return fn


def write_alert(title, body="", level="info", *, session_id=None, topic=None, request=None):
    """Append one alert to this profile's store; returns the stored alert. Raises
    ``SwitchboardUnavailable`` when no writer is registered, ``ValueError`` on a bad field."""
    fn = writer()
    if fn is None:
        raise SwitchboardUnavailable("switchboard-alerts plugin (>= 0.3.0) is not installed or enabled")
    kwargs = {}
    if topic is not None:
        kwargs["topic"] = topic
    if request is not None:
        kwargs["request"] = request
    return fn(str(title or "")[:TITLE_MAX], str(body or "")[:BODY_MAX], level, session_id, **kwargs)
