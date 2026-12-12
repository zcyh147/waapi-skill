"""Project invariants and history scope for Draft checks and immutable Previews."""

from __future__ import annotations

from typing import Any, Mapping

from .draft_authorization import transaction_capability
from .execution_contracts import (
    PROJECT_GUARD_INVARIANT,
    PROJECT_GUARD_MODES,
    PROJECT_GUARD_TRANSITION_TO_PATH,
)
from .gateway_errors import GatewayInputError
from .transactions import TransactionStore


def gateway_history_resolver(store: TransactionStore, project_guard: Mapping[str, Any]):
    from wwise_waapi.edit_history_business import owned_history_resolver
    return owned_history_resolver(store, project_guard)


def transaction_project_guard_spec(
    request: Mapping[str, Any],
    *,
    version: str,
) -> tuple[str, str | None]:
    """Resolve the immutable project guard mode from the public API contract."""

    if request.get("operation") != "waapi.call":
        return PROJECT_GUARD_INVARIANT, None
    arguments = request.get("arguments")
    if not isinstance(arguments, Mapping):
        return PROJECT_GUARD_INVARIANT, None
    api = arguments.get("api")
    if not isinstance(api, str):
        return PROJECT_GUARD_INVARIANT, None
    capability = transaction_capability(version, api)
    mode = capability.execution_contract.get("project_guard_mode", PROJECT_GUARD_INVARIANT)
    if not isinstance(mode, str) or mode not in PROJECT_GUARD_MODES:
        raise GatewayInputError(
            f"Execution contract for {api!r} has unsupported project_guard_mode {mode!r}"
        )
    target_project_path: str | None = None
    if mode == PROJECT_GUARD_TRANSITION_TO_PATH:
        call_args = arguments.get("args")
        target_value = call_args.get("path") if isinstance(call_args, Mapping) else None
        if not isinstance(target_value, str) or not target_value.strip():
            raise GatewayInputError(
                f"Project transition {api!r} requires an explicit target WPROJ path"
            )
        target_project_path = target_value
    return mode, target_project_path
