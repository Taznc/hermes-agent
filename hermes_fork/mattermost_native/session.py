"""Per-turn Mattermost prompt channel and the card helper native presenters build on.

``bind`` runs at the start of every gateway turn (``human_input_bridge.installers``) in the owning
profile's scope. On a Mattermost turn it stores a :class:`Route` on the agent; ``PluginUI`` then
sends that turn's ``ui.request(kind, ...)`` to the presenter a plugin registered for ``kind``
(``register_presenter``), instead of returning None (which made ``ask`` fall back to clarify).

A presenter runs on the agent thread and drives a :class:`Card`: post into the asking thread,
rewrite it, open interactive dialogs, and wait. ``Card.wait`` waits on a pending
``tools.clarify_gateway`` entry for the session, so the gateway's existing typed-reply intercept
delivers the user's next message in the thread to the card (the typed fallback works with or
without callbacks), ``/stop`` and ``/new`` cancel it, and button callbacks wake it.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from typing import Any, Callable

from hermes_fork.mattermost_native import callbacks

log = logging.getLogger(__name__)

_ATTR = "_fork_mattermost_route"
_presenters: dict[str, Callable] = {}
SIGNAL = "\x00mattermost-card"


def register_presenter(kind: str, presenter: Callable) -> None:
    """``presenter(route, payload, timeout) -> dict | None`` answers ``ui.request(kind, ...)``."""
    _presenters[kind] = presenter


def unregister_presenter(kind: str, presenter: Callable | None = None) -> None:
    if presenter is None or _presenters.get(kind) is presenter:
        _presenters.pop(kind, None)


def _is_mattermost(turn) -> bool:
    platform = getattr(getattr(getattr(turn, "_ctx", None), "source", None), "platform", None)
    return str(getattr(platform, "value", platform) or "").lower() == "mattermost"


def bind(turn, agent, config=None):
    """Installer entry: route this Mattermost turn's plugin UI requests to native cards."""
    if agent is None or not _is_mattermost(turn):
        return None
    adapter = getattr(turn._ctx, "_status_adapter", None)
    if adapter is None or not callable(getattr(adapter, "_api", None)):
        return None
    from hermes_fork.config import mattermost_native
    try:
        if config is None:
            from hermes_cli.config import load_config_readonly
            config = load_config_readonly()
        settings = mattermost_native(config)
    except ValueError as exc:
        log.warning("fork.mattermost_native ignored: %s", exc)
        return None
    if settings is None:
        return None
    # The approval card runs on the adapter's loop, outside any profile scope: hand it the settings.
    adapter._fork_mm_native = settings
    route = Route(turn, agent, adapter, settings)
    setattr(agent, _ATTR, route)
    return route


def release(agent, route) -> None:
    if route is not None and getattr(agent, _ATTR, None) is route:
        setattr(agent, _ATTR, None)


def route_for(agent):
    route = getattr(agent, _ATTR, None)
    return route if isinstance(route, Route) else None


async def create_post(adapter, chat_id: str, metadata, message: str, attachments: list | None = None,
                      file_ids: list | None = None) -> dict:
    """Post into the same place the adapter's own replies go (thread root resolved like ``send``)."""
    payload: dict[str, Any] = {"channel_id": chat_id, "message": message,
                               "props": {"attachments": attachments or [], "disable_mentions": True}}
    if file_ids:
        payload["file_ids"] = list(file_ids)
    if getattr(adapter, "_reply_mode", "") == "thread" and isinstance(metadata, dict):
        candidate = metadata.get("thread_id") or metadata.get("root_id")
        if candidate:
            payload["root_id"] = await adapter._resolve_root_id(str(candidate))
    return await adapter._api_post("posts", payload) or {}


async def patch_post(adapter, post_id: str, message: str, attachments: list | None = None) -> bool:
    payload = {"message": message, "props": {"attachments": attachments or [], "disable_mentions": True}}
    return bool(await adapter._api("PUT", f"posts/{post_id}/patch", payload))


