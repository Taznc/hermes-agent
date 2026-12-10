"""Skip external-memory auto-recall on synthetic system-notification turns (tier T1).

About half of the turns that reach ``MemoryManager.prefetch_all`` are not typed by a
human: background-process completions (``[IMPORTANT: Background process ...]``),
async-delegation results (``[ASYNC DELEGATION BATCH COMPLETE ...]``), cron output
admitted into Bot Chat (``[Cronjob "<name>" output ...]``) and friends. Recalling on
them is slow and useless: the query is the notice text (often 800+ chars of command
output), so a self-hosted Hindsight recall takes ~8-12 s on the reply path when
``recall_sync`` is on, returns memories about whatever the output happened to mention,
and writes a junk row to the bank's audit log.

The filter decides, per query:

* notice at the start of the turn -> **skip** (``None``): no recall at all;
* human text first, a notice appended below it -> recall on the human part only,
  capped at :data:`HUMAN_QUERY_CHARS` characters (``None`` if that part is trivial);
* anything else -> the query unchanged, so ordinary user turns recall exactly as before.

Notice recognition reuses upstream's own synthetic-prompt detector
(``persistence.sqlite.conversation._store.timeline._SYNTHETIC_PROMPT``, which the
session timeline uses to hide the same turns from prompt previews) plus a short list
of fork-known shapes it does not cover (cron Bot Chat headers, delegation task-failure
notices, process heartbeats, cron response wrappers).

Config (``config.yaml``)::

    memory:
      skip_synthetic_recall: false   # kill switch; default (unset) is ON

Wired through :func:`hermes_fork.memory.fork_memory_manager`, i.e. the existing
``memory-external-prefetch-timeout`` FORK ANCHOR in ``agent.agent_init._init_memory``;
no extra upstream call site.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

CONFIG_KEY = "skip_synthetic_recall"
HUMAN_QUERY_CHARS = 300

try:  # Upstream's detector; the fork list below only adds shapes it does not know.
    from persistence.sqlite.conversation._store.timeline import (
        _SYNTHETIC_PROMPT as _UPSTREAM_SYNTHETIC,
    )
except Exception:  # pragma: no cover - upstream moved it; the fork list still covers the big three
    _UPSTREAM_SYNTHETIC = None

_FORK_SYNTHETIC = re.compile(
    # ``[IMPORTANT: <message>]`` also covers process-registry watch_disabled/overflow notices.
    r"^\s*(?:\[IMPORTANT: |\[ASYNC DELEGATION\b|"
    r"\[Background process \S+ heartbeat\b|\[Cronjob \"|Cronjob Response: )",
    re.IGNORECASE,
)


def enabled(mem_config: Any) -> bool:
    """Default ON; only an explicit false-y value (``false``/``0``/``"off"``...) disables it."""
    raw = mem_config.get(CONFIG_KEY) if isinstance(mem_config, dict) else None
    if raw is None:
        return True
    if isinstance(raw, str):
        return raw.strip().lower() not in {"false", "0", "no", "off", ""}
    return bool(raw)


def is_synthetic_notice(text: Any) -> bool:
    """True when ``text`` starts with a system notification rather than human input."""
    if not isinstance(text, str) or not text:
        return False
    text = _strip_timestamps(text)
    if _UPSTREAM_SYNTHETIC is not None and _UPSTREAM_SYNTHETIC.match(text):
        return True
    return bool(_FORK_SYNTHETIC.match(text))


def recall_query(query: Any) -> Optional[str]:
    """The query to recall on, or ``None`` to skip recall for this turn (see module doc)."""
    if not isinstance(query, str) or not query:
        return query
    text = _strip_timestamps(query)
    if is_synthetic_notice(text):
        return None
    cut = _first_notice_line(text)
    if cut is None:
        return query
    from agent.memory_provider import is_trivial_prompt

    human = text[:cut].strip()[:HUMAN_QUERY_CHARS].rstrip()
    return None if is_trivial_prompt(human) else human


def _first_notice_line(text: str) -> Optional[int]:
    """Offset of the first later line that opens a notice, or ``None``."""
    pos = text.find("\n")
    while pos != -1:
        start = pos + 1
        if is_synthetic_notice(text[start:start + 200]):
            return start
        pos = text.find("\n", start)
    return None


def _strip_timestamps(text: str) -> str:
    try:
        from gateway.message_timestamps import strip_leading_message_timestamps
    except Exception:  # pragma: no cover - gateway package unavailable
        return text.lstrip()
    return strip_leading_message_timestamps(text)[0].lstrip()


def filtered_manager_class(base: type) -> type:
    """``base`` with prefetch filtering (cached per base class)."""
    cls = _CLASSES.get(base)
    if cls is None:
        cls = _CLASSES[base] = type(base.__name__, (_RecallFilterMixin, base), {
            "__module__": base.__module__,
            "__qualname__": base.__qualname__,
        })
    return cls


_CLASSES: dict[type, type] = {}


class _RecallFilterMixin:
    """Filters the query of the two auto-recall entry points; everything else is upstream's."""

    def prefetch_all(self, query: str, *, session_id: str = "") -> str:
        filtered = recall_query(query)
        if filtered is None:
            logger.debug("Auto-recall skipped: synthetic system-notification turn")
            return ""
        return super().prefetch_all(filtered, session_id=session_id)  # type: ignore[misc]

    def queue_prefetch_all(self, query: str, *, session_id: str = "") -> None:
        filtered = recall_query(query)
        if filtered is None:
            return None
        return super().queue_prefetch_all(filtered, session_id=session_id)  # type: ignore[misc]
