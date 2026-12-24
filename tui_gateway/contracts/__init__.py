"""Wire contracts (see ``base.py``). Importing this package fills the registry tables; every topic
module is listed here so the generator and the runtime see the same catalog."""

from . import (
    billing_delegation_pets,
    common,
    config_free_tier_control,
    connectors,
    connectors_operation,
    display,
    events,
    groups_bot_relay,
    i18n,
    liveness,
    machine,
    profiles_vault_complete_foreign_subagents,
    projects_pets,
    prompt_voice,
    provider_auth,
    server_requests,
    sessions,
    tools_commands,
    tools_mcp_plugins,
)
from . import canonical
from .base import JsonValue, Params, Payload, Result, WireEnum
from .registry import CANONICAL_METHODS, CANONICAL_NAMESPACES, EVENTS, METHODS, SERVER_REQUESTS
# >>> FORK ANCHOR: fork-surface-context <<<
from hermes_fork.client_surfaces import widen_submit_contracts as _fork_widen_submit
_fork_widen_submit(METHODS, CANONICAL_METHODS)
# <<< FORK ANCHOR >>>

__all__ = ["CANONICAL_METHODS", "CANONICAL_NAMESPACES", "EVENTS", "METHODS", "SERVER_REQUESTS", "JsonValue", "Params", "Payload", "Result", "WireEnum"]