def action_id(name: str) -> str:
    """Mattermost action ids are letters and digits only, unique within a post: separators become
    ``x`` so ``p1.11`` and ``p11.1`` stay distinct."""
    return re.sub(r"[^A-Za-z0-9]", "x", name) or "action"


class Route:
    """One Mattermost turn: its adapter, chat, thread, asker and gateway loop."""

    def __init__(self, turn, agent, adapter, settings):
        ctx = turn._ctx
        self._turn = turn
        self.agent = agent
        self.adapter = adapter
        self.settings = settings
        self.chat_id = ctx._status_chat_id
        self.metadata = ctx._status_thread_metadata
        self.session_key = ctx.session_key or ""
        self.user_id = str(getattr(ctx.source, "user_id", "") or "")

    def request(self, kind, payload, timeout):
        presenter = _presenters.get(kind)
        if presenter is None:
            return None
        return presenter(self, payload, timeout)

    def run(self, coro, timeout: float = 30.0):
        """Run ``coro`` on the gateway loop from the agent thread and return its result."""
        future = self._turn._schedule(coro, "Mattermost card call failed to schedule")
        if future is None:
            raise RuntimeError("gateway loop unavailable")
        return future.result(timeout=timeout)

    def card(self, target) -> Card:
        card = Card(self, target)
        try:
            card.base_url = self.run(callbacks.ensure_listener(self.settings), timeout=10)
        except Exception as exc:
            log.warning("Mattermost callback listener unavailable (%s); typed replies only", type(exc).__name__)
        return card


