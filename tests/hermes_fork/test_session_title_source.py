"""Session titles come from the typed text, not the per-turn notes (anchor ``title-from-typed-text``).

Switchboard/Desktop turns prepend a model-bound surface note to the message; the auto-titler used
to read it and name sessions "Switchboard rich content".
"""
import threading
from types import SimpleNamespace

from hermes_fork.session_titles import title_source_kwargs

RUN_PARAMS = {"conversation_history": None, "title_user_message": None}
NOTE = "[Switchboard rich content] Several images: each MEDIA line on its own line."


def test_typed_text_becomes_the_title_source():
    assert title_source_kwargs(RUN_PARAMS, "Is switchboard up to date?") == {
        "title_user_message": "Is switchboard up to date?"}


def test_older_agent_without_the_kwarg_is_left_alone():
    assert title_source_kwargs({"conversation_history": None}, "hello") == {}


def test_empty_or_non_text_prompt_keeps_upstream_titling():
    # An empty title_user_message suppresses titling, so image-only turns must not send one.
    for prompt in ("", "   ", None, [{"type": "image_url"}]):
        assert title_source_kwargs(RUN_PARAMS, prompt) == {}


def test_each_decision_is_logged_for_live_diagnosis(caplog):
    """A live note-derived title must be traceable to applied vs skipped from agent.log alone."""
    import logging

    with caplog.at_level(logging.INFO, logger="hermes_fork.session_titles"):
        title_source_kwargs(RUN_PARAMS, "Is switchboard up to date?")
        title_source_kwargs({"conversation_history": None}, "hello")
        title_source_kwargs(RUN_PARAMS, "")
    lines = [r.getMessage() for r in caplog.records]
    assert lines[0].startswith("session title source: typed text (chars=26 head='Is switchboard")
    assert "skipped: run_conversation has no title_user_message parameter" in lines[1]
    assert "skipped: no typed text" in lines[2]


def test_prompt_submit_titles_from_typed_text_while_the_model_gets_the_note(monkeypatch, tmp_path):
    """End to end through ``_run_prompt_submit``: the anchor is wired at the real call site."""
    from tests.tui_gateway import test_tui_gateway_server as srv_tests
    from tui_gateway import server

    seen = {}

    class _Agent(srv_tests._RecordingAgent):
        def run_conversation(self, prompt, conversation_history=None, stream_callback=None,
                             title_user_message=None, **_kwargs):
            seen["model_message"] = prompt
            seen["title"] = title_user_message
            return {"final_response": "", "messages": []}

    srv_tests._configure_immediate_prompt_run(monkeypatch, tmp_path)
    monkeypatch.setattr(server, "_hud_surface_note", lambda _session, _voice_context: NOTE)
    # The usage ticker (and the human-input bridge wrapper around it) spawns threads with args,
    # which the harness's immediate Thread cannot run; this test only needs the kwargs.
    monkeypatch.setattr(server, "_start_usage_ticker",
                        lambda *_a, **_k: (threading.Event(), SimpleNamespace(join=lambda *_: None)))
    session = srv_tests._session(session_key="title-src", agent=_Agent([]), running=True)
    server._sessions["sid-title-src"] = session
    try:
        server._run_prompt_submit("rid-title", "sid-title-src", session, "Is switchboard up to date?")
    finally:
        server._sessions.pop("sid-title-src", None)

    assert NOTE in seen["model_message"]
    assert seen["title"] == "Is switchboard up to date?"
