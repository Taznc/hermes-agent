"""X04 fork client surfaces: ``prompt.submit {surface: "switchboard"}`` is admitted, and the note a plugin
registers with ``ctx.fork.register_surface_note`` reaches that turn's model input only."""

import types

import pytest

from hermes_fork import client_surfaces
from hermes_fork.plugin_context import ForkPluginContext


@pytest.fixture(autouse=True)
def _clean_registry():
    saved = {k: dict(v) for k, v in client_surfaces._notes.items()}
    client_surfaces._notes.clear()
    yield
    client_surfaces._notes.clear()
    client_surfaces._notes.update(saved)


def test_upstream_surfaces_are_kept_and_fork_surfaces_added():
    from gateway import session_surface

    assert {"hud", "voice-live", "switchboard"} <= set(session_surface.SURFACES)
    assert {"hud", "voice-live", "switchboard"} <= set(session_surface._SURFACE_NOTES)


def test_legacy_submit_path_sees_the_widened_set():
    from tui_gateway import methods_prompt

    assert "switchboard" in methods_prompt._CLIENT_SURFACES


def test_install_is_idempotent_on_the_session_surface_namespace():
    from gateway import session_surface

    namespace = session_surface.__dict__
    before = {name: namespace[name] for name in ("SURFACES", "submit_surface_fields", "admit_surface",
                                                 "restore_surface")}
    renderer = namespace["_SURFACE_NOTES"]["switchboard"]
    client_surfaces.install(namespace)  # a re-executed anchor must not double-wrap admission
    assert {name: namespace[name] for name in before} == before
    assert namespace["_SURFACE_NOTES"]["switchboard"] is renderer
    assert session_surface.admit_surface({"surface": "switchboard", "surface_context": {"app": "x"}}) == {
        "surface_v1": {"surface": "switchboard", "surface_context": {"app": "x"}}}


def test_switchboard_surface_is_admitted_and_restorable():
    from gateway.session_surface import admit_surface, restore_surface

    committed = admit_surface({"surface": "switchboard"})
    assert committed == {"surface_v1": {"surface": "switchboard"}}
    assert restore_surface(committed["surface_v1"]) == {"surface": "switchboard"}


def test_unknown_surface_is_still_refused():
    from gateway.session_surface import admit_surface
    from persistence.core.errors import AuthorityRefusal

    with pytest.raises(AuthorityRefusal):
        admit_surface({"surface": "telegram"})


def test_no_registered_note_renders_nothing():
    from gateway.session_surface import surface_note

    assert surface_note({"surface": "switchboard"}) == ""


def test_registered_notes_render_in_order_and_callables_are_read_per_turn():
    from gateway.session_surface import surface_note

    calls = []
    client_surfaces.register_note("switchboard", "a", "First note.")
    client_surfaces.register_note("switchboard", "b", lambda: calls.append(1) or "Second note.")
    assert surface_note({"surface": "switchboard"}) == "First note.\n\nSecond note."
    surface_note({"surface": "switchboard"})
    assert len(calls) == 2


def test_a_failing_note_is_skipped():
    from gateway.session_surface import surface_note

    client_surfaces.register_note("switchboard", "bad", lambda: 1 / 0)
    client_surfaces.register_note("switchboard", "ok", "Fine.")
    assert surface_note({"surface": "switchboard"}) == "Fine."


def test_register_refuses_unknown_surfaces_and_bad_notes():
    with pytest.raises(ValueError):
        client_surfaces.register_note("hud", "p", "x")
    with pytest.raises(TypeError):
        client_surfaces.register_note("switchboard", "p", 42)


def test_ctx_fork_register_surface_note_and_unload():
    unloads = []
    ctx = types.SimpleNamespace(plugin_id="switchboard-alerts", on_unload=unloads.append)
    fork = ForkPluginContext(ctx)
    assert fork.SURFACE_NOTES_VERSION == 2
    assert client_surfaces.VERSION == 2
    fork.register_surface_note("switchboard", "Suggest replies.")
    assert client_surfaces.note_for("switchboard") == "Suggest replies."
    for fn in unloads:
        fn()
    assert client_surfaces.note_for("switchboard") == ""


