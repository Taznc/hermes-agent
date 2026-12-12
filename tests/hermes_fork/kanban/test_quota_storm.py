"""Quota storms (``hermes_fork.kanban.quota_storm``): the 2026-11-08 double-exhaustion shape.

Anthropic answered the first call with a 429 and a 31.5 h reset (``Retry-After: 113311``). The
only fallback (Codex) sat in a ~4.5 h credential-pool cooldown and was skipped. Before the fix,
every unattended worker then slept 2 x 600 s, retried a third time, exited 75 and was respawned
300 s later, for ~5 h.

The turn tests drive the REAL ``AIAgent.run_conversation`` retry loop through the
``quota-storm-fast-fail`` anchor. Only the API call raises, the backoff sleep records its wait
instead of sleeping, and Codex's pool is a real ``CredentialPool`` in cooldown. The respawn
tests drive the REAL ``dispatch_once`` on an isolated board, through the existing
``pr-requeue-recovery`` anchor.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from agent.credential_pool import STATUS_EXHAUSTED, STATUS_OK, CredentialPool, PooledCredential
from agent.retry_utils import RETRY_AFTER_CAP_S
from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd
from hermes_cli.turn_exit import turn_exit_code
from hermes_fork.kanban import quota_storm as qs
from run_agent import AIAgent

ANTHROPIC_RESET_S = 113_311  # 31.5 h, the 11-08 cooldown
CODEX_RESET_S = 4.5 * 3600
CODEX = {"provider": "openai-codex", "model": "gpt-6-sol"}

_KANBAN_ENV = (
    "HERMES_KANBAN_DB", "HERMES_KANBAN_BOARD", "HERMES_KANBAN_TASK", "HERMES_KANBAN_WORKSPACE",
    "HERMES_KANBAN_WORKSPACES_ROOT", "HERMES_KANBAN_CLAIM_LOCK", "HERMES_KANBAN_RUN_ID",
    "HERMES_KANBAN_PIN_HOME", "HERMES_KANBAN_DISPATCH_IN_GATEWAY", "HERMES_SESSION_SOURCE",
)


@pytest.fixture
def board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in _KANBAN_ENV:
        monkeypatch.delenv(var, raising=False)
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert str(kb.kanban_db_path()).startswith(str(tmp_path)), "NOT ISOLATED"
    kb.init_db()
    config = {"kanban": {"failure_limit": 1000}, "fallback": {"min_switch_reset_seconds": 0}}
    import hermes_cli.config as cfgmod
    import hermes_cli.profiles as profmod
    monkeypatch.setattr(cfgmod, "load_config", lambda *a, **k: config)
    monkeypatch.setattr(profmod, "profile_exists", lambda name: True)
    monkeypatch.setattr(kbd, "reap_worker_zombies", list)
    with kbc.connect() as conn:
        yield SimpleNamespace(conn=conn, config=config, monkeypatch=monkeypatch)


def _bind_worker(env, title="storm card", assignee="coder") -> str:
    """A claimed card whose attempt this test process plays (the env the dispatcher binds)."""
    tid = kb.create_task(env.conn, title=title, assignee=assignee)
    claimed = kb.claim_task(env.conn, tid, ttl_seconds=3600)
    env.monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    env.monkeypatch.setenv("HERMES_KANBAN_DB", str(kb.kanban_db_path()))
    env.monkeypatch.setenv("HERMES_KANBAN_RUN_ID", str(claimed.current_run_id))
    env.monkeypatch.setenv("HERMES_SESSION_SOURCE", "kanban")
    return tid


def _codex_pool(*, exhausted: bool) -> CredentialPool:
    now = time.time()
    entry = PooledCredential(
        provider="openai-codex", id="codex-1", label="codex-1", auth_type="oauth", priority=1,
        source="manual", access_token="tok", last_status=STATUS_EXHAUSTED if exhausted else STATUS_OK,
        last_status_at=now, last_error_code=429 if exhausted else None,
        last_error_reset_at=now + CODEX_RESET_S if exhausted else None,
    )
    return CredentialPool("openai-codex", [entry])


@pytest.fixture
def codex(monkeypatch):
    """Codex's real pool; every other provider has none."""
    state = {"exhausted": True}

    def load_pool(provider):
        if provider == "openai-codex":
            return _codex_pool(exhausted=state["exhausted"])
        return CredentialPool(provider, [])

    monkeypatch.setattr("agent.credential_pool.load_pool", load_pool)
    return state


