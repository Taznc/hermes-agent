"""The archive gate's producer-registry table names modules that exist and expose what it reads.

``hermes_fork.session_archive.activity`` observes live work through ``sys.modules.get(<module>)``.
When upstream moves a producer (``tools.delegate_tool_registry`` -> ``agent.subagents.registry`` in the
ada538d862a4 package moves, with no compatibility shim) the stale key returns None forever and the
live-subagent / async-delegation / background-process checks are silently skipped: an archive would
proceed over live work. This contract fails instead.
"""

from __future__ import annotations

import importlib

import pytest

from hermes_fork.session_archive import activity


@pytest.mark.parametrize("role", sorted(activity.LIVE_WORK_MODULES))
def test_live_work_module_resolves_with_the_attributes_the_gate_reads(role):
    module_name, attributes = activity.LIVE_WORK_MODULES[role]
    module = importlib.import_module(module_name)  # a stranded key raises ModuleNotFoundError here
    missing = [name for name in attributes if not hasattr(module, name)]
    assert not missing, f"{module_name} no longer exposes {missing} (role {role!r})"


def test_gate_reads_the_loaded_registry_module():
    """Once the producer is loaded, the gate's lookup returns that module, never None."""
    for role, (module_name, _) in activity.LIVE_WORK_MODULES.items():
        importlib.import_module(module_name)
        assert activity._live_module(role) is importlib.import_module(module_name), role
