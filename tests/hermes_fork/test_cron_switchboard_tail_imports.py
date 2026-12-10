"""Fork delivery lanes keep upstream's completion-tail invariant (``cron/__init__.py``).

A cron run's delivery runs minutes after the job body; a first-time import there resolves against
whatever is on disk after an in-place update. Upstream's probe (``tests/cron/test_completion_tail_
imports.py``) covers its own lanes; this runs the same probe through the fork's ``switchboard``
lane (``cron-switchboard`` anchor in ``_deliver_result``), so a lazy ``hermes_fork`` import added
on that path fails here instead of in a live worker.
"""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from tests.cron.test_completion_tail_imports import _REPO, _RUN


@pytest.mark.parametrize("deliver", ["switchboard", "switchboard,local"])
def test_switchboard_lane_imports_no_fork_module_after_the_body(tmp_path, deliver):
    proc = subprocess.run(
        [sys.executable, "-c", _RUN, str(_REPO), str(tmp_path / "home"), "ok", deliver],
        capture_output=True, text=True, timeout=180, cwd=_REPO, check=False,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["processed"] and result["ledger"] == "completed", result
    assert not [m for m in result["moved"] if m.split(".")[0] == "hermes_fork"], result
    assert not any("changed on disk" in (error or "") for error in result["errors"]), result
