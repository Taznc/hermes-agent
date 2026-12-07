"""The fork-ci-routing anchor routes fork update-path modules to e2e_upgrade."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from hermes_fork.ci_routing import fork_update_owners

_REPO = Path(__file__).resolve().parents[2]


def _classifier():
    spec = importlib.util.spec_from_file_location(
        "_fork_test_classify_changes", _REPO / "scripts/ci/classify_changes.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_owned_paths_exist():
    for path in fork_update_owners():
        assert (_REPO / path).is_file(), path


def test_anchor_routes_fork_update_modules_to_upgrade_lane():
    cc = _classifier()
    for path in (*fork_update_owners(), "hermes_fork/__init__.py"):
        assert cc.classify([path])["e2e_upgrade"], path


def test_unrelated_fork_module_is_not_routed():
    cc = _classifier()
    assert not cc.classify(["hermes_fork/kanban/weekly_usage.py"])["e2e_upgrade"]
