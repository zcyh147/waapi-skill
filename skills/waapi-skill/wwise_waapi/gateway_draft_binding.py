"""Open an attested task, project and live read scope before binding business values."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import BusinessContext
from .dispatcher import WwiseDispatcher
from .gateway_business_context import _business_context_from_live, _business_context_without_project
from .gateway_config import resolve_transaction_state_directory
from .gateway_connection import attest_draft_live_connection
from .gateway_errors import GatewayInputError
from .gateway_reads import current_project, transaction_read_call
from .gateway_transport import GatewayConnection
from .media_build_business_contracts import media_build_business_operations
from .operation_drafts import (
    OperationDraftBindingDrift,
    OperationDraftNotAvailable,
    OperationDraftRecord,
    OperationDraftStore,
)
from .operation_registry import operation_uses_business_declaration


@dataclass(frozen=True, slots=True)
class _BusinessBinding:
    state_dir: Path
    store: OperationDraftStore
    record: OperationDraftRecord
    project: Mapping[str, Any]
    project_call: Any
    context: BusinessContext
    read_call: Callable[[str, Mapping[str, Any], Mapping[str, Any]], Mapping[str, Any]]


def _open_business_binding(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    allow_no_project: bool = False,
) -> _BusinessBinding:
    state_dir = resolve_transaction_state_directory(args, env=env)
    store = OperationDraftStore(state_dir)
    record = store.inspect(args.draft_id, task_authority=args.task_authority)
    if not operation_uses_business_declaration(
        record.operation,
        record.version,
    ):
        raise GatewayInputError("This Draft has no Business Declaration Adapter")
    if record.version != detected_version:
        raise OperationDraftBindingDrift(
            "Operation Draft version does not match the connected Wwise version."
        )
    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
        allow_none=allow_no_project,
        no_project_operation=record.operation,
        live_info=live_info,
    )
    record = attest_draft_live_connection(
        args, env=env, live_info=live_info, project=project,
    )
    if project is None:
        if not allow_no_project:  # pragma: no cover - current_project is strict above
            raise GatewayInputError("A live Wwise project is required")
        context = _business_context_without_project(
            task_authority=args.task_authority,
            detected_version=detected_version,
            live_info=live_info,
        )
        # Only project transition business adapters can reach this sentinel,
        # and none consumes ``binding.project``. Keeping the dataclass shape
        # closed avoids making project identity optional for every other adapter.
        bound_project: Mapping[str, Any] = {
            "id": context.project_id,
            "path": context.project_path,
        }
    else:
        context = _business_context_from_live(
            task_authority=args.task_authority,
            project=project,
            detected_version=detected_version,
            live_info=live_info,
        )
        bound_project = project
    return _BusinessBinding(
        state_dir=state_dir,
        store=store,
        record=record,
        project=bound_project,
        project_call=project_call,
        context=context,
        read_call=transaction_read_call(
            dispatcher,
            connection=connection,
            version=detected_version,
        ),
    )


def preflight_retired_media_build_draft(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Reject archived shallow media/build Drafts before any live connection."""

    try:
        record = OperationDraftStore(
            resolve_transaction_state_directory(args, env=env)
        ).inspect(
            args.draft_id,
            task_authority=args.task_authority,
        )
    except OperationDraftNotAvailable:
        return
    if record.operation in media_build_business_operations():
        raise GatewayInputError(
            f"{record.operation} uses its closed Core business continuation; "
            "the retired typed Draft cannot continue"
        )


def _object_lifecycle_handles_by_role(
    session: BusinessDeclarationSession,
    roles: Sequence[str],
) -> dict[str, str]:
    """Return Draft-owned lifecycle handles without exposing them as inputs."""

    object_rows = session.handles.as_dict()["objects"]
    handles_by_role = {
        row["role"]: row["handle"]
        for row in object_rows
        if isinstance(row, Mapping)
        and isinstance(row.get("role"), str)
        and isinstance(row.get("handle"), str)
    }
    if (
        len(roles) == 1
        and len(object_rows) == 1
        and roles[0] not in handles_by_role
        and isinstance(object_rows[0], Mapping)
        and isinstance(object_rows[0].get("handle"), str)
    ):
        handles_by_role[roles[0]] = object_rows[0]["handle"]
    return handles_by_role