def test_the_note_rides_the_turn_not_the_system_prompt():
    from gateway.session_surface import arm_surface_turn, surface_turn_scope

    client_surfaces.register_note("switchboard", "p", "Suggest replies.")
    agent = types.SimpleNamespace(valid_tool_names=set())
    with surface_turn_scope({"surface": "switchboard"}):
        arm_surface_turn(agent)
    assert agent._gateway_turn_context_notes == "Suggest replies."
    # The plain app window (no surface) gets nothing.
    arm_surface_turn(agent)
    assert agent._gateway_turn_context_notes == ""



# ── X04 v2: surface_context ──────────────────────────────────────────────────────────────────

CONTEXT = {"app": "switchboard", "hub_version": "0.9.1", "client_kind": "mac", "client_version": "1.4.0",
           "device_name": "Josh's MacBook", "role": "owner"}


def _refused(params):
    from gateway.session_surface import admit_surface
    from persistence.core.errors import AuthorityRefusal

    with pytest.raises(AuthorityRefusal):
        admit_surface(params)


def test_valid_context_is_admitted_inside_surface_v1_and_rendered_by_a_one_arg_note():
    from gateway.session_surface import admit_surface, surface_note

    seen = []
    client_surfaces.register_note("switchboard", "p", lambda ctx: seen.append(ctx) or f"kind={ctx.get('client_kind')}")
    committed = admit_surface({"surface": "switchboard", "surface_context": dict(CONTEXT)})
    assert committed == {"surface_v1": {"surface": "switchboard", "surface_context": CONTEXT}}
    assert surface_note(committed["surface_v1"]) == "kind=mac"
    assert seen == [CONTEXT]
    # Each note gets its own copy: mutating it never reaches the committed surface.
    seen[0]["role"] = "member"
    assert committed["surface_v1"]["surface_context"]["role"] == "owner"


def test_zero_arg_and_string_notes_still_work_beside_a_one_arg_note():
    from gateway.session_surface import surface_note

    client_surfaces.register_note("switchboard", "v1", lambda: "Quick replies.")
    client_surfaces.register_note("switchboard", "s", "Static.")
    client_surfaces.register_note("switchboard", "v2", lambda ctx: f"device={ctx.get('device_name', '?')}")
    committed = {"surface": "switchboard", "surface_context": {"device_name": "Pixel"}}
    assert surface_note(committed) == "Quick replies.\n\nStatic.\n\ndevice=Pixel"
    # No context: one-arg notes get {}.
    assert surface_note({"surface": "switchboard"}) == "Quick replies.\n\nStatic.\n\ndevice=?"


def test_note_arity_is_checked_at_register_time():
    with pytest.raises(TypeError):
        client_surfaces.register_note("switchboard", "p", lambda a, b: "x")
    # Optional parameters keep the v1 zero-arg call.
    client_surfaces.register_note("switchboard", "opt", lambda a=None: "v1" if a is None else "v2")
    assert client_surfaces.note_for("switchboard", {"app": "x"}) == "v1"


def test_context_needs_a_fork_surface_on_canonical_admission():
    _refused({"surface_context": {"app": "switchboard"}})
    _refused({"surface": "hud", "surface_context": {"app": "switchboard"}})
    _refused({"surface": "voice-live", "surface_context": {"app": "switchboard"}})


@pytest.mark.parametrize("context", [
    {"App": "x"},
    {"1app": "x"},
    {"app-name": "x"},
    {"a" * 33: "x"},
    {f"k{i}": "x" for i in range(9)},
    {"app": "x" * 81},
    {"app": ""},
    {"app": "\x00\x07"},
    {"app": 1},
    {"app": None},
    {"app": {"nested": "x"}},
    ["app", "x"],
    "app=x",
])
def test_bad_contexts_are_refused(context):
    _refused({"surface": "switchboard", "surface_context": context})


def test_limits_are_inclusive():
    ctx = {f"k{i}": "x" * 80 for i in range(8)}
    ctx["k0"] = "y"
    ctx[("a" * 32)] = ctx.pop("k1")
    assert client_surfaces.admit_context("switchboard", ctx) == ctx


