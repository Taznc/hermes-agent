"""Per-turn model-only notes on the tui_gateway/RPC path never reach the session titler.

``prompt_turn._prepare_turn_input`` prepends the speech-interrupted note, reaction notes and the
surface note (HUD, voice-live, Switchboard) to the model input. The stored user row stays clean via
``persist_user_message``, but the titler fell back to the note-prefixed in-memory user message, so
Switchboard sessions were titled "Switchboard rich content", "#2", ... The anchor
``rpc-title-clean-text`` passes the typed text as ``title_user_message``.
"""

import inspect
import threading
import types

import pytest

from agent import turn_context
from hermes_fork.session_titles import rpc_title_user_message
from tools import tts_streaming
from tui_gateway import server

SURFACE_NOTE = "[Switchboard client] Josh is typing in Switchboard.\n[Switchboard rich content] cards ok."
REACTION_NOTE = "[Reactions since your last reply] 👍 on your message."
TYPED = "Why does the NAS backup stall at 90%?"


def _session(agent, **extra):
    return {
        "agent": agent, "session_key": "session-key", "history": [], "history_lock": threading.Lock(),
        "history_version": 0, "running": False, "attached_images": [], "image_counter": 0, "cols": 80,
        "slash_worker": None, "show_reasoning": False, "tool_progress_mode": "all", **extra,
    }


class _TitlingAgent:
    """Runs the REAL turn-start titler over the message the model would see."""

    def __init__(self):
        self.session_id = "session-key"
        self._session_db = object()
        self._session_db_created = True
        self.platform = "desktop"
        self.captured = {}

    def run_conversation(self, user_message, conversation_history=None, stream_callback=None,
                         persist_user_message=None, title_user_message=None, **_kwargs):
        self.captured.update(run_message=user_message, persist=persist_user_message, title=title_user_message)
        turn_context._maybe_title_session_at_turn_start(
            self, [{"role": "user", "content": user_message}], title_user_message)
        return {"final_response": "reply", "messages": [{"role": "assistant", "content": "reply"}]}


class _Ticker:
    def set(self):
        pass

    join = set


@pytest.fixture
def titler_input(monkeypatch):
    seen = []
    import agent.title_generator as tg

    monkeypatch.setattr(tg, "maybe_auto_title", lambda _db, _sid, text, **_kw: seen.append(text))
    monkeypatch.setattr("agent.oneshot_footprint.agent_is_oneshot", lambda _a: False)
    monkeypatch.setattr("agent.agent_init_session.agent_interface", lambda _a: None)
    monkeypatch.setattr(server, "_emit", lambda *a: None)
    monkeypatch.setattr(server, "_adopt_submit_user_row", lambda *a: None)
    monkeypatch.setattr(server, "_start_usage_ticker", lambda *a: (_Ticker(), _Ticker()))
    monkeypatch.setattr(server, "_load_interim_assistant_messages", lambda: False)
    return seen


def _run_turn(agent, *notes, **session_extra):
    """Prefix ``notes`` onto the model input the way ``_prepare_turn_input`` does, then run the
    real ``_invoke_agent`` (which builds ``run_kwargs``, anchor included) against ``agent``."""
    session = _session(agent, **session_extra)
    run_message = TYPED
    for note in notes:
        run_message = server._prepend_note(run_message, note)
    st = types.SimpleNamespace(agent=agent, history=[], tts_queue=None, run_kwargs=None, result=None)
    server._invoke_agent("sid", session, st, TYPED, run_message, None, [], None, None, text=TYPED)
    return st


def test_surface_reaction_and_speech_notes_never_reach_the_titler(titler_input):
    agent = _TitlingAgent()

    _run_turn(agent, tts_streaming.SPEECH_INTERRUPTED_NOTE, REACTION_NOTE, SURFACE_NOTE)

    run_message = agent.captured["run_message"]
    assert run_message.startswith("[Switchboard client]")
    for note in (SURFACE_NOTE, REACTION_NOTE, tts_streaming.SPEECH_INTERRUPTED_NOTE):
        assert note in run_message  # the model still gets every note...
    assert agent.captured["persist"] == TYPED
    assert agent.captured["title"] == TYPED
    assert titler_input == [TYPED]  # ...the titler only ever sees what was typed


def test_desktop_hud_note_never_reaches_the_titler(titler_input):
    """Hermes Desktop's own HUD note rides the same prepend, so it is covered by the same anchor."""
    agent = _TitlingAgent()
    agent.valid_tool_names = {"read_window_below", "computer_use", "browser_navigate"}
    session = _session(agent, client_surface="hud")
    hud_note = server._hud_surface_note(session)
    assert "read_window_below" in hud_note

    _run_turn(agent, hud_note)

    assert agent.captured["run_message"].startswith(hud_note)
    assert titler_input == [TYPED]


def test_without_the_anchor_the_titler_would_read_the_note(titler_input):
    """Pins the fallback the anchor exists to defeat: no title_user_message -> note-prefixed text."""
    turn_context._maybe_title_session_at_turn_start(
        _TitlingAgent(), [{"role": "user", "content": f"{SURFACE_NOTE}\n\n{TYPED}"}])

    assert titler_input and titler_input[0].startswith("[Switchboard client]")


def test_live_agent_accepts_title_user_message():
    """The anchor is gated on the signature; if the real agent drops the kwarg the fix goes inert."""
    from run_agent import AIAgent

    assert "title_user_message" in inspect.signature(AIAgent.run_conversation).parameters


@pytest.mark.parametrize("prompt, expected", [
    ("hi", "hi"),
    ([{"type": "text", "text": "a"}, {"type": "image_url", "image_url": {}}, {"type": "text", "text": "b"}], "a\nb"),
    ([{"type": "image_url", "image_url": {}}], ""),
    (None, ""),
    (types.SimpleNamespace(), ""),
])
def test_title_text_is_never_none(prompt, expected):
    assert rpc_title_user_message(prompt) == expected
