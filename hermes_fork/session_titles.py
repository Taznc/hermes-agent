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
from hermes_fork.config import title_max_words

# Must stay the case-folded agent.title_generator._PROVISIONAL_GREETING_TITLE: the greeting path
# persists that exact model reply as a placeholder, so it is shown but never echo-rejected.
GREETING_EXAMPLE = "Friendly greeting"
GOOD_EXAMPLES = ("Slash menu skills", "Postgres pool exhaustion", "Docker networking", GREETING_EXAMPLE)
VAGUE_EXAMPLE = "Code changes"
#: Broad product/project names that waste a sidebar title's few visible words (the list already says which app).
PRODUCT_NAMES = "Switchboard, Hermes, Print Lab, Home Lab"
BROAD_EXAMPLE = "Switchboard inbox recommendations"
ECHO_REJECT = frozenset(t.lower() for t in GOOD_EXAMPLES if t != GREETING_EXAMPLE) | {VAGUE_EXAMPLE.lower()}

_WORD_SLOT = "__TITLE_WORDS__"
_EXAMPLES_SLOT = "__TITLE_EXAMPLES__"

PROMPT_TEMPLATE = (
    "You name chat sessions. Given the user's opening message, write a title "
    "that lets them find this conversation again in a list that shows only the first few words.\n\n"
    "Rules:\n"
    f"- {_WORD_SLOT}; put the key subject (feature, file, system) first; "
    "no verbs like Add/Fix/Help unless essential.\n"
    f"- Never lead with or include a broad product or project name ({PRODUCT_NAMES}) when a more "
    "specific subject exists; name that subject instead (the list already shows which app it is).\n"
    "- Sentence case (capitalize only the first word and proper nouns).\n"
    "- Keep technical terms, filenames, numbers, and error codes exact.\n"
    "- Drop filler words: the, this, my, a, an.\n"
    "- No trailing punctuation, no quotes, no tool names, no 'Title:' prefix.\n"
    "- Never answer the message. Name it.\n"
    "- Always produce something, even for a bare greeting.\n"
    "__LANGUAGE_RULE__\n"
    + _EXAMPLES_SLOT
    + f'Too vague: {{"title": "{VAGUE_EXAMPLE}"}}\n'
    + f'Too broad: {{"title": "{BROAD_EXAMPLE}"}} (better: {{"title": "Inbox recommendations"}})\n'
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


def rpc_title_user_message(prompt):
    """What the titler reads on the tui_gateway/RPC turn path (anchor ``rpc-title-clean-text``).

    ``prompt_turn._prepare_turn_input`` prepends per-turn model-only notes (speech-interrupted,
    reactions, HUD/voice-live/Switchboard surface) to the run message. Without an explicit
    ``title_user_message`` the titler falls back to that note-prefixed user message, so sessions got
    titled after the note ("Switchboard rich content"). Return the typed text instead: the string
    itself, the joined text parts of a multimodal prompt, or "" (skip titling) for anything else —
    never None, which would fall back to the note-prefixed message.
    """
    if isinstance(prompt, str):
        return prompt
    if isinstance(prompt, list):
        return "\n".join(part["text"] for part in prompt if isinstance(part, dict)
                         and part.get("type") == "text" and isinstance(part.get("text"), str))
    return ""


def _title_config():
    """The profile-scoped ``auxiliary.title_generation`` mapping, or {} (as upstream's language read)."""
    from agent.title_generator import _title_config

    try:
        return _title_config()
    except Exception:
        return {}
