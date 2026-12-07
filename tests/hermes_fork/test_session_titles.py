"""Short, subject-first session titles (hermes_fork.session_titles).

Contracts: the real title request carries the word rule derived from
``auxiliary.title_generation.max_words`` (default 4, invalid -> default), and the
example-echo guard rejects exactly the prompt's own example titles.
"""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


def _write_title_config(lines):
    home = Path(os.environ["HERMES_HOME"])
    body = "auxiliary:\n  title_generation:\n" + "".join(f"    {line}\n" for line in lines)
    (home / "config.yaml").write_text(body, encoding="utf-8")


def _reply(content):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


@pytest.fixture
def title_request(monkeypatch):
    """Run the real generate_title against a stub model; return (title, system_prompt)."""
    import agent.title_generator as generator

    def run(content='{"title": "Kanban dispatcher claims"}', message="the dispatcher drops claims"):
        requests = []

        def completion(**kwargs):
            requests.append(kwargs)
            return _reply(content)

        monkeypatch.setattr(generator, "call_llm", completion)
        title = generator.generate_title(message)
        assert len(requests) == 1
        return title, requests[0]["messages"][0]["content"]

    return run


def test_default_prompt_asks_for_two_to_four_words_subject_first(title_request):
    from hermes_fork.session_titles import GOOD_EXAMPLES

    _, prompt = title_request()
    assert "- 2 to 4 words" in prompt
    assert "3 to 7 words" not in prompt
    assert "key subject (feature, file, system) first" in prompt
    assert "Add/Fix/Help" in prompt
    for example in GOOD_EXAMPLES:
        assert f'Good: {{"title": "{example}"}}' in prompt
    assert "__" not in prompt  # every placeholder was filled


def test_prompt_steers_away_from_broad_product_names(title_request):
    """Titles led with 'Switchboard ...' and spent the sidebar's few visible words on the app name."""
    from hermes_fork.session_titles import BROAD_EXAMPLE, PRODUCT_NAMES

    _, prompt = title_request()
    assert f"broad product or project name ({PRODUCT_NAMES})" in prompt
    assert f'Too broad: {{"title": "{BROAD_EXAMPLE}"}}' in prompt
    assert "Switchboard" in PRODUCT_NAMES and "Hermes" in PRODUCT_NAMES


@pytest.mark.parametrize(("max_words", "rule"), [(6, "- 2 to 6 words"), (3, "- 2 to 3 words"),
                                                 (2, "- 1 to 2 words"), (1, "- 1 word")])
def test_configured_max_words_changes_the_rule(title_request, max_words, rule):
    _write_title_config([f"max_words: {max_words}"])
    _, prompt = title_request()
    assert rule in prompt
    assert "- 2 to 4 words" not in prompt


def test_examples_longer_than_the_limit_are_not_shown(title_request):
    from hermes_fork.session_titles import GOOD_EXAMPLES, GREETING_EXAMPLE

    _write_title_config(["max_words: 2"])
    _, prompt = title_request()
    for example in GOOD_EXAMPLES:
        shown = f'Good: {{"title": "{example}"}}' in prompt
        assert shown == (len(example.split()) <= 2 or example == GREETING_EXAMPLE)


@pytest.mark.parametrize("raw", ["abc", "0", "-3", "true", "99", "3.5", "null", "'5'"])
def test_invalid_max_words_falls_back_to_default(title_request, raw):
    _write_title_config([f"max_words: {raw}"])
    _, prompt = title_request()
    assert "- 2 to 4 words" in prompt


@pytest.mark.parametrize(("raw", "expected"), [(None, 4), (4, 4), (1, 1), (12, 12), (13, 4), (0, 4),
                                               (-1, 4), (True, 4), (2.0, 4), ("6", 4), ([5], 4)])
def test_title_max_words_parser(raw, expected):
    from hermes_fork.config import title_max_words

    assert title_max_words({} if raw is None else {"max_words": raw}) == expected


def test_echo_guard_set_is_derived_from_the_examples():
    import agent.title_generator as generator
    from hermes_fork.session_titles import GOOD_EXAMPLES, GREETING_EXAMPLE, VAGUE_EXAMPLE

    expected = {t.lower() for t in GOOD_EXAMPLES if t != GREETING_EXAMPLE} | {VAGUE_EXAMPLE.lower()}
    assert generator._EXAMPLE_ECHO_REJECT == expected
    # The greeting example is the placeholder title the greeting path depends on.
    assert generator._PROVISIONAL_GREETING_TITLE == GREETING_EXAMPLE.lower()


@pytest.mark.parametrize("wrap", ["{}", '"{}"', "({})"])
def test_echoed_example_is_rejected(title_request, wrap):
    from hermes_fork.session_titles import GOOD_EXAMPLES, GREETING_EXAMPLE, VAGUE_EXAMPLE

    for example in [*(t for t in GOOD_EXAMPLES if t != GREETING_EXAMPLE), VAGUE_EXAMPLE]:
        title, _ = title_request(content=wrap.format(example), message="help me with something unrelated")
        assert title is None, example


def test_greeting_example_still_passes(title_request):
    title, _ = title_request(content='{"title": "Friendly greeting"}', message="hey there!")
    assert title == "Friendly greeting"


def test_telegram_short_policy_still_applies_on_top(title_request, monkeypatch):
    """The anchor now routes through session_titles; the Telegram opt-in refinement must survive."""
    import hermes_fork.telegram_titles as telegram

    monkeypatch.setattr(telegram, "title_prompt", lambda prompt: prompt + "\nTELEGRAM-REFINED")
    _, prompt = title_request()
    assert prompt.endswith("TELEGRAM-REFINED")
    assert "- 2 to 4 words" in prompt
