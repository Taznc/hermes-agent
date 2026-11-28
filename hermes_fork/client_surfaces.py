"""Fork client surfaces: per-turn ``prompt.submit {surface}`` values beyond upstream's HUD / live voice,
whose model-bound note a plugin supplies (``ctx.fork.register_surface_note``, extension point X04 v1).

Upstream's ``gateway/session_surface.py`` admits a closed set of surfaces and renders one note per
surface onto the turn's user message (never the system prompt, never the persisted row). The
``fork-client-surfaces`` anchor there widens both with :func:`extend`:

- the fork's surface names (:data:`FORK_SURFACES`) are always admitted, so admission and a managed
  worker's re-check agree whether or not a plugin is loaded in that process;
- each fork surface renders whatever note the plugins registered for it (``""`` when none did, so
  the turn runs exactly like the plain app window).

First user: the ``switchboard-alerts`` plugin (Switchboard repo), which asks for quick-reply
suggestions on turns typed in the Switchboard app (``surface: "switchboard"``).
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Union

logger = logging.getLogger(__name__)

VERSION = 1

#: Surfaces the fork admits in addition to upstream's. Adding one is a one-line change here.
FORK_SURFACES = frozenset({"switchboard"})

#: A note is a fixed string or a zero-argument callable returning one (read per turn).
Note = Union[str, Callable[[], str]]

_lock = threading.Lock()
# surface -> {plugin_id: note}; insertion order is the render order.
_notes: dict[str, dict[str, Note]] = {}


def register_note(surface: str, plugin_id: str, note: Note) -> None:
    """Register (or replace) ``plugin_id``'s note for a fork surface."""
    if surface not in FORK_SURFACES:
        raise ValueError(f"unknown client surface {surface!r} (fork surfaces: {sorted(FORK_SURFACES)})")
    if not (isinstance(note, str) or callable(note)):
        raise TypeError("note must be a string or a zero-argument callable")
    with _lock:
        _notes.setdefault(surface, {})[plugin_id] = note


def unregister_note(surface: str, plugin_id: str) -> None:
    with _lock:
        _notes.get(surface, {}).pop(plugin_id, None)


def note_for(surface: str) -> str:
    """The joined notes for ``surface`` (``""`` when none are registered or all are empty)."""
    with _lock:
        notes = list(_notes.get(surface, {}).items())
    parts: list[str] = []
    for plugin_id, note in notes:
        try:
            text = note() if callable(note) else note
        except Exception:  # a broken plugin must not fail the turn
            logger.warning("client surface %s: note from %s failed", surface, plugin_id, exc_info=True)
            continue
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts)


def _renderer(surface: str):
    # Upstream renderers take (committed, valid_tool_names).
    return lambda committed, valid_tool_names=None: note_for(surface)


def extend(surfaces: frozenset, notes: dict) -> tuple[frozenset, dict]:
    """Upstream's admitted surfaces and note table, widened with the fork surfaces (anchor call)."""
    widened = dict(notes)
    for surface in FORK_SURFACES:
        widened.setdefault(surface, _renderer(surface))
    return frozenset(surfaces) | FORK_SURFACES, widened
