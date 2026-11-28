"""Fork-owned opt-in settings; never migrate upstream config versions."""
from pathlib import Path
from collections.abc import Mapping
import math
from urllib.parse import urlsplit


def human_input_bridge(config, *, home):
    config = {} if config is None else config
    if not isinstance(config, Mapping):
        raise ValueError("configuration must be a mapping")
    fork = config.get("fork", {})
    if not isinstance(fork, Mapping):
        raise ValueError("fork configuration must be a mapping")
    # Canonical presence wins even for null/disabled values. Legacy reads are
    # compatibility only; never write new top-level feature configuration.
    raw = fork["human_input_bridge"] if "human_input_bridge" in fork else config.get("human_input_bridge")
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError("fork.human_input_bridge must be a mapping or null")
    if raw.get("enabled") is not True:
        return None
    presenters = raw.get("presenters", ["telegram"])
    if (not isinstance(presenters, (list, tuple)) or not presenters
            or any(p not in BRIDGE_PRESENTERS for p in presenters)):
        raise ValueError("human_input_bridge.presenters must be a non-empty list of: "
                         + ", ".join(BRIDGE_PRESENTERS))
    presenters = tuple(dict.fromkeys(presenters))
    if "telegram" in presenters:
        recipient = _telegram_recipient(raw.get("telegram"))
        telegram = recipient
    else:
        # Switchboard-only: no Telegram identity exists. The mailbox still binds every request to
        # one complete recipient scope; this fixed one is matched only by the Switchboard presenter.
        recipient, telegram = dict(SWITCHBOARD_RECIPIENT), None
    delay = raw.get("delay_seconds", 120)
    if type(delay) not in (int, float) or not math.isfinite(delay) or delay < 0:
        raise ValueError("human_input_bridge.delay_seconds must be finite and nonnegative")
    home = Path(home).resolve()
    path = Path(raw.get("mailbox_path") or home / "human-input-bridge" / "mailbox.sqlite3")
    if not path.is_absolute():
        path = home / path
    path = path.resolve()
    if not path.is_relative_to(home):
        raise ValueError("human_input_bridge.mailbox_path must stay inside the owning profile")
    return {**raw, "telegram": telegram, "recipient": recipient, "presenters": presenters,
            "delay_seconds": delay, "mailbox_path": path}


# Where an unanswered request is escalated. ``telegram``: the fork-ask Telegram card / Mini App.
# ``switchboard``: one needs_you alert in the switchboard-alerts store, answered via its plugin op.
BRIDGE_PRESENTERS = ("telegram", "switchboard")
SWITCHBOARD_RECIPIENT = {"user_id": "switchboard", "chat_id": "switchboard", "thread_id": None,
                         "bot_id": "switchboard"}


def _telegram_recipient(raw):
    if not isinstance(raw, Mapping):
        raise ValueError("human_input_bridge.telegram must be a mapping")
    recipient = dict(raw)
    recipient.setdefault("thread_id", None)
    for key in ("user_id", "chat_id", "bot_id"):
        if type(recipient.get(key)) is not int:
            raise ValueError(f"human_input_bridge.telegram.{key} must be an integer")
    if recipient["thread_id"] is not None and type(recipient["thread_id"]) is not int:
        raise ValueError("human_input_bridge.telegram.thread_id must be an integer or null")
    return recipient


def mattermost_native(config):
    """``fork.mattermost_native``: native Mattermost prompts (Ask cards, approval buttons).

    Absent block = enabled with no callback: cards are posted with a typed-reply path only.
    ``callback_url`` is the base URL the Mattermost SERVER posts button/dialog callbacks to;
    ``listen`` is where this process serves it (default loopback, port from the URL).
    ``enabled: false`` turns native cards off (``ask`` falls back to clarify)."""
    config = {} if config is None else config
    fork = config.get("fork", {}) if isinstance(config, Mapping) else {}
    raw = fork.get("mattermost_native") if isinstance(fork, Mapping) else None
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise ValueError("fork.mattermost_native must be a mapping or null")
    if raw.get("enabled", True) is False:
        return None
    url = raw.get("callback_url")
    if url is not None:
        parts = urlsplit(str(url))
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
            raise ValueError("fork.mattermost_native.callback_url must be an http(s) URL without query")
        url = str(url).rstrip("/")
    listen = raw.get("listen") or {}
    if not isinstance(listen, Mapping):
        raise ValueError("fork.mattermost_native.listen must be a mapping")
    host = listen.get("host", "127.0.0.1")
    port = listen.get("port")
    if port is None and url is not None:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    if not isinstance(host, str) or not host:
        raise ValueError("fork.mattermost_native.listen.host must be a string")
    if port is not None and (type(port) is not int or not 0 < port <= 65535):
        raise ValueError("fork.mattermost_native.listen.port must be 1..65535")
    return {"callback_url": url, "host": host, "port": port}