def _agent(platform=None) -> AIAgent:
    tool = {"type": "function", "function": {"name": "web_search", "description": "t",
                                             "parameters": {"type": "object", "properties": {}}}}
    with (
        patch("tools.schemas.get_tool_definitions", return_value=[tool]),
        patch("tools.schemas.check_toolset_requirements", return_value={}),
        patch("agent.process_bootstrap.OpenAI"),
    ):
        agent = AIAgent(api_key="placeholder", base_url="https://openrouter.ai/api/v1",
                        quiet_mode=True, skip_context_files=True, skip_memory=True, platform=platform)
    agent.client = MagicMock()
    agent.provider = "anthropic"  # the 11-08 primary; the route itself stays the mocked client
    agent._primary_runtime = {**(agent._primary_runtime or {}), "provider": "anthropic"}
    agent._fallback_chain = [dict(CODEX)]
    agent._fallback_index = 0
    agent._persist_session = lambda *a, **k: None
    agent._save_trajectory = lambda *a, **k: None
    return agent


class _Anthropic429(Exception):
    def __init__(self, retry_after=ANTHROPIC_RESET_S):
        super().__init__("Error code: 429 - Rate limit exceeded.")
        self.status_code = 429
        self.response = SimpleNamespace(headers={"retry-after": str(retry_after)})


def _run_turn(agent, monkeypatch, retry_after=ANTHROPIC_RESET_S) -> SimpleNamespace:
    """One turn against a provider that keeps answering 429; records every backoff wait."""
    calls, waits = [], []

    def api_call(_kwargs):
        calls.append(time.time())
        raise _Anthropic429(retry_after)

    def sleep(_agent, wait_time, *_a, **_k):
        waits.append(wait_time)  # the wait the loop chose; nothing actually sleeps

    agent._interruptible_api_call = api_call
    monkeypatch.setattr("agent.turn_api_error.interruptible_backoff_sleep", sleep)
    started = time.monotonic()
    result = agent.run_conversation("work kanban task")
    return SimpleNamespace(result=result, api_calls=len(calls), waits=waits,
                           slept=sum(waits), wall=time.monotonic() - started)


def _hold_rows(conn):
    try:
        return conn.execute("SELECT provider, until, reason, task_id FROM kanban_provider_backoff").fetchall()
    except kb.sqlite3.OperationalError:  # no hold was ever written on this board
        return []


# --- A2: one fast exit -----------------------------------------------------------------------

def test_double_exhaustion_exits_once_without_sleeping(board, codex, monkeypatch):
    tid = _bind_worker(board)
    turn = _run_turn(_agent(), monkeypatch)

    assert turn.api_calls == 1 and turn.waits == []
    assert turn.result.get("failure_reason") == "rate_limit"
    assert turn_exit_code(turn.result, kanban_worker=True) == kb.KANBAN_RATE_LIMIT_EXIT_CODE == 75

    # A3: the attempt carries a structured reset_at; the earliest route to reopen is Codex.
    (event,) = board.conn.execute(
        "SELECT payload, run_id FROM task_events WHERE task_id=? AND kind='quota_hold'", (tid,)).fetchall()
    detail = json.loads(event["payload"])
    assert event["run_id"] == kb.get_task(board.conn, tid).current_run_id
    assert detail["provider"] == "anthropic" and detail["profile"] == "coder"
    assert abs(detail["reset_at"] - (time.time() + CODEX_RESET_S)) < 60
    (row,) = _hold_rows(board.conn)
    assert row["provider"] == "anthropic@coder" and row["task_id"] == tid
    assert row["until"] == detail["until"] and abs(row["until"] - detail["reset_at"]) <= 1


