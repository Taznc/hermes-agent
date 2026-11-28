"""Cron ``deliver: switchboard``: the job's output becomes one Switchboard alert."""
from __future__ import annotations

import pytest

from cron import scheduler_delivery as delivery
from cron.scheduler_preflight import _preflight_check_delivery
from hermes_fork import cron_switchboard, switchboard_alerts


@pytest.fixture
def alerts(monkeypatch):
    written = []
    def writer(title, body, level, session_id, **kw):
        written.append({"title": title, "body": body, "level": level, "session_id": session_id, **kw})
        return written[-1]
    monkeypatch.setattr(switchboard_alerts, "_writer", writer)
    monkeypatch.setattr(switchboard_alerts, "_discovered", True)
    return written


def _job(**extra):
    return {"id": "3a46e1e09319", "name": "Model release watch (Claude + OpenAI)", "deliver": "switchboard",
            "execution_id": "exec-1", **extra}


def test_result_becomes_one_info_alert_with_job_topic(alerts):
    assert delivery._deliver_result(_job(), "Claude 9 shipped") is None
    assert alerts == [{"title": "Model release watch (Claude + OpenAI)", "body": "Claude 9 shipped",
                       "level": "info", "session_id": None, "topic": "cron/model-release-watch-claude-openai"}]


def test_same_run_redelivered_writes_one_alert(alerts):
    assert delivery._deliver_result(_job(), "x") is None
    assert delivery._deliver_result(_job(), "x") is None
    assert len(alerts) == 1
    assert delivery._deliver_result(_job(execution_id="exec-2"), "x") is None
    assert len(alerts) == 2


def test_failure_notice_is_failed_level_and_follows_failure_lane(alerts):
    assert delivery._deliver_result(_job(), "boom", for_failure=True) is None
    assert alerts[-1]["level"] == "failed"
    # failure_deliver: local opts failures out even when results go to Switchboard.
    assert delivery._deliver_result(_job(failure_deliver="local", execution_id="e3"), "boom", for_failure=True) is None
    assert len(alerts) == 1
    # failure_deliver: switchboard routes only failures there.
    assert delivery._deliver_result({**_job(deliver="local"), "failure_deliver": "switchboard", "execution_id": "e4"},
                                    "boom", for_failure=True) is None
    assert alerts[-1]["level"] == "failed" and len(alerts) == 2


def test_body_is_bounded_and_says_where_the_rest_is(alerts):
    assert delivery._deliver_result(_job(), "y" * 20000) is None
    body = alerts[0]["body"]
    assert len(body) <= switchboard_alerts.BODY_MAX
    assert body.endswith("full output: `hermes cron runs 3a46e1e09319`)")


def test_output_is_redacted(alerts):
    secret = "sk-ant-api03-" + "A" * 60
    assert delivery._deliver_result(_job(), f"key {secret}") is None
    assert secret not in alerts[0]["body"]


def test_job_name_is_redacted_in_title_and_topic(alerts):
    secret = "sk-ant-api03-" + "B" * 60
    job = _job()
    job["name"] = f"nightly {secret}"
    assert delivery._deliver_result(job, "ok") is None
    assert secret not in alerts[0]["title"]
    assert secret.lower() not in alerts[0]["topic"]


def test_other_targets_still_delivered_and_job_restored(alerts, monkeypatch):
    seen = []
    real = delivery._deliver_result
    def spy(job, content, adapters=None, loop=None, *, for_failure=False):
        seen.append(job["deliver"])
        if job["deliver"] == "switchboard,telegram:1":
            return real(job, content, adapters, loop, for_failure=for_failure)
        return "telegram down"
    monkeypatch.setattr(delivery, "_deliver_result", spy)
    job = _job(deliver="switchboard,telegram:1")
    error = spy(job, "out")
    assert seen == ["switchboard,telegram:1", "telegram:1"]
    assert error == "telegram down"
    assert job["deliver"] == "switchboard,telegram:1"
    assert len(alerts) == 1


def test_list_valued_deliver_is_understood(alerts):
    assert delivery._deliver_result(_job(deliver=["switchboard"]), "out") is None
    assert len(alerts) == 1


def test_missing_plugin_is_a_delivery_error(monkeypatch):
    monkeypatch.setattr(switchboard_alerts, "_writer", None)
    monkeypatch.setattr(switchboard_alerts, "_discovered", True)
    error = delivery._deliver_result(_job(), "out")
    assert error and "switchboard-alerts plugin" in error


def test_not_named_is_not_handled(alerts):
    assert cron_switchboard.intercept({"deliver": "local"}, "x", None, None, False, None) is cron_switchboard.NOT_HANDLED
    assert alerts == []


def test_preflight_accepts_switchboard():
    assert _preflight_check_delivery(_job()) is None
    assert _preflight_check_delivery(_job(deliver="SwitchBoard")) is None


@pytest.mark.parametrize("name,topic", [
    ("Model catalog change alert (same-day)", "cron/model-catalog-change-alert-same-day"),
    ("", "cron/3a46e1e09319"), ("!!!", "cron/3a46e1e09319"), ("x" * 100, "cron/" + "x" * 59)])
def test_topic_matches_hub_pattern(name, topic):
    import re
    got = cron_switchboard.topic_for({"id": "3a46e1e09319", "name": name})
    assert got == topic and re.fullmatch(r"[a-z0-9][a-z0-9/_-]{0,63}", got)
