"""Recheck the immutable preview before the single permitted write."""

from __future__ import annotations

from typing import Any, Callable, Mapping

from . import (
    operation_conditions,
    operation_graph_guard,
    operation_import_guard,
    operation_manifest_call,
    operation_object_fields,
    operation_platform_link,
    operation_plugin_creation,
    operation_replay_guard,
    operation_role_guard,
    operation_rtpc,
    operation_soundbank_inclusions,
    operation_soundbank_workflow,
    operation_switch_assignment as switch_assignment,
    operation_transfer,
    operation_ui_command_workflow,
    operation_undo_group,
)
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ROLE_VALIDATION_CONTRACT,
    ReadCall,
    json_mapping as _json_mapping,
)
from .operation_field_values import _require_stored_reference_clear_observation
from .operation_identity import _resolve_identity
from .operation_preview import PREPARED_OPERATION_CONTRACT, PreparedOperation
from .operation_replay_guard import REPLAY_GUARD_OPERATIONS
from .operation_ui_command_workflow import UI_COMMAND_OPERATIONS
from .operation_verification import VerificationResult
from .switch_assignment_business_contracts import SWITCH_ASSIGNMENT_BUSINESS_OPERATIONS


def validate(
    prepared: Mapping[str, Any],
    *,
    read_call: ReadCall,
    history_resolver,
    copy_proof_context,
    parse_request: Callable[..., OperationRequest],
    parse_call: Callable,
    build_plan: Callable,
    validate_child: Callable[..., Mapping[str, Any]],
    prepare: Callable[..., PreparedOperation],
    verify_copy: Callable[..., VerificationResult],
    resolve_uri: Callable[[str], str],
) -> Mapping[str, Any]:
    """Dispatch exclusive guards first, then accumulate every applicable named guard."""
    if prepared.get("contract") != PREPARED_OPERATION_CONTRACT:
        raise OperationContractError("INVALID_PREVIEW", "Prepared operation contract is missing or unsupported.")
    from .source_copy_proof import ORIGIN, revalidate_origin
    save_origin = prepared.get('pre_state', {}).get(ORIGIN)
    if save_origin is not None:
        revalidate_origin(save_origin, copy_proof_context, read=read_call, verify_copy=verify_copy)
    operation = prepared.get("operation")
    roles = prepared.get("resolved_roles")
    if not isinstance(operation, str) or not isinstance(roles, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Prepared operation lacks operation or resolved_roles.")
    try:
        clear_field = _require_stored_reference_clear_observation(prepared)
    except OperationContractError as exc:
        return {"contract": ROLE_VALIDATION_CONTRACT, "operation": operation,
            "ok": False, "status": "repreview_required",
            "assertions": [{"name": "stored reference clear requires a fresh Preview",
            "passed": False, "evidence": exc.as_dict()}], "readbacks": []}
    assertions: list[Mapping[str, Any]] = []
    readbacks: list[Mapping[str, Any]] = []
    if operation == "waapi.undoGroup":
        return operation_undo_group.guard(
            operation=operation, prepared=prepared, assertions=assertions, read_call=read_call,
            build_plan=build_plan, validate_child=validate_child,
        )
    if operation == "waapi.call":
        return operation_manifest_call.guard(
            prepared=prepared, operation=operation, roles=roles, read_call=read_call,
            history_resolver=history_resolver, parse_call=parse_call,
        )
    if operation in UI_COMMAND_OPERATIONS:
        operation_ui_command_workflow.guard(
            operation, prepared, parse_request=parse_request,
            read_call=read_call, assertions=assertions, readbacks=readbacks,
        )
        return _receipt(operation, assertions, readbacks)

    if operation in REPLAY_GUARD_OPERATIONS:
        operation_replay_guard.guard(
            operation, prepared, parse_request=parse_request,
            prepare=prepare, assertions=assertions,
        )
    pre_state = prepared.get("pre_state")
    if not operation_role_guard.guard(
        roles, pre_state=pre_state, read_call=read_call, assertions=assertions, readbacks=readbacks,
    ):
        return _receipt(operation, assertions, readbacks)
    operation_conditions.check_related(
        pre_state, read_call=read_call, assertions=assertions, readbacks=readbacks,
    )
    operation_conditions.check_fields(
        pre_state, read_call=read_call, assertions=assertions, readbacks=readbacks,
    )
    operation_conditions.check_curves(
        pre_state.get("inline_curve_guards", []) if isinstance(pre_state, Mapping) else [],
        read_call=read_call, assertions=assertions, readbacks=readbacks, after_write=False,
    )
    # A single plan can include fields, a transfer, a graph and imports. Each
    # guard sees the same sealed evidence and appends its own checks in order.
    operation_object_fields.guard(
        pre_state=pre_state, roles=roles, clear_field=clear_field, read_call=read_call,
        readbacks=readbacks, assertions=assertions,
    )
    operation_transfer.guard(
        pre_state=pre_state, read_call=read_call, readbacks=readbacks, assertions=assertions,
        copy_proof_context=copy_proof_context,
    )
    operation_platform_link.guard(
        pre_state=pre_state, read_call=read_call, readbacks=readbacks, assertions=assertions,
    )
    operation_rtpc.guard(
        pre_state=pre_state, prepared=prepared, read_call=read_call, readbacks=readbacks,
        assertions=assertions,
    )
    operation_plugin_creation.guard(
        operation=operation, prepared=prepared, pre_state=pre_state, read_call=read_call,
        readbacks=readbacks, assertions=assertions,
    )
    operation_graph_guard.guard(
        pre_state=pre_state, prepared=prepared, read_call=read_call,
        readbacks=readbacks, assertions=assertions,
    )
    operation_import_guard.guard(
        pre_state=pre_state, prepared=prepared, read_call=read_call,
        readbacks=readbacks, assertions=assertions,
    )
    operation_soundbank_workflow.guard(
        operation=operation, prepared=prepared, pre_state=pre_state, read_call=read_call,
        readbacks=readbacks, assertions=assertions, resolve_uri=resolve_uri,
    )

    if isinstance(pre_state, Mapping) and operation == "audio.import":
        operation_import_guard.guard_legacy(
            pre_state=pre_state, read_call=read_call, readbacks=readbacks, assertions=assertions,
        )

    if isinstance(pre_state, Mapping) and operation == "soundbank.setInclusions":
        operation_soundbank_inclusions.guard(
            pre_state=pre_state, read_call=read_call, readbacks=readbacks, assertions=assertions,
        )

    if isinstance(pre_state, Mapping) and operation in SWITCH_ASSIGNMENT_BUSINESS_OPERATIONS:
        switch_assignment.revalidate(
            pre_state,
            roles,
            read_call=read_call,
            resolve_identity=_resolve_identity,
            assertions=assertions,
            readbacks=readbacks,
        )
    return _receipt(operation, assertions, readbacks)


def _receipt(operation, assertions, readbacks) -> Mapping[str, Any]:
    ok = bool(assertions) and all(item.get("passed") is True for item in assertions)
    return {
        "contract": ROLE_VALIDATION_CONTRACT,
        "operation": operation,
        "ok": ok,
        "status": "valid" if ok else "repreview_required",
        "assertions": [_json_mapping(item) for item in assertions],
        "readbacks": [_json_mapping(item) for item in readbacks],
    }
