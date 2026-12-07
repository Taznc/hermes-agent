"""Fork client surfaces: per-turn ``prompt.submit {surface}`` values beyond upstream's HUD / live voice,
whose model-bound note a plugin supplies (``ctx.fork.register_surface_note``, extension point X04).

Upstream's ``gateway/session_surface.py`` admits a closed set of surfaces and renders one note per
surface onto the turn's user message (never the system prompt, never the persisted row). The one
``fork-client-surfaces`` anchor at the end of that module calls :func:`install`, which widens both
with :func:`extend` and wraps admission with :func:`wrap_admission`:

- the fork's surface names (:data:`FORK_SURFACES`) are always admitted, so admission and a managed
  worker's re-check agree whether or not a plugin is loaded in that process;
- each fork surface renders whatever note the plugins registered for it (``""`` when none did, so
  the turn runs exactly like the plain app window).

X04 v2 adds ``surface_context``: an optional flat ``{str: str}`` object of client details (app kind,
client/hub version, device name, role) sent with a fork surface on ``prompt.submit``. It is validated by
:func:`admit_context`, committed INSIDE the admission's ``surface_v1`` (so managed worker / finite /
queued paths carry it unchanged) and handed to one-argument note callables as a copy. Zero-argument
notes (v1) keep working unchanged. ``fork-surface-context`` anchors: the two submit key allowlists
(``gateway/session_controls.py``, ``gateway/session_authority.py``; both admit :data:`CONTEXT_FIELD`),
the legacy TUI path (``tui_gateway/methods_prompt.py`` via :func:`legacy_context`,
``tui_gateway/session_notifications.py`` via :data:`CONTEXT_FIELD`) and the wire contracts
(``tui_gateway/contracts/__init__.py`` via :func:`widen_submit_contracts`; the generator's
``gateway-contracts-upstream-only`` anchor renders upstream's models via :func:`upstream_contracts`).

First user: the ``switchboard-alerts`` plugin (Switchboard repo), which asks for quick-reply
suggestions on turns typed in the Switchboard app (``surface: "switchboard"``).
"""

from __future__ import annotations

import inspect
import logging
import re
import threading
from typing import Any, Callable

logger = logging.getLogger(__name__)

VERSION = 2

#: Surfaces the fork admits in addition to upstream's. Adding one is a one-line change here.
FORK_SURFACES = frozenset({"switchboard"})

#: A note is a fixed string, a zero-argument callable (v1) or a one-argument callable receiving a copy
#: of the turn's ``surface_context`` (v2; ``{}`` when none), read per turn.
Note = str | Callable[[], str] | Callable[[dict], str]

#: The ``prompt.submit`` param / committed ``surface_v1`` key carrying the client details.
CONTEXT_FIELD = "surface_context"
CONTEXT_MAX_KEYS = 8
CONTEXT_MAX_VALUE = 80
_CONTEXT_KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")

_lock = threading.Lock()
# surface -> {plugin_id: (note, takes_context)}; insertion order is the render order.
_notes: dict[str, dict[str, tuple[Note, bool]]] = {}


# ── surface_context validation ───────────────────────────────────────────────────────────────


def _printable(value: str) -> str:
    return "".join(ch for ch in value if ch.isprintable()).strip()


def admit_context(surface: Any, value: Any) -> dict[str, str]:
    """A validated, normalized copy of a wire ``surface_context`` for ``surface``.

    Raises ``ValueError`` unless ``surface`` is a fork surface and ``value`` is a flat object of at most
    :data:`CONTEXT_MAX_KEYS` keys matching ``^[a-z][a-z0-9_]{0,31}$`` whose values are strings of
    1..:data:`CONTEXT_MAX_VALUE` characters once non-printable characters (and outer whitespace) are
    stripped. Normalizing is idempotent, so a committed context re-admits to itself."""
    if surface not in FORK_SURFACES:
        raise ValueError(f"{CONTEXT_FIELD} needs a fork surface ({sorted(FORK_SURFACES)}), got {surface!r}")
    if not isinstance(value, dict):
        raise ValueError(f"{CONTEXT_FIELD} must be an object")
    if len(value) > CONTEXT_MAX_KEYS:
        raise ValueError(f"{CONTEXT_FIELD} has more than {CONTEXT_MAX_KEYS} keys")
    admitted: dict[str, str] = {}
    for key, raw in value.items():
        if not isinstance(key, str) or not _CONTEXT_KEY.fullmatch(key):
            raise ValueError(f"{CONTEXT_FIELD} key {key!r} is not a lower_snake identifier")
        if not isinstance(raw, str):
            raise ValueError(f"{CONTEXT_FIELD}.{key} must be a string")
        text = _printable(raw)
        if not 1 <= len(text) <= CONTEXT_MAX_VALUE:
            raise ValueError(f"{CONTEXT_FIELD}.{key} must be 1..{CONTEXT_MAX_VALUE} printable characters")
        admitted[key] = text
    return admitted


