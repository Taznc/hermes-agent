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
    assert fork.SURFACE_NOTES_VERSION == 1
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