def test_non_printables_are_stripped():
    from gateway.session_surface import admit_surface

    committed = admit_surface({"surface": "switchboard",
                               "surface_context": {"device_name": " Josh\x00's\u200b Mac\nBook\x1b "}})
    assert committed["surface_v1"]["surface_context"] == {"device_name": "Josh's MacBook"}


def test_empty_context_commits_nothing_extra():
    from gateway.session_surface import admit_surface

    assert admit_surface({"surface": "switchboard", "surface_context": {}}) == {"surface_v1": {"surface": "switchboard"}}


def test_submit_fields_forward_the_context_for_admission():
    from gateway.session_surface import submit_surface_fields

    assert submit_surface_fields({"text": "x", "surface": "switchboard", "surface_context": CONTEXT}) == {
        "surface": "switchboard", "surface_context": CONTEXT}
    assert submit_surface_fields({"text": "x", "surface": "hud"}) == {"surface": "hud"}


def test_restore_round_trips_a_committed_context_and_rejects_tampering():
    from gateway.session_surface import admit_surface, restore_surface
    from persistence.core.errors import AuthorityRefusal

    committed = admit_surface({"surface": "switchboard", "surface_context": dict(CONTEXT),
                               "client": None})["surface_v1"]
    assert restore_surface(dict(committed)) == committed
    for tampered in (
        {**committed, "surface_context": {**CONTEXT, "role": "x" * 81}},
        {**committed, "surface_context": {"Bad": "x"}},
        {**committed, "surface_context": {"device_name": "a\x00b"}},  # not what admission commits
        {**committed, "surface_context": {}},
        {**committed, "surface_context": "owner"},
        {"surface": "hud", "surface_context": {"app": "switchboard"}},
        {"surface_context": {"app": "switchboard"}},
        {**committed, "smuggled": True},
    ):
        with pytest.raises(AuthorityRefusal):
            restore_surface(tampered)
    # v1 shapes are unaffected.
    assert restore_surface({"surface": "switchboard"}) == {"surface": "switchboard"}


def test_wire_contracts_accept_surface_context_on_both_paths():
    from tui_gateway.contracts.registry import CANONICAL_METHODS, METHODS, canonical_param_problems, validate_params

    params = {"session_id": "s", "text": "x", "surface": "switchboard", "surface_context": CONTEXT}
    assert validate_params(METHODS["prompt.submit"], params) == (params, None)
    assert canonical_param_problems(CANONICAL_METHODS["prompt.submit"], params) == []
    # Still closed to anything else.
    assert canonical_param_problems(CANONICAL_METHODS["prompt.submit"], {**params, "smuggled": 1}) == ["smuggled"]


def test_generator_renders_upstreams_submit_models():
    from hermes_fork.gateway.registry import upstream_only
    from tui_gateway.contracts.canonical_sessions import CanonicalSubmitParams
    from tui_gateway.contracts.prompt_voice import PromptSubmitParams
    from tui_gateway.contracts.registry import CANONICAL_METHODS, METHODS

    assert upstream_only(METHODS)["prompt.submit"].params is PromptSubmitParams
    assert upstream_only(CANONICAL_METHODS)["prompt.submit"].params is CanonicalSubmitParams
    assert "surface_context" not in PromptSubmitParams.model_fields