def test_before_after_timings(board, codex, monkeypatch, record_property):
    """Same 11-08 turn with the anchor's predicate forced off (the pre-fix loop) vs live."""
    _bind_worker(board)
    real = qs.unattended_quota_wall_ends_turn
    monkeypatch.setattr(qs, "unattended_quota_wall_ends_turn", lambda *a, **k: False)
    before = _run_turn(_agent(), monkeypatch)
    monkeypatch.setattr(qs, "unattended_quota_wall_ends_turn", real)
    after = _run_turn(_agent(), monkeypatch)

    assert before.waits == [RETRY_AFTER_CAP_S, RETRY_AFTER_CAP_S] and before.api_calls == 3
    assert after.waits == [] and after.api_calls == 1
    for result in (before.result, after.result):
        assert turn_exit_code(result, kanban_worker=True) == 75
    timings = {"before": {"api_calls": before.api_calls, "backoff_s": before.slept},
               "after": {"api_calls": after.api_calls, "backoff_s": after.slept}}
    record_property("quota_storm_timings", json.dumps(timings))


# --- A2: what must NOT change ----------------------------------------------------------------

def test_attended_chat_keeps_waiting(board, codex, monkeypatch):
    """An attended CLI session (even with a stray Kanban pin) still waits out its Retry-After."""
    _bind_worker(board)
    monkeypatch.delenv("HERMES_SESSION_SOURCE")
    turn = _run_turn(_agent(platform="cli"), monkeypatch)
    assert turn.waits == [RETRY_AFTER_CAP_S, RETRY_AFTER_CAP_S] and turn.api_calls == 3
    assert _hold_rows(board.conn) == []


def test_unattended_non_kanban_run_keeps_waiting(board, codex, monkeypatch):
    """Cron / messaging / ``chat -q`` outside Kanban keep upstream's wait."""
    turn = _run_turn(_agent(platform="cron"), monkeypatch)
    assert turn.waits == [RETRY_AFTER_CAP_S, RETRY_AFTER_CAP_S] and turn.api_calls == 3


def test_reset_within_retry_cap_keeps_waiting(board, codex, monkeypatch):
    _bind_worker(board)
    turn = _run_turn(_agent(), monkeypatch, retry_after=300)
    assert turn.waits == [300, 300] and turn.api_calls == 3
    assert _hold_rows(board.conn) == []


def test_min_switch_reset_seconds_contract_keeps_the_wait(board, codex, monkeypatch):
    """The operator chose to ride out resets shorter than N s: the worker waits, it does not exit."""
    _bind_worker(board)
    board.config["fallback"]["min_switch_reset_seconds"] = ANTHROPIC_RESET_S + 3600
    turn = _run_turn(_agent(), monkeypatch)
    assert turn.waits == [RETRY_AFTER_CAP_S, RETRY_AFTER_CAP_S] and turn.api_calls == 3


def test_usable_fallback_is_never_fast_failed(board, codex):
    """A pending chain entry whose pool can serve keeps the turn alive (the fallback takes it)."""
    _bind_worker(board)
    codex["exhausted"] = False
    agent = _agent()
    assert qs.unattended_quota_wall_ends_turn(agent, _Anthropic429()) is False
    codex["exhausted"] = True
    assert qs.unattended_quota_wall_ends_turn(agent, _Anthropic429()) is True


def test_rotatable_primary_pool_is_never_fast_failed(board, codex):
    _bind_worker(board)
    agent = _agent()
    agent._credential_pool = SimpleNamespace(has_available=lambda **_: True, entries=lambda: [1, 2])
    assert qs.unattended_quota_wall_ends_turn(agent, _Anthropic429()) is False


# --- A3: next spawn not before reset ----------------------------------------------------------

