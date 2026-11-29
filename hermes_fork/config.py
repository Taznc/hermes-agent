"""Fork-owned opt-in settings; never migrate upstream config versions."""
from pathlib import Path
from collections.abc import Mapping
import math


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


# auxiliary.title_generation.max_words: the upper bound in the title prompt's word rule
# (hermes_fork.session_titles). 12 is the answer-shaped guard's ceiling in agent/title_generator.py;
# a larger limit would ask for titles that guard rejects.
TITLE_MAX_WORDS_DEFAULT = 4
TITLE_MAX_WORDS_CEILING = 12


def title_max_words(title_config):
    """``max_words`` from the ``auxiliary.title_generation`` mapping; anything but an int in 1..12 -> 4."""
    raw = title_config.get("max_words") if isinstance(title_config, Mapping) else None
    if type(raw) is int and 1 <= raw <= TITLE_MAX_WORDS_CEILING:
        return raw
    return TITLE_MAX_WORDS_DEFAULT
