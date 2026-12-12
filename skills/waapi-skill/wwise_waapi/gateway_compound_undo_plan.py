"""Seal validated child declarations into their parent undo plan."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .compound_undo_business import (
    CheckedChildDraftBinding,
    CompoundUndoSnapshotScope,
    snapshot_checked_compound_undo_children,
)
from .dispatcher import WwiseDispatcher
from .gateway_draft_binding import _open_business_binding
from .gateway_errors import GatewayInputError
from .gateway_plan_update import apply_plan_update
from .gateway_schema_binding import operation_draft_schema_digest
from .gateway_transport import GatewayConnection
from .operation_composer import operation_composer_digest
from .operation_registry import UNDO_GROUP_MAX_CALLS, parse_operation_request
from .transaction_runtime import build_project_guard


def dispatch_business_compound_undo_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Snapshot one ordered list of already checked child Business Drafts."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "compound-undo-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    child_bindings = args.child_draft
    if (
        not isinstance(child_bindings, list)
        or not 1 <= len(child_bindings) <= UNDO_GROUP_MAX_CALLS
    ):
        raise GatewayInputError(
            "Compound Undo requires between 1 and "
            f"{UNDO_GROUP_MAX_CALLS} checked child Drafts"
        )
    current_project_guard = build_project_guard(
        endpoint=common["endpoint"],
        version=detected_version,
        live_info=live_info,
        project=binding.project,
    )
    try:
        checked_child_bindings = tuple(
            CheckedChildDraftBinding.from_cli_pair(pair, index=index)
            for index, pair in enumerate(child_bindings)
        )
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    try:
        snapshots = snapshot_checked_compound_undo_children(
            CompoundUndoSnapshotScope(
                store=binding.store,
                parent_draft_id=binding.record.draft_id,
                parent_intent=binding.record.intent,
                parent_task_authority=args.task_authority,
                parent_revision=binding.record.revision,
                parent_context=binding.context,
                project_guard=current_project_guard,
                version=detected_version,
                schema_digest_for=operation_draft_schema_digest,
                composer_digest_for=operation_composer_digest,
            ),
            checked_child_bindings,
        )
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings(
            {
                "undo_plan": {
                    "display_name": args.display_name,
                    "children": snapshots,
                    **({"failure_cancellation": args.failure_cancellation}
                       if args.failure_cancellation is not None else {}),
                }
            }
        )
        parse_operation_request(
            adapter.materialize(candidate),
            expected_version=detected_version,
        )
        return candidate

    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )
