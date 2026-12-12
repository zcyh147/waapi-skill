"""Declare profiler, transport and runtime controls with live handle checks."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import runtime_authoring_host_required_payload
from .gateway_business_context import _runtime_transport_context_from_live
from .gateway_config import resolve_transaction_state_directory
from .gateway_draft_binding import _open_business_binding
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_plan_update import apply_plan_update, load_plan_session
from .gateway_transport import GatewayConnection
from .operation_drafts import OperationDraftStore
from .runtime_inspection_business_contracts import (
    TRANSPORT_DESTROY_URI,
    TRANSPORT_EXECUTE_ACTION_URI,
    runtime_transport_requires_authoring,
)
from .runtime_transport_handles import RuntimeTransportHandleError, RuntimeTransportHandleStore


def dispatch_business_runtime_control_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one complete runtime control outcome without native fields."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if (
        pending.operation == "ak.wwise.core.remote.connect"
        or runtime_transport_requires_authoring(pending.operation, detected_version)
    ) and live_info.get("isCommandLine") is not False:
        return runtime_authoring_host_required_payload(
            api=pending.operation,
            command=args.command,
            live_info=live_info,
            common=common,
        )

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "runtime-control-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    session = load_plan_session(binding, scope="runtime-control")
    contract = adapter.contract(detected_version)
    field_types = contract["declaration"]["field_types"]
    supplied = {
        "cursor_move": args.cursor_move,
        "cursor_target_ms": args.cursor_target_ms,
        "capture_data_changes": [] if args.capture_data_empty else args.capture_data or None,
        "message": args.message,
        "log_channel": args.log_channel,
        "severity": args.severity,
        "remote_host": args.remote_host,
        "application_name": args.application_name,
        "command_port": args.command_port,
        "notification_port": args.notification_port,
        "target_handle": args.target_handle,
        "game_object_id": args.game_object_id,
        "transport_handle": args.transport_handle,
        "audition_action": args.audition_action,
        "transport_scope": args.transport_scope,
        "audition_media": args.audition_media,
        "meter_object_handle": args.meter_object_handle,
        "capture_output_directory": args.capture_output_directory,
        "capture_name": args.capture_name,
    }
    plan = {
        name: value
        for name, value in supplied.items()
        if value is not None and name in field_types
    }
    undisclosed = [
        name
        for name, value in supplied.items()
        if value is not None and name not in field_types
    ]
    if undisclosed:
        raise GatewayInputError(
            "Runtime-control fields are not disclosed for this operation: "
            + ", ".join(sorted(undisclosed))
        )
    transport_record = None
    requires_transport_binding = (
        binding.record.operation == TRANSPORT_DESTROY_URI
        or (
            binding.record.operation == TRANSPORT_EXECUTE_ACTION_URI
            and plan.get("transport_scope") == "one-transport"
        )
    )
    if "transport_handle" in plan and requires_transport_binding:
        context = _runtime_transport_context_from_live(
            endpoint=common["endpoint"],
            project=binding.project,
            detected_version=detected_version,
            live_info=live_info,
        )
        try:
            transport_record = RuntimeTransportHandleStore(
                binding.state_dir
            ).resolve(
                plan["transport_handle"],
                context=context,
            )
        except RuntimeTransportHandleError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details=exc.details,
                error_code=exc.error_code,
            ) from exc
    candidate_settings = {
        "runtime_control_plan": plan,
        **(
            {"runtime_transport_binding": transport_record.binding_dict()}
            if transport_record is not None
            else {}
        ),
    }
    candidate = session.with_settings(candidate_settings)
    materialized = adapter.materialize(candidate)
    arguments = materialized.get("arguments")
    native_args = arguments.get("args") if isinstance(arguments, Mapping) else None
    transport_id = (
        native_args.get("transport") if isinstance(native_args, Mapping) else None
    )
    transport_binding_call = None
    if transport_id is not None:
        transport_rows = binding.read_call(
            "ak.wwise.core.transport.getList",
            {},
            {},
        ).get("list")
        matches = (
            [
                row
                for row in transport_rows
                if isinstance(row, Mapping) and row.get("transport") == transport_id
            ]
            if isinstance(transport_rows, list)
            else []
        )
        if (
            not isinstance(transport_rows, list)
            or any(not isinstance(row, Mapping) for row in transport_rows)
            or len(matches) != 1
        ):
            raise GatewayResultShapeError(
                "Transport handle does not resolve to exactly one live transport.",
                details={
                    "transport_handle": plan.get("transport_handle"),
                    "match_count": len(matches),
                },
                error_code="TRANSPORT_HANDLE_NOT_LIVE",
            )
        if transport_record is not None:
            try:
                RuntimeTransportHandleStore.validate_live_row(
                    transport_record,
                    matches[0],
                )
            except RuntimeTransportHandleError as exc:
                raise GatewayResultShapeError(
                    str(exc),
                    details=exc.details,
                    error_code=exc.error_code,
                ) from exc
        transport_binding_call = {
            "transport_handle": plan.get("transport_handle"),
            "live_match": True,
        }

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings(candidate_settings)
        adapter.materialize(candidate)
        return candidate

    payload = apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )
    if transport_binding_call is not None:
        payload["transport_binding"] = transport_binding_call
    return payload