def legacy_context(params: Any) -> dict[str, str]:
    """The legacy TUI path's per-turn context (``methods_prompt`` anchor): the validated object, or
    ``{}`` when absent or invalid (that path drops a bad object instead of refusing the turn)."""
    if not isinstance(params, dict) or params.get(CONTEXT_FIELD) is None:
        return {}
    try:
        return admit_context(params.get("surface"), params.get(CONTEXT_FIELD))
    except ValueError:
        return {}


def wrap_admission(submit_fields: Callable, admit: Callable, restore: Callable) -> tuple[Callable, Callable, Callable]:
    """Upstream's ``submit_surface_fields`` / ``admit_surface`` / ``restore_surface`` widened with
    ``surface_context`` (``gateway/session_surface.py`` anchor). Upstream ``restore_surface`` calls
    ``admit_surface`` by global name, so once rebound its re-check runs through the wrapped admission."""
    if getattr(admit, "_fork_surface_context", False):  # already wrapped (module re-executed)
        return submit_fields, admit, restore

    def submit_surface_fields(params):
        fields = submit_fields(params)
        if CONTEXT_FIELD in params:
            fields[CONTEXT_FIELD] = params[CONTEXT_FIELD]
        return fields

    def admit_surface(params):
        raw = params.get(CONTEXT_FIELD)
        admitted = admit({key: value for key, value in params.items() if key != CONTEXT_FIELD})
        if raw is None:
            return admitted
        from persistence.core.errors import AuthorityRefusal
        try:
            context = admit_context(params.get("surface"), raw)
        except ValueError as exc:
            raise AuthorityRefusal("invalid_params") from exc
        if context:
            admitted["surface_v1"][CONTEXT_FIELD] = context  # a fork surface always commits surface_v1
        return admitted

    def restore_surface(committed):
        if not isinstance(committed, dict) or CONTEXT_FIELD not in committed:
            return restore(committed)
        restore({key: value for key, value in committed.items() if key != CONTEXT_FIELD})
        if admit_surface(committed).get("surface_v1", {}) != committed:
            from persistence.core.errors import AuthorityRefusal
            raise AuthorityRefusal("invalid_params")
        return committed

    admit_surface._fork_surface_context = True  # type: ignore[attr-defined]
    for wrapper, original in ((submit_surface_fields, submit_fields), (admit_surface, admit),
                              (restore_surface, restore)):
        wrapper.__doc__ = original.__doc__
        wrapper.__wrapped__ = original  # type: ignore[attr-defined]
    return submit_surface_fields, admit_surface, restore_surface


# ── wire contracts ───────────────────────────────────────────────────────────────────────────

# id(widened contract) -> upstream's contract, so the generator renders upstream's committed artefacts.
_UPSTREAM_CONTRACTS: dict[int, Any] = {}


def widen_submit_contracts(*tables: dict) -> None:
    """Accept ``surface_context`` on ``prompt.submit`` in each contract table (params models are
    ``extra="forbid"``). The value stays open (``JsonValue``): :func:`admit_context` owns validation,
    so the canonical path refuses and the legacy path drops exactly the same objects. Idempotent."""
    import dataclasses

    from pydantic import create_model

    for table in tables:
        contract = table.get("prompt.submit")
        if (contract is None or id(contract) in _UPSTREAM_CONTRACTS
                or CONTEXT_FIELD in contract.params.model_fields):
            continue
        params = create_model(contract.params.__name__, __base__=contract.params,
                              __module__=contract.params.__module__, surface_context=(Any, None))
        params.__doc__ = contract.params.__doc__
        widened = dataclasses.replace(contract, params=params)
        _UPSTREAM_CONTRACTS[id(widened)] = contract
        table["prompt.submit"] = widened


