"""Short, subject-first session titles on every surface (T1; see session_titles.md).

Sidebars show only the first few words of a session title, so the stock "3 to 7 words, name what
the user wants DONE" prompt spends them on a verb. Two anchors in ``agent/title_generator.py``:

- ``short-session-titles`` (import time) rebinds ``_TITLE_PROMPT_TEMPLATE`` to ``PROMPT_TEMPLATE``
  and ``_EXAMPLE_ECHO_REJECT`` to ``ECHO_REJECT``, which is derived from these examples the same
  way upstream derives its own. Upstream still fills ``__LANGUAGE_RULE__``.
- ``short-topic-title-prompt`` (per call) runs ``title_prompt``: fills the word rule and the
  examples from ``auxiliary.title_generation.max_words``, then the Telegram topic refinement.

Importing this module has no side effects (title_generator imports it at load).
"""
import logging

from hermes_fork.config import title_max_words

logger = logging.getLogger(__name__)

# Must stay the case-folded agent.title_generator._PROVISIONAL_GREETING_TITLE: the greeting path
# persists that exact model reply as a placeholder, so it is shown but never echo-rejected.
GREETING_EXAMPLE = "Friendly greeting"
GOOD_EXAMPLES = ("Slash menu skills", "Postgres pool exhaustion", "Docker networking", GREETING_EXAMPLE)
VAGUE_EXAMPLE = "Code changes"
ECHO_REJECT = frozenset(t.lower() for t in GOOD_EXAMPLES if t != GREETING_EXAMPLE) | {VAGUE_EXAMPLE.lower()}

_WORD_SLOT = "__TITLE_WORDS__"
_EXAMPLES_SLOT = "__TITLE_EXAMPLES__"

PROMPT_TEMPLATE = (
    "You name chat sessions. Given the user's opening message, write a title "
    "that lets them find this conversation again in a list that shows only the first few words.\n\n"
    "Rules:\n"
    f"- {_WORD_SLOT}; put the key subject (feature, file, system) first; "
    "no verbs like Add/Fix/Help unless essential.\n"
    "- Sentence case (capitalize only the first word and proper nouns).\n"
    "- Keep technical terms, filenames, numbers, and error codes exact.\n"
    "- Drop filler words: the, this, my, a, an.\n"
    "- No trailing punctuation, no quotes, no tool names, no 'Title:' prefix.\n"
    "- Never answer the message. Name it.\n"
    "- Always produce something, even for a bare greeting.\n"
    "__LANGUAGE_RULE__\n"
    + _EXAMPLES_SLOT
    + f'Too vague: {{"title": "{VAGUE_EXAMPLE}"}}\n'
    'Too long: {"title": "Investigate and fix the issue where the login button '
    'does not respond on mobile devices"}\n\n'
    'Reply with JSON only: {"title": "..."}'
)


def word_rule(max_words):
    """``2 to N words``; the floor drops to 1 once the limit is 2 or less."""
    if max_words == 1:
        return "1 word"
    return f"{2 if max_words > 2 else 1} to {max_words} words"


def title_prompt(prompt):
    """Fill this call's word rule and examples, then apply the opt-in Telegram topic refinement."""
    from hermes_fork import telegram_titles

    max_words = title_max_words(_title_config())
    examples = "".join(f'Good: {{"title": "{t}"}}\n' for t in GOOD_EXAMPLES
                       if len(t.split()) <= max_words or t == GREETING_EXAMPLE)
    prompt = prompt.replace(_WORD_SLOT, word_rule(max_words)).replace(_EXAMPLES_SLOT, examples)
    return telegram_titles.title_prompt(prompt)


def title_source_kwargs(run_params, prompt):
    """``run_conversation`` kwargs that title a session from the text the user typed.

    The TUI/Desktop/Switchboard turn prepends per-turn notes (HUD surface, reactions, barge-in)
    to the model-facing message; without this the titler names the note ("Switchboard rich
    content") instead of the request. Anchor ``title-from-typed-text`` in
    ``tui_gateway/prompt_turn.py``. Empty or non-text prompts (image-only) keep upstream's
    behaviour, because an empty ``title_user_message`` would suppress titling.
    """
    if "title_user_message" not in run_params:
        _log_source("skipped: run_conversation has no title_user_message parameter", prompt)
        return {}
    if not isinstance(prompt, str) or not prompt.strip():
        _log_source("skipped: no typed text (upstream titling)", prompt)
        return {}
    _log_source("typed text", prompt)
    return {"title_user_message": prompt}


def _log_source(decision, prompt):
    """One INFO line per turn naming the title source, so a live note-derived title can be traced
    to this anchor (applied vs skipped) without a debugger. Logs only the length and a short head."""
    head = " ".join(prompt.split())[:40] if isinstance(prompt, str) else type(prompt).__name__
    logger.info("session title source: %s (chars=%s head=%r)",
                decision, len(prompt) if isinstance(prompt, str) else "-", head)


def _title_config():
    """The profile-scoped ``auxiliary.title_generation`` mapping, or {} (as upstream's language read)."""
    from agent.title_generator import _title_config

    try:
        return _title_config()
    except Exception:
        return {}
