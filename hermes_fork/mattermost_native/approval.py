"""Native exec-approval buttons for Mattermost (``mattermost-native-approval`` anchor).

The adapter's ``_send_exec_approval_prompt`` hook lands here. With callbacks configured the card is
a post with one button per allowed choice; a click is verified (callback token, post id, an
authorized user), resolves exactly the ``request_id`` the card was posted for, and edits the card
into the decision. Any other ending (``/approve`` typed in the thread, ``/stop``, session end) drops
the buttons through an approval observer. A timeout does too: the runner's timeout edit rewrites
only the post's ``message`` and leaves ``props.attachments`` (the buttons) in place.
Without callbacks this returns a failed send and the runner posts its plain-text ``/approve``
prompt, as before.
"""
from __future__ import annotations

import asyncio
import logging

from hermes_fork.mattermost_native import callbacks

log = logging.getLogger(__name__)

_STYLE = {"primary": "primary", "danger": "danger"}
_KEYS = "platform.discord.approval."
GREEN, GREY, AMBER = "#2EB67D", "#808080", "#E5A50A"


def _send_result(**kwargs):
    from gateway.platforms.base import SendResult
    return SendResult(**kwargs)


def _t(key: str, **kwargs) -> str:
    from agent.i18n import t
    return t(_KEYS + key, **kwargs)


class ApprovalCard:
    def __init__(self, adapter, prompt, loop):
        self.adapter, self.prompt, self.loop = adapter, prompt, loop
        self.post_id: str | None = None
        self.settled = False
        self.handle, self.token = callbacks.register(self)

    def attachment(self, base_url: str) -> dict:
        actions = [{
            "id": f"approve{choice}", "type": "button", "name": label, "style": _STYLE.get(style, "default"),
            "integration": {"url": f"{base_url}{callbacks.ACTION_PATH}",
                            "context": {"h": self.handle, "t": self.token, "c": choice}}}
            for label, choice, style in self.prompt.actions]
        return {"color": AMBER, "text": self.prompt.text, "actions": actions}

    def _settled_props(self, color: str, footer: str) -> dict:
        text = self.prompt.text.replace(self.adapter._ea_deadline_line(), "")
        return {"attachments": [{"color": color, "text": text, "footer": footer}], "disable_mentions": True}

    def _authorized(self, user_id: str) -> bool:
        check = getattr(self.adapter, "_is_sender_authorized", None)
        return callable(check) and check(user_id, "group", self.prompt.chat_id) is True

    def _settle(self) -> bool:
        if self.settled:
            return False
        self.settled = True
        callbacks.unregister(self.handle)
        return True

    async def on_action(self, body: dict, context: dict) -> dict:
        from agent.i18n import t
        if body.get("post_id") != self.post_id or self.settled:
            return {"ephemeral_text": callbacks.INACTIVE}
        user_id = str(body.get("user_id") or "")
        if not self._authorized(user_id):
            return {"ephemeral_text": t("platform.shared.not_authorized")}
        choice = str(context.get("c") or "")
        if choice not in self.prompt.choices:
            return {"ephemeral_text": callbacks.INACTIVE}
        self._settle()
        from tools.approval import resolve_gateway_approval
        count = resolve_gateway_approval(self.prompt.session_key, choice, request_id=self.prompt.request_id)
        user = "@" + str(body.get("user_name") or user_id)
        if count:
            footer = _t("by_user", label=_t(f"resolved_{choice}"), user=user)
            color = GREY if choice == "deny" else GREEN
        else:
            footer, color = _t("no_longer_pending"), GREY
        return {"update": {"props": self._settled_props(color, footer)}}

    def observe(self, reason: str) -> None:
        """Approval observer (any thread): the wait ended without this card's click."""
        if not self._settle() or not self.post_id:
            return
        # Every ending retires the buttons, a timeout included: the runner's timeout edit sets
        # only ``message`` and Mattermost keeps ``props.attachments`` across it.
        footer = _t("expired") if reason == "timeout" else _t("no_longer_pending")
        payload = {"props": self._settled_props(GREY, footer)}
        asyncio.run_coroutine_threadsafe(self.adapter._api("PUT", f"posts/{self.post_id}/patch", payload),
                                         self.loop)


async def send_prompt(adapter, prompt):
    """Post the approval card; a failed result makes the runner send its text prompt instead."""
    settings = getattr(adapter, "_fork_mm_native", None)
    base_url = await callbacks.ensure_listener(settings) if settings and prompt.request_id else None
    if not base_url:
        return _send_result(success=False, error="Mattermost approval callbacks not configured")
    card = ApprovalCard(adapter, prompt, asyncio.get_running_loop())
    from hermes_fork.mattermost_native.session import create_post
    try:
        data = await create_post(adapter, prompt.chat_id, prompt.metadata, "", [card.attachment(base_url)])
    except Exception as exc:
        data = None
        log.warning("Mattermost approval card failed (%s)", type(exc).__name__)
    if not data or not data.get("id"):
        card._settle()
        return _send_result(success=False, error="Failed to create approval card")
    card.post_id = data["id"]
    from tools.approval import observe_gateway_settle
    if not observe_gateway_settle(prompt.session_key, prompt.request_id, card.observe):
        card.observe("resolved")
    return _send_result(success=True, message_id=card.post_id)
