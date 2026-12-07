"""Every upstream test the fork marks strict-xfail still exists at the node id the table names.

``hermes_fork.testing.superseded_upstream`` matches collected items by node id. When upstream moves a
test file (``tests/tools/test_approval.py`` -> ``tests/approval/test_approval.py`` in the ada538d862a4
package moves) a stale id matches nothing: the strict xfail silently disappears and the upstream test
fails red against the fork policy instead. This fails first, naming the stale id.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from hermes_fork.testing.superseded_upstream import SUPERSEDED

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(f"_superseded_probe_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("nodeid", sorted(SUPERSEDED))
def test_superseded_node_id_resolves(nodeid):
    file_part, *names = nodeid.split("::")
    path = REPO_ROOT / file_part
    assert path.is_file(), f"{nodeid}: {file_part} no longer exists (upstream moved it?)"
    target = _load(path)
    for name in names:
        assert hasattr(target, name), f"{nodeid}: {name} not found"
        target = getattr(target, name)
