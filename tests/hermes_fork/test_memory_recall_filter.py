"""``memory.skip_synthetic_recall`` (``hermes_fork.memory_recall_filter``).

Detection is tested against the REAL producers of the notices that made up ~49% of
production auto-recall queries (process-registry formatter, async-delegation
formatter, cron Bot Chat header), not hand-copied strings, so a wording change
upstream fails here instead of silently re-enabling recall. The wiring is tested
through the real ``AIAgent`` constructor and the real turn-start prefetch path
(``memory-external-prefetch-timeout`` FORK ANCHOR in ``agent_init._init_memory``).
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from unittest.mock import patch

import pytest

from agent import memory_manager
from agent.turn_context import _memory_turn_start_and_prefetch
from cron.scheduler_delivery import bot_chat_message
from gateway.message_timestamps import format_message_timestamp
from hermes_constants import reset_hermes_home_override, set_hermes_home_override
from hermes_fork import memory as fork_memory
from hermes_fork import memory_recall_filter as rf
from tools.process_registry_notifications import format_process_notification

HUMAN = "what did we decide about the hindsight reranker thread count?"

_PROVIDER = '''
from agent.memory_provider import MemoryProvider

class RecMem(MemoryProvider):
    name = "recmem"
    def __init__(self):
        self.queries = []
        self.queued = []
    def is_available(self):
        return True
    def initialize(self, session_id, **kw):
        pass
    def get_tool_schemas(self):
        return []
    def prefetch(self, query, *, session_id=""):
        self.queries.append(query)
        return "recmem-recalled-fact"
    def queue_prefetch(self, query, *, session_id=""):
        self.queued.append(query)

def register(ctx):
    ctx.register_memory_provider(RecMem())
'''


def _process_notice() -> str:
    return format_process_notification({
        "type": "completion", "session_id": "proc_abc123", "command": "pytest -q tests/",
        "exit_code": 0, "output": "412 passed in 63.2s\n" * 40,
    })


def _delegation_notice() -> str:
    return format_process_notification({
        "type": "async_delegation", "delegation_id": "deleg_42", "is_batch": True,
        "goals": ["audit the fork budget", "rerun flaky tests"],
        "results": [{"task_index": 0, "status": "completed", "summary": "budget ok"},
                    {"task_index": 1, "status": "completed", "summary": "3 flakes"}],
    })


def _single_delegation_notice() -> str:
    return format_process_notification({
        "type": "async_delegation", "delegation_id": "deleg_7", "status": "completed",
        "summary": "done", "goal": "check disk",
    })


def _cron_notice() -> str:
    return bot_chat_message({"name": "nightly digest", "id": "j1"}, "3 new alerts\nall green")


NOTICES = {
    "background_process": _process_notice,
    "async_delegation_batch": _delegation_notice,
    "async_delegation_single": _single_delegation_notice,
    "cron_bot_chat": _cron_notice,
    "delegation_task_failed": lambda: "[ASYNC DELEGATION TASK FAILED — deleg_1, task 1/2]\nOne subagent...",
    "heartbeat": lambda: "[Background process proc_1 heartbeat #3 — still running after 5m]\nOutput: ...]",
    "watch_disabled": lambda: format_process_notification(
        {"type": "watch_disabled", "message": "Watch pattern disabled for proc_1"}),
    "timestamped": lambda: format_message_timestamp(1_796_626_800) + " " + _process_notice(),
}


@pytest.mark.parametrize("name", sorted(NOTICES))
def test_real_notices_are_detected_and_skipped(name):
    text = NOTICES[name]()
    assert rf.is_synthetic_notice(text), text[:120]
    assert rf.recall_query(text) is None


@pytest.mark.parametrize("text", [
    HUMAN,
    "Can you check why [IMPORTANT: Background process ...] notices keep showing up?",
    "important: the deploy failed",
    "Cronjob output looks wrong today",
    "[draft] please review the PR description",
])
def test_human_turns_pass_through_unchanged(text):
    assert not rf.is_synthetic_notice(text)
    assert rf.recall_query(text) == text


def test_upstream_detector_is_reused():
    # The fork list is additive; upstream's own detector must still be loaded.
    assert rf._UPSTREAM_SYNTHETIC is not None
    assert rf._UPSTREAM_SYNTHETIC.match(_process_notice())


def test_mixed_turn_recalls_on_the_human_part_only_capped():
    human = "please look at the reranker latency again " * 20  # > 300 chars
    query = rf.recall_query(human.strip() + "\n\n" + _process_notice())
    assert query is not None
    assert "Background process" not in query
    assert len(query) <= rf.HUMAN_QUERY_CHARS
    assert human.startswith(query)


def test_mixed_turn_with_trivial_human_part_is_skipped():
    assert rf.recall_query("ok\n" + _delegation_notice()) is None


@pytest.mark.parametrize("raw, expected", [
    (None, True), (True, True), (False, False), (0, False), ("false", False),
    ("off", False), ("no", False), ("true", True), ("yes", True),
])
def test_config_switch(raw, expected):
    cfg = {} if raw is None else {rf.CONFIG_KEY: raw}
    assert rf.enabled(cfg) is expected


@pytest.mark.parametrize("cfg", [None, "not-a-dict"])
def test_config_switch_defaults_on_for_odd_sections(cfg):
    assert rf.enabled(cfg) is True


def test_factory_keeps_isinstance_and_timeout():
    mm = fork_memory.fork_memory_manager(memory_manager.MemoryManager, {"external_prefetch_timeout": 30})
    assert isinstance(mm, memory_manager.MemoryManager)
    assert isinstance(mm, rf._RecallFilterMixin)
    assert mm._external_prefetch_timeout == 30.0
    off = fork_memory.fork_memory_manager(memory_manager.MemoryManager, {rf.CONFIG_KEY: False})
    assert type(off) is memory_manager.MemoryManager


# ---- through the real agent -------------------------------------------------------------


def _home(root: Path, name: str, memory_yaml: str = "") -> Path:
    home = root / name
    provider_dir = home / "plugins" / "recmem"
    provider_dir.mkdir(parents=True)
    (provider_dir / "__init__.py").write_text(_PROVIDER, encoding="utf-8")
    (home / "config.yaml").write_text(f"memory:\n  provider: recmem\n{memory_yaml}", encoding="utf-8")
    return home


@contextlib.contextmanager
def _agent_in(home: Path, monkeypatch: pytest.MonkeyPatch):
    from run_agent import AIAgent

    monkeypatch.setenv("HERMES_HOME", str(home))
    token = set_hermes_home_override(home)
    try:
        with patch("model_tools.get_tool_definitions", return_value=[]), patch(
            "model_tools.check_toolset_requirements", return_value={}
        ), patch("agent.process_bootstrap.OpenAI"):
            agent = AIAgent(
                api_key="test-key-1234567890",
                base_url="https://openrouter.ai/api/v1",
                quiet_mode=True,
                skip_context_files=True,
                platform="telegram",
                session_id=f"s-{home.name}",
            )
        try:
            yield agent
        finally:
            agent.close()
    finally:
        reset_hermes_home_override(token)


def _provider(agent):
    (provider,) = [p for p in agent._memory_manager.providers if p.name == "recmem"]
    return provider


def test_agent_skips_recall_on_notice_turn_but_recalls_on_human_turn(tmp_path, monkeypatch):
    with _agent_in(_home(tmp_path, "on"), monkeypatch) as agent:
        assert _memory_turn_start_and_prefetch(agent, _process_notice(), None, "") == ""
        assert _memory_turn_start_and_prefetch(agent, _cron_notice(), None, "") == ""
        injected = _memory_turn_start_and_prefetch(agent, HUMAN, None, "")
        queries = list(_provider(agent).queries)
    assert "recmem-recalled-fact" in injected
    assert queries == [HUMAN]


def test_agent_queue_prefetch_skips_notice_turn(tmp_path, monkeypatch):
    with _agent_in(_home(tmp_path, "queue"), monkeypatch) as agent:
        agent._memory_manager.queue_prefetch_all(_delegation_notice(), session_id="s")
        agent._memory_manager.queue_prefetch_all(HUMAN, session_id="s")
        assert agent._memory_manager.flush_pending(timeout=10)
        queued = list(_provider(agent).queued)
    assert queued == [HUMAN]


def test_kill_switch_restores_recall_on_notice_turns(tmp_path, monkeypatch):
    home = _home(tmp_path, "off", "  skip_synthetic_recall: false\n")
    with _agent_in(home, monkeypatch) as agent:
        assert type(agent._memory_manager) is memory_manager.MemoryManager
        injected = _memory_turn_start_and_prefetch(agent, _process_notice(), None, "")
        queries = list(_provider(agent).queries)
    assert "recmem-recalled-fact" in injected
    assert len(queries) == 1 and queries[0].startswith("[IMPORTANT: Background process")
