"""One process-wide HTTP listener for Mattermost interactive callbacks.

Mattermost posts a button/menu click to the action's ``integration.url`` with the action's
``context``, and a dialog submission to the dialog's ``url`` with its ``state``. Every card
registers a *target* here and gets ``(handle, token)``: the token is a 192-bit secret that only
travels inside the context/state the Mattermost server echoes back (the server strips
``integration`` before a post reaches clients), so a request that cannot name both is refused
before any card code runs. Targets do the per-card checks (post id, clicking user).

Multiplexed profiles share the one listener; each target is bound to the adapter (bot) that
posted its card, so a bot only ever answers its own cards. Nothing starts on import: the
listener starts on the gateway loop the first time a configured turn needs it.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import threading
import time
from typing import Any

log = logging.getLogger(__name__)

ACTION_PATH = "/hermes/mattermost/action"
DIALOG_PATH = "/hermes/mattermost/dialog"
MAX_BODY = 64 * 1024
RETRY_SECONDS = 60.0
INACTIVE = "This card is no longer active."

_lock = threading.Lock()
_targets: dict[str, tuple[str, Any]] = {}
_listener: dict[str, Any] | None = None


def register(target) -> tuple[str, str]:
    """Register a callback target; returns ``(handle, token)`` to embed in context/state."""
    handle, token = secrets.token_urlsafe(12), secrets.token_urlsafe(24)
    with _lock:
        _targets[handle] = (token, target)
    return handle, token


def unregister(handle: str) -> None:
    with _lock:
        _targets.pop(handle, None)


def lookup(handle: Any, token: Any):
    """The target for a verified ``(handle, token)`` pair, else None."""
    if not isinstance(handle, str) or not isinstance(token, str):
        return None
    with _lock:
        entry = _targets.get(handle)
    if entry is None or not hmac.compare_digest(entry[0].encode(), token.encode()):
        return None
    return entry[1]


async def dispatch(kind: str, body: Any) -> dict:
    """The JSON reply for one callback. ``kind`` is ``action`` or ``dialog``."""
    if not isinstance(body, dict):
        return {"error": {"message": "Malformed request."}}
    if kind == "action":
        context = body.get("context")
        context = context if isinstance(context, dict) else {}
        target = lookup(context.get("h"), context.get("t"))
        if target is None:
            return {"ephemeral_text": INACTIVE}
        return await target.on_action(body, context) or {}
    try:
        state = json.loads(body.get("state") or "")
    except (TypeError, ValueError):
        state = None
    state = state if isinstance(state, dict) else {}
    target = lookup(state.get("h"), state.get("t"))
    if target is None:
        return {} if body.get("cancelled") else {"error": INACTIVE}
    return await target.on_dialog(body, state) or {}


async def _serve(request, kind):
    from aiohttp import web
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": {"message": "Malformed request."}}, status=400)
    try:
        reply = await dispatch(kind, body)
    except Exception:
        log.exception("Mattermost %s callback failed", kind)
        reply = {"ephemeral_text": "Hermes could not process that."}
    return web.json_response(reply)


async def ensure_listener(settings) -> str | None:
    """Start the listener once per process on the running loop; the public base URL, or None
    when callbacks are not configured or the listener cannot serve this configuration."""
    global _listener
    if not settings or not settings.get("callback_url") or not settings.get("port"):
        return None
    key = (settings["host"], settings["port"])
    current = _listener
    if current is not None and not (current.get("failed") and time.monotonic() >= current["retry_at"]):
        if current["key"] != key:
            log.warning("Mattermost callback listener already serves %s:%s; a profile asked for %s:%s",
                        *current["key"], *key)
            return None
        if current.get("failed"):
            return None
        await asyncio.shield(current["ready"])
        return settings["callback_url"] if current["ready"].result() else None
    loop = asyncio.get_running_loop()
    ready = loop.create_future()
    _listener = {"key": key, "ready": ready, "loop": loop}
    try:
        from aiohttp import web
        app = web.Application(client_max_size=MAX_BODY)

        async def action(request):
            return await _serve(request, "action")

        async def dialog(request):
            return await _serve(request, "dialog")

        app.router.add_post(ACTION_PATH, action)
        app.router.add_post(DIALOG_PATH, dialog)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, key[0], key[1]).start()
    except Exception as exc:
        log.warning("Mattermost callback listener could not start on %s:%s (%s); cards fall back to "
                    "typed replies", key[0], key[1], type(exc).__name__)
        _listener = {"key": key, "failed": True, "retry_at": time.monotonic() + RETRY_SECONDS}
        ready.set_result(False)
        return None
    _listener["runner"] = runner
    ready.set_result(True)
    log.info("Mattermost callback listener serving %s:%s", key[0], key[1])
    return settings["callback_url"]


async def stop_listener() -> None:
    """Tests and shutdown: stop the listener and forget every target."""
    global _listener
    current, _listener = _listener, None
    if current is not None and current.get("runner") is not None:
        await current["runner"].cleanup()
    with _lock:
        _targets.clear()