def _end_rate_limited(conn, tid, *, ago=400):
    """What the reclaim books for an exit-75 attempt, ended ``ago`` s back (past the flat 300 s)."""
    run_id = kb.get_task(conn, tid).current_run_id
    conn.execute("UPDATE task_runs SET outcome='rate_limited', status='rate_limited', ended_at=? WHERE id=?",
                 (int(time.time()) - ago, run_id))
    conn.execute("UPDATE tasks SET status='ready', current_run_id=NULL, claim_lock=NULL, claim_expires=NULL, "
                 "worker_pid=NULL, last_failure_error=? WHERE id=?",
                 ("worker exited rate-limited (quota wall), requeued", tid))
    conn.commit()


def _tick(conn):
    return kbd.dispatch_once(conn, dry_run=True, failure_limit=1000)


def test_next_spawn_waits_for_the_reset_and_the_account_holds_together(board, codex, monkeypatch):
    tid = _bind_worker(board)
    assert turn_exit_code(_run_turn(_agent(), monkeypatch).result, kanban_worker=True) == 75
    _end_rate_limited(board.conn, tid)
    sibling = kb.create_task(board.conn, title="same account", assignee="coder")
    other_profile = kb.create_task(board.conn, title="other account", assignee="coder-lite")
    pinned = kb.create_task(board.conn, title="operator pinned to codex", assignee="coder",
                            model_override="gpt-6.1-sol", provider_override="openai-codex")
    (until,) = [r["until"] for r in _hold_rows(board.conn)]

    res = _tick(board.conn)
    guarded = dict(res.respawn_guarded)
    spawned = {t for t, *_ in res.spawned}
    # The flat 300 s cooldown is over, yet the card and its account sibling stay held.
    assert guarded[tid].startswith(qs.REASON) and guarded[sibling].startswith(qs.REASON)
    assert "anthropic@coder" in guarded[tid]
    assert {other_profile, pinned} <= spawned and not {tid, sibling} & spawned

    monkeypatch.setattr(time, "time", lambda: until - 60.0)  # the whole board's clock, a minute short
    assert qs.REASON in dict(_tick(board.conn).respawn_guarded).get(tid, "")
    monkeypatch.setattr(time, "time", lambda: until + 1.0)
    assert {tid, sibling} <= {t for t, *_ in _tick(board.conn).spawned}


@pytest.mark.parametrize(("reset_in", "held_for"), [
    (10, qs.HOLD_FLOOR_SECONDS),                     # floor: never shorter than the flat cooldown
    (3 * 3600, 3 * 3600),                            # the real reset
    (ANTHROPIC_RESET_S, qs.HOLD_CAP_SECONDS),        # cap: re-probe a far reset after 12 h
])
def test_hold_is_max_300_reset_capped_12h(board, reset_in, held_for):
    _bind_worker(board)
    now = time.time()
    assert qs.record_hold("anthropic", now + reset_in, now=now) == int(now + held_for)


def test_profile_on_another_provider_is_not_held(board, tmp_path):
    """The hold names an account: a profile whose configured primary is elsewhere keeps spawning."""
    _bind_worker(board, title="writer")
    qs.record_hold("anthropic", time.time() + 3 * 3600)
    profile = tmp_path / ".hermes" / "profiles" / "coder"
    profile.mkdir(parents=True)
    tid = kb.create_task(board.conn, title="codex profile card", assignee="coder")
    row = board.conn.execute("SELECT id, assignee FROM tasks WHERE id=?", (tid,)).fetchone()
    (profile / "config.yaml").write_text("model:\n  default: gpt-6.1-sol\n  provider: openai-codex\n")
    assert qs.hold_reason(board.conn, row) is None
    (profile / "config.yaml").write_text("model:\n  default: claude-opus-5-5\n  provider: anthropic\n")
    assert qs.hold_reason(board.conn, row).startswith(qs.REASON)


def test_board_without_holds_is_untouched(board):
    tid = kb.create_task(board.conn, title="plain", assignee="coder")
    row = board.conn.execute("SELECT id, assignee FROM tasks WHERE id=?", (tid,)).fetchone()
    assert qs.hold_reason(board.conn, row) is None  # table absent on a fresh board
    _bind_worker(board, title="writer")
    qs.record_hold("anthropic", time.time() - 10, now=time.time() - 400)  # an expired hold
    assert qs.hold_reason(board.conn, row) is None