def upstream_contracts(table: dict) -> dict:
    """*table* with every contract :func:`widen_submit_contracts` replaced mapped back to upstream's."""
    return {name: _UPSTREAM_CONTRACTS.get(id(contract), contract) for name, contract in table.items()}


# ── notes ────────────────────────────────────────────────────────────────────────────────────


def _takes_context(note: Callable) -> bool:
    """Whether a note callable takes the context: exactly one required positional parameter. No
    required parameter is a v1 note (called with none); more than one is refused."""
    try:
        signature = inspect.signature(note)
    except (TypeError, ValueError):  # no introspectable signature: treat as v1
        return False
    params = signature.parameters.values()
    required = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.default is p.empty]
    if len(required) > 1 or any(p.kind == p.KEYWORD_ONLY and p.default is p.empty for p in params):
        raise TypeError("note callable must take zero arguments or one (the surface context)")
    return len(required) == 1


def register_note(surface: str, plugin_id: str, note: Note) -> None:
    """Register (or replace) ``plugin_id``'s note for a fork surface. Callable arity is read once, here."""
    if surface not in FORK_SURFACES:
        raise ValueError(f"unknown client surface {surface!r} (fork surfaces: {sorted(FORK_SURFACES)})")
    if not (isinstance(note, str) or callable(note)):
        raise TypeError("note must be a string or a callable taking zero arguments or one (the context)")
    takes_context = callable(note) and _takes_context(note)
    with _lock:
        _notes.setdefault(surface, {})[plugin_id] = (note, takes_context)


def unregister_note(surface: str, plugin_id: str) -> None:
    with _lock:
        _notes.get(surface, {}).pop(plugin_id, None)


def note_for(surface: str, context: Any = None) -> str:
    """The joined notes for ``surface`` (``""`` when none are registered or all are empty). Each
    one-argument note gets its own copy of ``context`` (``{}`` when none)."""
    with _lock:
        notes = list(_notes.get(surface, {}).items())
    base = dict(context) if isinstance(context, dict) else {}
    parts: list[str] = []
    for plugin_id, (note, takes_context) in notes:
        try:
            if not callable(note):
                text = note
            else:
                text = note(dict(base)) if takes_context else note()  # type: ignore[call-arg]
        except Exception:  # a broken plugin must not fail the turn
            logger.warning("client surface %s: note from %s failed", surface, plugin_id, exc_info=True)
            continue
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts)


def _renderer(surface: str):
    # Upstream renderers take (committed, valid_tool_names).
    return lambda committed, valid_tool_names=None: note_for(surface, committed.get(CONTEXT_FIELD))


def extend(surfaces: frozenset, notes: dict) -> tuple[frozenset, dict]:
    """Upstream's admitted surfaces and note table, widened with the fork surfaces."""
    widened = dict(notes)
    for surface in FORK_SURFACES:
        widened.setdefault(surface, _renderer(surface))
    return frozenset(surfaces) | FORK_SURFACES, widened


_ADMISSION = ("submit_surface_fields", "admit_surface", "restore_surface")


def install(namespace: dict) -> None:
    """The ``fork-client-surfaces`` anchor: called with ``gateway/session_surface.py``'s ``globals()``
    once the module is defined, it rebinds ``SURFACES`` / ``_SURFACE_NOTES`` through :func:`extend` and
    the three admission functions through :func:`wrap_admission`. Both steps are idempotent."""
    namespace["SURFACES"], namespace["_SURFACE_NOTES"] = extend(namespace["SURFACES"], namespace["_SURFACE_NOTES"])
    namespace.update(zip(_ADMISSION, wrap_admission(*(namespace[name] for name in _ADMISSION))))
