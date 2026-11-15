"""Native Mattermost prompts (``hermes_fork.mattermost_native``): config, verified callbacks,
per-turn routing, the typed-reply wait, and the exec-approval anchor on the real adapter."""
import asyncio
import threading
from types import SimpleNamespace

import pytest

from tests.hermes_fork.mattermost_fake import Harness
from tests.waiting import wait_until


@pytest.fixture()
def mm():
    harness = Harness()
    yield harness
    harness.close()


# -- config --------------------------------------------------------------------------------------

def test_config_defaults_to_typed_replies_and_derives_listen_port():
    from hermes_fork.config import mattermost_native
    assert mattermost_native({}) == {"callback_url": None, "host": "127.0.0.1", "port": None}
    assert mattermost_native({"fork": {"mattermost_native": {"enabled": False}}}) is None
    got = mattermost_native({"fork": {"mattermost_native": {
        "callback_url": "http://10.27.1.20:8790/", "listen": {"host": "0.0.0.0"}}}})
    assert got == {"callback_url": "http://10.27.1.20:8790", "host": "0.0.0.0", "port": 8790}
    assert mattermost_native({"fork": {"mattermost_native": {
        "callback_url": "https://hermes.example"}}})["port"] == 443
    for bad in ({"callback_url": "ftp://x"}, {"callback_url": "http://x/?a=1"}, {"listen": {"port": 0}}, []):
        with pytest.raises(ValueError):
            mattermost_native({"fork": {"mattermost_native": bad}})


# -- callbacks -----------------------------------------------------------------------------------

def test_callbacks_need_the_cards_own_token():
    from hermes_fork.mattermost_native import callbacks

    seen = []

    class Target:
        async def on_action(self, body, context):
            seen.append(context["a"])
            return {"update": {"message": "ok"}}

        async def on_dialog(self, body, state):
            seen.append(state["k"])
            return {}

    handle, token = callbacks.register(Target())
    try:
        run = asyncio.run
        assert run(callbacks.dispatch("action", {"context": {"h": handle, "t": "wrong", "a": "x"}})) == \
            {"ephemeral_text": callbacks.INACTIVE}
        assert run(callbacks.dispatch("action", {"context": {"h": "nope", "t": token}})) == \
            {"ephemeral_text": callbacks.INACTIVE}
        assert run(callbacks.dispatch("action", "junk"))["error"]
        assert run(callbacks.dispatch("action", {"context": {"h": handle, "t": token, "a": "go"}})) == \
            {"update": {"message": "ok"}}
        import json
        state = json.dumps({"h": handle, "t": token, "k": "form"})
        assert run(callbacks.dispatch("dialog", {"state": state, "submission": {}})) == {}
        assert run(callbacks.dispatch("dialog", {"state": "{bad", "submission": {}})) == {"error": callbacks.INACTIVE}
        assert seen == ["go", "form"]
    finally:
        callbacks.unregister(handle)
    assert asyncio.run(callbacks.dispatch("action", {"context": {"h": handle, "t": token}})) == \
        {"ephemeral_text": callbacks.INACTIVE}


def test_listener_serves_on_the_configured_port(mm):
    import aiohttp
    from hermes_fork.config import mattermost_native
    from hermes_fork.mattermost_native import callbacks
    settings = mattermost_native(mm.config)
    assert mm.run(callbacks.ensure_listener(settings)) == settings["callback_url"]
    assert mm.run(callbacks.ensure_listener(settings)) == settings["callback_url"]  # idempotent

    async def post():
        async with aiohttp.ClientSession() as session:
            async with session.post(settings["callback_url"] + callbacks.ACTION_PATH,
                                    json={"context": {"h": "x", "t": "y"}}) as resp:
                return resp.status, await resp.json()
    assert mm.run(post()) == (200, {"ephemeral_text": callbacks.INACTIVE})
    # No callback URL: no listener, cards fall back to typed replies.
    assert mm.run(callbacks.ensure_listener({"callback_url": None, "host": "127.0.0.1", "port": None})) is None


# -- per-turn routing ----------------------------------------------------------------------------

def test_mattermost_turn_routes_plugin_ui_to_registered_presenter(mm):
    from gateway.config import Platform
    from hermes_fork.mattermost_native import session
    from hermes_fork.ui.bridge import PluginUI
    agent = SimpleNamespace()
    calls = []

    def presenter(route, payload, timeout):
        calls.append((route.chat_id, route.metadata, route.user_id, payload, timeout))
        return {"surface": "mattermost", "payload": {"answers": {}}}

    session.register_presenter("fork-ask/questions", presenter)
    try:
        route = session.bind(mm.turn(), agent, config=mm.config)
        assert route is not None and session.route_for(agent) is route
        ui = PluginUI("fork-ask", agent)
        assert ui.available
        assert ui.request("fork-ask/questions", {"questions": []}, timeout=30) == \
            {"surface": "mattermost", "payload": {"answers": {}}}
        assert calls == [("ch1", {"thread_id": "root1"}, "u1", {"questions": []}, 30.0)]
        # A kind nobody presents falls back (None), like a UI without a contributor.
        assert ui.request("fork-ask/other", {}, timeout=1) is None
        session.release(agent, route)
        assert session.route_for(agent) is None and ui.request("fork-ask/questions", {}, timeout=1) is None
        # Other platforms and an explicit opt-out never bind.
        assert session.bind(mm.turn(platform=Platform.TELEGRAM), agent, config=mm.config) is None
        assert session.bind(mm.turn(), agent, config={"fork": {"mattermost_native": {"enabled": False}}}) is None
    finally:
        session.unregister_presenter("fork-ask/questions", presenter)


