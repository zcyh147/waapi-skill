"""Start, inspect, cancel or atomically apply typed facts to a task-bound Draft."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .authoring_layout import LAYOUT_READ_URIS
from .compound_undo_business import CompoundParentDraftBinding
from .draft_authorization import DraftAction, draft_action
from .gateway_config import (
    resolve_operation_schema_version,
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from .gateway_draft_view import operation_draft_payload
from .gateway_errors import GatewayInputError
from .gateway_schema_binding import operation_draft_schema_digest
from .media_build_business_contracts import media_build_business_operations
from .operation_composer import (
    OperationComposerError,
    operation_composer_digest,
    parse_typed_action_cli_argument_sequence,
)
from .operation_drafts import OperationDraftState, OperationDraftStore
from .operation_registry import operation_uses_business_declaration
from .runtime_inspection_business_contracts import runtime_inspection_business_read_operations
from .soundengine_business_contracts import soundengine_control_business_read_operations
from .typed_operations import compound_business_child_operations


def parse_operation_draft_cli_actions(
    args: argparse.Namespace,
) -> tuple[dict[str, Any], ...]:
    """Build one bounded ordered production Draft action batch."""

    if not args.facts:
        raise GatewayInputError("draft-apply requires --facts --action and typed facts")
    try:
        return parse_typed_action_cli_argument_sequence(args.facts)
    except OperationComposerError as exc:
        raise GatewayInputError(str(exc)) from exc


def start_undo_child(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    store = OperationDraftStore(
        resolve_transaction_state_directory(args, env=env)
    )
    parent = store.inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if parent.operation != "waapi.undoGroup":
        raise GatewayInputError(
            "Compound Undo children require one waapi.undoGroup parent Draft"
        )
    if parent.state is not OperationDraftState.EDITABLE:
        raise GatewayInputError(
            "Compound Undo parent Draft is no longer editable"
        )
    if parent.revision != args.expected_revision:
        raise GatewayInputError(
            "Compound Undo parent revision changed; inspect it before starting a child"
        )
    parent_session = (
        parent.composition.get("business_session")
        if parent.composition is not None
        else None
    )
    if parent.check is not None or parent_session is not None:
        raise GatewayInputError(
            "Compound Undo parent already owns a declared plan"
        )
    if args.operation not in compound_business_child_operations(
        parent.version
    ):
        raise GatewayInputError(
            f"{args.operation} is not an eligible closed Compound Undo child "
            f"for Wwise {parent.version}"
        )
    started = store.start(
        connection_binding=parent.connection_binding,
        intent=parent.intent,
        operation=args.operation,
        version=parent.version,
        schema_digest=operation_draft_schema_digest(
            args.operation,
            parent.version,
        ),
        composer_digest=operation_composer_digest(
            args.operation,
            parent.version,
        ),
        compound_parent=CompoundParentDraftBinding(
            draft_id=parent.draft_id,
            task_authority=args.task_authority,
            expected_revision=parent.revision,
        ).as_dict(),
    )
    payload = operation_draft_payload(
        args.command,
        started.record,
        state_dir=args.state_dir,
        task_authority=started.task_authority,
    )
    payload["task_authority"] = started.task_authority
    return payload


def start_operation_draft(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    request_version = resolve_operation_schema_version(args, env=env)
    if request_version is None:
        raise GatewayInputError(
            "draft-start requires an explicit or configured Wwise version."
        )
    if args.operation in LAYOUT_READ_URIS:
        raise GatewayInputError("Layout reads use request-schema and its closed layout-read continuation")
    if args.operation in (
        media_build_business_operations()
        | runtime_inspection_business_read_operations()
        | soundengine_control_business_read_operations()
    ):
        raise GatewayInputError(
            f"{args.operation} uses request-schema and its closed Core business "
            "continuation; the retired typed Draft is not public"
        )
    schema_digest = operation_draft_schema_digest(
        args.operation, request_version
    )
    composer_digest = operation_composer_digest(
        args.operation,
        request_version,
    )
    store = OperationDraftStore(
        resolve_transaction_state_directory(args, env=env)
    )
    if args.design and draft_action(args.operation, request_version) in (
        DraftAction.TERMINAL_READ, DraftAction.READ_TRANSACTION,
    ):
        raise GatewayInputError("Design Preview is reserved for proposed changes.")
    started = store.start(
        connection_binding={"configuration": selected_connection_binding(env)},
        intent="design" if args.design else "standard",
        operation=args.operation,
        version=request_version,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
    )
    payload = operation_draft_payload(
        args.command,
        started.record,
        state_dir=args.state_dir,
        task_authority=started.task_authority,
    )
    payload["task_authority"] = started.task_authority
    return payload


def apply_draft_actions(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    store = OperationDraftStore(
        resolve_transaction_state_directory(args, env=env)
    )
    inspected = store.inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if operation_uses_business_declaration(
        inspected.operation,
        inspected.version,
    ):
        raise GatewayInputError(
            f"{inspected.operation} no longer accepts shallow draft-apply actions; "
            "use the Gateway-owned business declaration commands from draft-start"
        )
    schema_digest = operation_draft_schema_digest(
        inspected.operation, inspected.version
    )
    composer_digest = operation_composer_digest(
        inspected.operation,
        inspected.version,
    )
    parsed_actions = parse_operation_draft_cli_actions(args)
    record = store.apply_actions(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        actions=parsed_actions,
    )
    return operation_draft_payload(
        args.command,
        record,
        state_dir=args.state_dir,
        compact_actions=parsed_actions if args.compact else None,
        prior_record=inspected if args.compact else None,
        task_authority=args.task_authority,
    )


def inspect_or_cancel_draft(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    store = OperationDraftStore(
        resolve_transaction_state_directory(args, env=env)
    )
    if args.command == "draft-inspect":
        record = store.inspect(
            args.draft_id,
            task_authority=args.task_authority,
        )
    else:
        record = store.cancel(
            args.draft_id,
            task_authority=args.task_authority,
            expected_revision=args.expected_revision,
        )
    return operation_draft_payload(
        args.command,
        record,
        state_dir=args.state_dir,
    )
