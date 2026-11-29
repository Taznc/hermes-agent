"""Transport adapters: a refused archive answers each transport's own error shape.

The admission itself lives at the store (``storage.admit_archive``); these adapters only order the
work so a refused archive leaves the rest of a compound edit unapplied, and map the refusal.
"""

from __future__ import annotations

import asyncio

from hermes_constants import get_hermes_home, hermes_home_key

from . import SessionArchiveBlocked
from .activity import record_home


async def messaging_patch(store, session_id, body):
    """``PATCH /api/sessions/{id}`` on the API server (anchor ``session-archive-messaging-guard``).

    An archive in *body* runs FIRST, through the admitted ``sessions.set_archived``: refused, the
    handler answers 409 ``session_archive_blocked`` before any other field (title, hidden, pinned,
    unread, end_reason) is written; committed, ``archived`` is taken out of *body* and upstream applies
    the remaining fields. ``None`` lets the handler continue."""
    if body.get("archived") is not True:
        return None
    from gateway.platforms.api_server import _error_response
    from session_retention import emit_session_deleted

    try:
        change = await store.aio.sessions.set_archived(session_id, True)
    except SessionArchiveBlocked as exc:
        return _error_response(str(exc), 409, code="session_archive_blocked")
    del body["archived"]
    await asyncio.to_thread(emit_session_deleted, store.scope.profile_dir, change.archived_ids,
                            reason="archive", primary=session_id)
    return None


def rpc_target(params, scope, *, writer=True):
    """Live id is an alias only inside the requested profile; durable fallback otherwise."""
    target = str(params.get("session_id") or params.get("session_key") or "")
    session = scope["_sessions"].get(target)
    if session is not None and params.get("profile"):
        home = scope["_profile_home"](params["profile"])
        if hermes_home_key(
            record_home(session) or get_hermes_home()
        ) != hermes_home_key(home):
            session = None
    context = (
        scope["_profile_db"](params, writer=writer)
        if session is None
        else scope["_session_db"](session)
    )
    return target, session, context


def archive_rpc(rid, params, scope):
    """``session.archive`` with ``archived`` true (anchor ``session-archive-rpc-guard``): a refusal is
    error 4024 with the blockers named, and a busy live draft is not deferred as ``pending_archived``."""
    from session_retention import emit_session_deleted

    target, session, context = rpc_target(params, scope)
    if not target:
        return scope["_err"](rid, 4006, "session_id required")
    with context as db, scope["_persistence_for"](db) as persistence:
        if persistence is None:
            return scope["_db_unavailable_error"](rid, code=5007)
        try:
            key = session["session_key"] if session is not None else persistence.sessions.resolve_id(target)
            if not key:
                return scope["_err"](rid, 4001, "session not found")
            change = persistence.sessions.set_archived(key, True)
            if session is not None and not change.changed:
                session["pending_archived"] = True  # no row yet: _ensure_session_db_row applies it
            emit_session_deleted(persistence.scope.profile_dir, change.archived_ids, reason="archive", primary=key)
            return scope["_ok"](rid, {"archived": True, "session_key": key})
        except SessionArchiveBlocked as exc:
            return scope["_err"](rid, 4024, str(exc))
        except Exception as exc:
            return scope["_err"](rid, 5007, str(exc))