def test_turn_installer_binds_and_releases_the_route(mm, monkeypatch):
    """The fork-owned turn wrapper (no new upstream anchor) binds Mattermost turns only."""
    from hermes_fork.human_input_bridge import installers
    from hermes_fork.mattermost_native import session
    monkeypatch.setattr("hermes_cli.config.load_config_readonly", lambda: mm.config)
    monkeypatch.setattr("gateway.run_turn_progress.local_viewer_turn", lambda turn: False)
    seen = []

    class Runner:
        _approval_owner = None

        def _run_conversation_with_approval(self, agent):
            seen.append(session.route_for(agent))
            return "done"

        def _approval_notify_sync(self, data):
            return None

        async def _send_shared_clarify(self, entry, **kwargs):
            return None

    installers.install_turn_runner(Runner)
    runner = Runner()
    runner._ctx = mm.turn()._ctx
    runner._schedule = mm.turn()._schedule
    agent = SimpleNamespace()
    assert runner._run_conversation_with_approval(agent) == "done"
    assert isinstance(seen[0], session.Route)
    assert session.route_for(agent) is None


# -- the card wait: typed replies, callbacks, cancellation ---------------------------------------

def _card(mm, agent=None):
    from hermes_fork.mattermost_native import session
    route = session.bind(mm.turn(), agent or SimpleNamespace(), config=mm.config)

    class Target:
        async def on_action(self, card, body, action, context):
            card.signal()
            return {"update": {"message": f"clicked {action}"}}

        async def on_dialog(self, card, body, kind, submission):
            return {}

    return route.card(Target())


def test_card_wait_takes_a_typed_thread_reply_through_the_gateway_intercept(mm):
    from tools import clarify_gateway as clarify
    card = _card(mm)
    try:
        assert card.interactive
        assert card.post("hello", [{"text": "q", "actions": [card.button("go", "Go")]}])
        posted = mm.fake.posts[card.post_id]
        assert posted["root_id"] == "root1" and posted["channel_id"] == "ch1"
        # The server keeps the integration (url + secret context); clients never see it.
        assert posted["props"]["attachments"][0]["actions"][0]["integration"]["context"]["t"] == card.token
        got = []
        waiter = threading.Thread(target=lambda: got.append(card.wait(30, "Pick one")))
        waiter.start()
        wait_until(lambda: clarify.has_pending("sk1"), what="card registered a typed-reply waiter")
        assert clarify.attempt_text_response_for_session("sk1", "anything at all") == clarify.TEXT_RESOLVED
        waiter.join(5)
        assert got == [("text", "anything at all")]
        assert not clarify.has_pending("sk1")
    finally:
        card.close()


def test_card_wait_wakes_on_a_verified_click_and_refuses_other_users(mm):
    from tools import clarify_gateway as clarify
    card = _card(mm)
    try:
        card.post("hello", [{"text": "q", "actions": [card.button("go", "Go")]}])
        got = []
        waiter = threading.Thread(target=lambda: got.append(card.wait(30)))
        waiter.start()
        wait_until(lambda: clarify.has_pending("sk1"))
        refused = mm.run(mm.fake.click(card.post_id, "go", user_id="intruder"))
        assert "Only the person who was asked" in refused["ephemeral_text"]
        assert waiter.is_alive()
        # A click relayed for another post (stale/forged binding) is refused too.
        assert mm.run(mm.fake.click(card.post_id, "go", context={**mm.fake.action(card.post_id, "go")[
            "integration"]["context"], "t": "forged"}))["ephemeral_text"]
        reply = mm.run(mm.fake.click(card.post_id, "go"))
        assert reply == {"update": {"message": "clicked go"}}
        waiter.join(5)
        assert got == [("signal", None)]
    finally:
        card.close()
    assert mm.run(mm.fake.click(card.post_id, "go"))["ephemeral_text"] == "This card is no longer active."