@pytest.mark.asyncio
async def test_canonical_submit_commits_the_context_and_the_note_reads_it(tmp_path, monkeypatch):
    """End to end through ``AuthorityConnection``: the wire key passes the contract and the
    ``session_controls`` / ``session_authority`` allowlists, is committed inside ``surface_v1`` and reaches
    the one-arg note on that turn only; a context without a fork surface is refused."""
    from gateway.session_controls import AuthorityConnection
    from gateway.session_surface import surface_turn_note
    from tests.gateway.test_surface_admission import _authority

    client_surfaces.register_note("switchboard", "p", lambda ctx: f"device={ctx.get('device_name', '-')}")
    seen = []

    async def answer(event):
        seen.append((event.text, surface_turn_note(types.SimpleNamespace(valid_tool_names=set()))))
        return "ok"

    authority = await _authority(tmp_path, monkeypatch, answer)
    connection = AuthorityConnection(authority, object(), {"user_id": "owner"})
    try:
        await connection.dispatch({"id": 1, "method": "session.resume", "params": {"session_id": "s"}})
        reply = await connection.dispatch({"id": 2, "method": "prompt.submit", "params": {
            "session_id": "s", "submission_id": "sb", "text": "hi", "surface": "switchboard",
            "surface_context": {"device_name": "Josh's MacBook", "role": "owner"}}})
        assert reply["result"]["status"] == "queued", reply
        await authority.sessions["s"].task
        plain = await connection.dispatch({"id": 3, "method": "prompt.submit", "params": {
            "session_id": "s", "submission_id": "typed", "text": "again", "surface": "switchboard"}})
        assert plain["result"]["status"] == "queued", plain
        await authority.sessions["s"].task
        for rid, params in enumerate(({"surface_context": {"app": "switchboard"}},
                                      {"surface": "hud", "surface_context": {"app": "switchboard"}},
                                      {"surface": "switchboard", "surface_context": {"app": 1}}), start=4):
            refused = await connection.dispatch({"id": rid, "method": "prompt.submit", "params": {
                "session_id": "s", "submission_id": f"bad{rid}", "text": "x", **params}})
            assert refused["error"]["message"] == "invalid_params", refused
    finally:
        await connection.close()

    rows = {row.request_id: row for row in authority.persistence.admissions.list(session_id="s", pending_only=False)}
    assert rows["sb"].payload["surface_v1"] == {
        "surface": "switchboard", "surface_context": {"device_name": "Josh's MacBook", "role": "owner"}}
    assert rows["typed"].payload["surface_v1"] == {"surface": "switchboard"}
    assert not any(rid.startswith("bad") for rid in rows)
    assert seen == [("hi", "device=Josh's MacBook"), ("again", "device=-")]


# ── legacy TUI path (tui_gateway prompt.submit + _hud_surface_note) ─────────────────────────


def _legacy_session():
    import threading

    return {"agent": types.SimpleNamespace(valid_tool_names=set()), "session_key": "session-key", "history": [],
            "history_lock": threading.Lock(), "history_version": 0, "running": True, "transport": None,
            "attached_images": []}


@pytest.fixture
def legacy_session():
    from tui_gateway import server

    session = _legacy_session()
    server._sessions["sid"] = session
    yield session
    server._sessions.pop("sid", None)


def test_legacy_path_passes_the_context_to_the_note(legacy_session):
    from tui_gateway import server

    client_surfaces.register_note("switchboard", "p", lambda ctx: f"[{ctx.get('client_kind')}|{ctx.get('role')}]")
    server._methods["prompt.submit"](
        "r1", {"session_id": "sid", "text": "hi", "queued": True, "surface": "switchboard", "surface_context": CONTEXT})
    assert legacy_session["surface_context"] == CONTEXT
    assert server._hud_surface_note(legacy_session) == "[mac|owner]"


@pytest.mark.parametrize("params", [
    {},
    {"surface": "switchboard", "surface_context": {"Bad": "x"}},
    {"surface": "switchboard", "surface_context": {"app": "x" * 81}},
    {"surface": "hud", "surface_context": {"app": "switchboard"}},
    {"surface_context": {"app": "switchboard"}},
])
def test_legacy_path_stores_empty_context_when_absent_or_invalid(legacy_session, params):
    from tui_gateway import server

    legacy_session["surface_context"] = {"stale": "x"}
    server._methods["prompt.submit"]("r1", {"session_id": "sid", "text": "hi", "queued": True, **params})
    assert legacy_session["surface_context"] == {}


def test_hud_surface_note_with_session_dict_carrying_context():
    from tui_gateway import server

    client_surfaces.register_note("switchboard", "p", lambda ctx: ctx.get("device_name", ""))
    session = {"client_surface": "switchboard", "surface_context": {"device_name": "iPhone"},
               "agent": types.SimpleNamespace(valid_tool_names=set())}
    assert server._hud_surface_note(session) == "iPhone"
    session.pop("surface_context")
    assert server._hud_surface_note(session) == ""