class Card:
    """One interactive post. ``target`` receives verified callbacks:
    ``async on_action(card, body, action, context)`` and
    ``async on_dialog(card, body, kind, submission)``; both return the Mattermost reply dict."""

    def __init__(self, route: Route, target):
        self.route, self.adapter, self.target = route, route.adapter, target
        self.handle, self.token = callbacks.register(self)
        self.base_url: str | None = None
        self.post_id: str | None = None
        self._signal = threading.Event()
        self._lock = threading.Lock()
        self._clarify_id: str | None = None
        self.closed = False

    @property
    def interactive(self) -> bool:
        return bool(self.base_url)

    def button(self, action: str, name: str, style: str = "default", **extra) -> dict:
        return {"id": action_id(action), "type": "button", "name": name, "style": style,
                "integration": {"url": f"{self.base_url}{callbacks.ACTION_PATH}",
                                "context": {"h": self.handle, "t": self.token, "a": action, **extra}}}

    def menu(self, action: str, name: str, options: list[tuple[str, str]]) -> dict:
        return {"id": action_id(action), "type": "select", "name": name,
                "options": [{"text": text, "value": value} for text, value in options],
                "integration": {"url": f"{self.base_url}{callbacks.ACTION_PATH}",
                                "context": {"h": self.handle, "t": self.token, "a": action}}}

    # -- posting (agent thread) ------------------------------------------------------------------

    def post(self, message: str, attachments: list, files=()) -> str | None:
        """Post the card. Images go in their own post just above it: a callback ``update`` rewrites
        the card post and is not guaranteed to keep its files."""
        async def go():
            file_ids = []
            for data, name, content_type in files:
                file_id = await self.adapter._upload_file(self.route.chat_id, data, name, content_type)
                if file_id:
                    file_ids.append(file_id)
            if file_ids:
                await create_post(self.adapter, self.route.chat_id, self.route.metadata, "", None, file_ids)
            return await create_post(self.adapter, self.route.chat_id, self.route.metadata, message, attachments)
        data = self.route.run(go(), timeout=90)
        self.post_id = data.get("id") or None
        return self.post_id

    def update_sync(self, message: str, attachments: list | None = None) -> bool:
        try:
            return self.route.run(self.update(message, attachments))
        except Exception:
            log.debug("Mattermost card update failed", exc_info=True)
            return False

    async def update(self, message: str, attachments: list | None = None) -> bool:
        if not self.post_id:
            return False
        return await patch_post(self.adapter, self.post_id, message, attachments)

    def reply(self, text: str) -> None:
        """A short plain post in the asking thread (typed-reply hints)."""
        try:
            self.route.run(self.adapter.send(self.route.chat_id, text, metadata=self.route.metadata))
        except Exception:
            log.debug("Mattermost card reply failed", exc_info=True)

    async def open_dialog(self, trigger_id: str, kind: str, dialog: dict) -> bool:
        if not trigger_id or not self.base_url:
            return False
        state = json.dumps({"h": self.handle, "t": self.token, "k": kind})
        body = {"trigger_id": trigger_id, "url": f"{self.base_url}{callbacks.DIALOG_PATH}",
                "dialog": {**dialog, "callback_id": self.handle, "state": state, "notify_on_cancel": False}}
        return bool(await self.adapter._api_post("actions/dialogs/open", body))

    # -- waiting (agent thread) ------------------------------------------------------------------

    def wait(self, timeout: float | None, prompt: str = "") -> tuple[str, str | None]:
        """``("signal", None)`` when a callback called :meth:`signal`, ``("text", reply)`` for a
        typed reply in the session, ``("timeout", None)`` or ``("cancelled", None)``."""
        from tools import clarify_gateway as clarify
        deadline = None if timeout is None else time.monotonic() + timeout
        if self._signal.is_set():
            self._signal.clear()
            return "signal", None
        remaining = 0.0 if deadline is None else deadline - time.monotonic()
        if deadline is not None and remaining <= 0:
            return "timeout", None
        clarify_id = f"mm{uuid.uuid4().hex[:10]}"
        clarify.register(clarify_id, self.route.session_key, prompt or "ask", None)
        with self._lock:
            self._clarify_id = clarify_id
        if self._signal.is_set():  # a callback won the race with the registration
            clarify.resolve_gateway_clarify(clarify_id, SIGNAL)
        response = clarify.wait_for_response(clarify_id, remaining)
        with self._lock:
            self._clarify_id = None
        if response == SIGNAL:
            self._signal.clear()
            return "signal", None
        if response == clarify.CANCELLED:
            return "cancelled", None
        if response is None:
            return ("signal", None) if self._signal.is_set() else ("timeout", None)
        return "text", (clarify.SKIP_WORD if response == clarify.SKIPPED else response)

    def signal(self) -> None:
        """Wake :meth:`wait` (any thread)."""
        from tools import clarify_gateway as clarify
        self._signal.set()
        with self._lock:
            clarify_id = self._clarify_id
        if clarify_id:
            clarify.resolve_gateway_clarify(clarify_id, SIGNAL)

    def close(self) -> None:
        self.closed = True
        callbacks.unregister(self.handle)

    # -- verified callbacks (gateway loop) -------------------------------------------------------

    def _allowed(self, body: dict) -> str | None:
        """None when this click/submission may touch the card, else the refusal text."""
        if self.closed:
            return callbacks.INACTIVE
        if not self.route.user_id:  # fail closed: no known asker, so no click can be attributed
            return "This card can't tell who was asked; reply in this thread instead."
        if str(body.get("user_id") or "") != self.route.user_id:
            return "Only the person who was asked can answer this card."
        return None

    async def on_action(self, body: dict, context: dict) -> dict:
        if body.get("post_id") != self.post_id:
            return {"ephemeral_text": callbacks.INACTIVE}
        refusal = self._allowed(body)
        if refusal:
            return {"ephemeral_text": refusal}
        return await self.target.on_action(self, body, str(context.get("a") or ""), context) or {}

    async def on_dialog(self, body: dict, state: dict) -> dict:
        refusal = self._allowed(body)
        if refusal:
            return {} if body.get("cancelled") else {"error": refusal}
        if body.get("cancelled"):
            return {}
        submission = body.get("submission")
        return await self.target.on_dialog(self, body, str(state.get("k") or ""),
                                           submission if isinstance(submission, dict) else {}) or {}