def test_card_wait_times_out_and_is_cancelled_by_session_clear(mm):
    from tools import clarify_gateway as clarify
    card = _card(mm)
    try:
        card.post("hello", [])
        assert card.wait(0.2) == ("timeout", None)
        got = []
        waiter = threading.Thread(target=lambda: got.append(card.wait(30)))
        waiter.start()
        wait_until(lambda: clarify.has_pending("sk1"))
        assert clarify.clear_session("sk1") == 1  # /new, shutdown
        waiter.join(5)
        assert got == [("cancelled", None)]
    finally:
        card.close()


def test_dialog_opens_with_the_trigger_and_submission_is_verified(mm):
    from hermes_fork.mattermost_native import session
    route = session.bind(mm.turn(), SimpleNamespace(), config=mm.config)
    submitted = []

    class Target:
        async def on_action(self, card, body, action, context):
            await card.open_dialog(body["trigger_id"], "note", {"title": "Note", "elements": []})
            return {}

        async def on_dialog(self, card, body, kind, submission):
            submitted.append((kind, submission))
            return {}

    card = route.card(Target())
    try:
        card.post("hello", [{"text": "q", "actions": [card.button("n0", "Note")]}])
        mm.run(mm.fake.click(card.post_id, "n0"))
        dialog = mm.fake.dialogs[0]
        assert dialog["trigger_id"] == "trigger-1" and dialog["url"].endswith("/hermes/mattermost/dialog")
        assert mm.run(mm.fake.submit(dialog, {"text": "x"}, user_id="intruder"))["error"]
        assert mm.run(mm.fake.submit(dialog, {"text": "x"}, cancelled=True)) == {}
        assert mm.run(mm.fake.submit(dialog, {"text": "hi"})) == {}
        assert submitted == [("note", {"text": "hi"})]
    finally:
        card.close()


# -- exec approval on the real adapter (mattermost-native-approval anchor) -------------------------

def _approval(mm, monkeypatch, *, request_id="req-1"):
    resolved, observers = [], []
    monkeypatch.setattr("tools.approval.resolve_gateway_approval",
                        lambda key, choice, request_id=None, **_: resolved.append((key, choice, request_id)) or 1)
    monkeypatch.setattr("tools.approval.observe_gateway_settle",
                        lambda key, rid, observer: observers.append(observer) or True)
    result = mm.run(mm.adapter.send_exec_approval(
        chat_id="ch1", command="rm -rf /tmp/x", session_key="sk1", description="deletes files",
        metadata={"thread_id": "root1"}, request_id=request_id))
    return result, resolved, observers


def test_adapter_renders_native_approval_buttons(mm, monkeypatch):
    from hermes_fork.mattermost_native import session
    assert type(mm.adapter).supports_exec_approval_buttons()
    session.bind(mm.turn(), SimpleNamespace(), config=mm.config)
    result, resolved, observers = _approval(mm, monkeypatch)
    assert result.success and result.message_id
    post = mm.fake.posts[result.message_id]
    assert post["root_id"] == "root1"
    assert mm.fake.action_ids(result.message_id) == ["approveonce", "approvesession", "approvealways", "approvedeny"]
    assert "rm -rf /tmp/x" in post["props"]["attachments"][0]["text"]

    refused = mm.run(mm.fake.click(result.message_id, "approveonce", user_id="intruder"))
    assert refused["ephemeral_text"] and resolved == []
    captured = mm.fake.action(result.message_id, "approveonce")
    reply = mm.run(mm.fake.click(result.message_id, "approveonce"))
    assert resolved == [("sk1", "once", "req-1")]
    settled = reply["update"]["props"]["attachments"][0]
    assert "actions" not in settled and "@josh" in settled["footer"]
    # Exactly once: a duplicate/stale click on the retired card resolves nothing.
    assert mm.run(mm.fake.click(result.message_id, action=captured))["ephemeral_text"]
    assert resolved == [("sk1", "once", "req-1")]
    observers[0]("resolved")  # the wait settling afterwards must not re-edit the decided card
    assert mm.fake.patches == []


def test_approval_answered_elsewhere_drops_the_buttons(mm, monkeypatch):
    from hermes_fork.mattermost_native import session
    session.bind(mm.turn(), SimpleNamespace(), config=mm.config)
    result, resolved, observers = _approval(mm, monkeypatch)
    captured = mm.fake.action(result.message_id, "approvedeny")
    observers[0]("resolved")  # e.g. /approve typed in the thread
    wait_until(lambda: mm.fake.patches, what="card patched")
    post_id, body = mm.fake.patches[0]
    assert post_id == result.message_id and "actions" not in body["props"]["attachments"][0]
    assert mm.run(mm.fake.click(result.message_id, action=captured))["ephemeral_text"]
    assert resolved == []


def test_approval_without_callbacks_falls_back_to_the_text_prompt(monkeypatch):
    from hermes_fork.mattermost_native import session
    harness = Harness(callbacks=False)
    try:
        session.bind(harness.turn(), SimpleNamespace(), config=harness.config)
        result, _resolved, _observers = _approval(harness, monkeypatch)
        assert not result.success and harness.fake.created == []
    finally:
        harness.close()
