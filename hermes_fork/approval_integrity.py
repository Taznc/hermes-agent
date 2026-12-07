"""Approval-integrity consent: shell access to the human-input bridge's answer path (fork T1, SB-05).

The human-input bridge (``hermes_fork.human_input_bridge``) forwards pending approvals and asks to
remote surfaces and applies the answers it finds in a profile-private SQLite mailbox
(``<home>/human-input-bridge/mailbox.sqlite3``). That file is private to the OS account, which the
agent's own tool processes share, so a terminal command can write an answer intent for the agent's
OWN pending approval, or list handles and answer through the Switchboard ``/switchboard`` ``answer``
op that ``hermes chat``/``hermes serve`` dispatch locally.

A command that names that answer path is therefore treated like a service lifecycle action
(``hermes_fork.lifecycle_consent``): a one-shot approval from a trusted operator channel, never
pre-approved by ``command_allowlist``, a session/always grant, smart approval, ``--yolo`` or
``approvals.mode: off``, and denied outright where no operator channel exists (Kanban workers,
cron, ``-q``).

Scope, stated plainly: this is a text rule on terminal commands, a guard rail against an agent
that is told (for example by prompt-injected content) to approve its own request. It does not see
``execute_code``, the body of a script file, or a process the agent already started. The owner-side
check in ``human_input_bridge.owner`` (remote answers before escalation are refused) is the
complementary rule; a real boundary needs the agent's tools to run as a different OS user.

Anchor: none of its own. ``lifecycle_consent.guard`` / ``dry_run_verdict`` consult :func:`classify`.
"""

from __future__ import annotations

import re

PATTERN_KEY = "integrity:human-input-bridge"
DESCRIPTION = "access to the human-input bridge answer mailbox (could answer a pending approval or ask)"

# The mailbox's data directory and file. The code package is ``human_input_bridge`` (underscores), so
# grepping or editing the bridge SOURCE does not match; the hyphenated data directory does.
# The lookahead keeps longer hyphenated names that merely start with it (the
# ``human-input-bridge-runtime`` skill directory, docs) out: reading those is not the answer path.
_MAILBOX = re.compile(r"human-input-bridge(?![-\w])|mailbox\.sqlite3\b", re.IGNORECASE)
# The Switchboard plugin's RPC-only ops, through any quoting: {"op":"answer"}, {\"op\":\"requests\"}, op=answer.
_SWITCHBOARD = re.compile(r"switchboard", re.IGNORECASE)
_ANSWER_OP = re.compile(
    r"""\bop\b[\\"'\s]*[:=][\\"'\s]*(?:answer|requests)\b""", re.IGNORECASE
)


def classify(command: str) -> str | None:
    """:data:`DESCRIPTION` when *command* reaches the bridge's answer path, else None."""
    if not command:
        return None
    if _MAILBOX.search(command):
        return DESCRIPTION
    if _SWITCHBOARD.search(command) and _ANSWER_OP.search(command):
        return DESCRIPTION
    return None
