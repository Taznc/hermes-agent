# Short, subject-first session titles

Status: on by default, every surface (CLI, TUI, Desktop, gateway platforms,
Switchboard). Existing titles are not rewritten; only new model titles change.

## Behaviour

The model-title prompt asks for **2 to 4 words, key subject (feature, file,
system) first, no verbs like Add/Fix/Help unless essential**, because sidebars
show only the first few words of a session name. Examples shown to the model:
`Slash menu skills`, `Postgres pool exhaustion`, `Docker networking`,
`Friendly greeting` (the greeting placeholder upstream's greeting path relies on).
The example-echo guard rejects those examples (except the greeting) and the
"too vague" example, derived from the same constants.

## Configuration

```yaml
auxiliary:
  title_generation:
    max_words: 4   # default; an int 1..12
```

The word rule reads `2 to N words`; at `max_words: 2` it is `1 to 2 words`, at
`1` it is `1 word`. Examples longer than the limit are not shown (the greeting
always is). Any other value (missing, non-integer, bool, string, < 1, > 12)
falls back to 4. 12 is the ceiling of upstream's answer-shaped-output guard.
The key is read per call from the session's profile, so `hermes config set
auxiliary.title_generation.max_words 3` applies to the next new session (it
prints "not a recognized config key" because the key is fork-owned and stays out
of upstream's `DEFAULT_CONFIG`; the value is saved and read). The limit shapes
the prompt only; the model's reply is not truncated.

## Seams

All behaviour lives in `hermes_fork/session_titles.py` (parser:
`hermes_fork/config.py::title_max_words`). `agent/title_generator.py` carries 5
fork lines in two named anchors, because the import-time constants and the
per-call config read cannot share one site:

- `short-session-titles` (module level): rebinds `_TITLE_PROMPT_TEMPLATE` and
  `_EXAMPLE_ECHO_REJECT`.
- `short-topic-title-prompt` (in `generate_title`, pre-existing): now calls
  `session_titles.title_prompt`, which fills the word rule and examples, then
  delegates to `telegram_titles.title_prompt` (the opt-in Telegram refinement).
- `title-from-typed-text` (`tui_gateway/prompt_turn.py::_invoke_agent`, 3 lines):
  passes `title_source_kwargs(run_params, prompt)`, so the Desktop/Switchboard
  turn titles from the text the user typed. Without it the titler read the
  per-turn notes prepended to the model-facing message (the Switchboard surface
  note) and named sessions "Switchboard rich content". The gateway platform
  path already passes `title_user_message`; this anchor brings the TUI/Desktop
  path in line. Empty/non-text prompts are left to upstream (an empty string
  would suppress titling). Drop it if upstream starts passing
  `title_user_message` from `tui_gateway`.

Tests: `tests/hermes_fork/test_session_titles.py`,
`tests/hermes_fork/test_session_title_source.py` (unit + through
`_run_prompt_submit`); upstream's
`tests/agent/test_title_generator.py` echo-guard test parametrizes on the
rebound set and so covers the new examples too.

## Upstream

Upstream PR #108637 (`auxiliary.title_generation.max_words`, hard truncation)
was closed by its author unmerged on 2026-10-12. Drop this shim if upstream
ships a length setting or a subject-first prompt.
