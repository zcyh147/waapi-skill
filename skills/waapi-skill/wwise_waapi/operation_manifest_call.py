"""Prepare manifest calls and repeat their ordered, bounded authority checks before dispatch."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from . import (
    operation_authoring_layout,
    operation_authoring_model,
    operation_blend_assignment,
    operation_conversion_plugin,
    operation_history,
    operation_log,
    operation_paste,
    operation_profiler,
    operation_project_files,
    operation_project_setting,
    operation_remote,
    operation_soundengine,
    operation_source_control,
    operation_tone,
    operation_transport,
)
from .authoring_layout_business import LAYOUT_MUTATION_URIS
from .authoring_model_business import MODEL_OPERATIONS
from .builders.common import SemanticEnvelope, SemanticPreview
from .builders.identity import OBJECT_GET_URI
from .console_project_operations import CLI_PROJECT_FILE_URIS
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ROLE_VALIDATION_CONTRACT,
    ReadCall,
    json_mapping as _json_mapping,
    object_contract as _object_contract,
)
from .operation_object_reads import _bounded_multi_identity_read
from .operation_readbacks import identity_key as _identity_key, same_identity as _same_identity
from .operation_remote import REMOTE_DISCONNECT_URI
from .profiler_capture_artifact import SAVE_CAPTURE_URI
from .runtime_inspection_business_contracts import (
    LOG_ADD_ITEM_URI,
    LOG_CLEAR_URI,
    PROFILER_MOVE_CURSOR_URI,
    PROFILER_SET_CURSOR_TIME_URI,
    REMOTE_CONNECT_URI,
    TRANSPORT_CREATE_URI,
    TRANSPORT_DESTROY_URI,
    TRANSPORT_EXECUTE_ACTION_URI,
)
from .transaction_cleanup import build_transaction_cleanup_spec


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "waapi.call": spec(
            "waapi.call",
            "manifest://waapi.call",
            "public-execution-contract",
            "Execute one manifest-registered guarded function without model-authored code.",
            ("api",),
            ("args", "options", "io_root", "result_projection", "layout_binding", "model_binding", "source_control_binding", "provider_profile_binding", "history_binding"),
            argument_contract=_object_contract(
                ("api",),
                {
                    "api": {
                        "type": "string",
                        "pattern": r"^ak\.",
                        "description": (
                            "Reflected WAAPI URI at $.arguments.api; sibling of args, "
                            "options, and io_root."
                        ),
                    },
                    "args": {
                        "type": "object",
                        "description": (
                            "Only the reflected API arguments at $.arguments.args; "
                            "never place io_root or operation-envelope fields here."
                        ),
                    },
                    "options": {
                        "type": "object",
                        "description": (
                            "Reflected API options at $.arguments.options; use an empty "
                            "object when the request needs no options."
                        ),
                    },
                    "io_root": {
                        "type": "string",
                        "minLength": 1,
                        "description": (
                            "Absolute isolated I/O root at $.arguments.io_root; it is a "
                            "sibling of api, args, and options and must never be nested "
                            "inside args."
                        ),
                    },
                    "source_control_binding": {"type": "object", "description": "Gateway-owned exact object-to-file scope proof; never forwarded."},
                    "history_binding": {"type": "object", "description": "Gateway-owned latest-history scoped expectation proof; never forwarded."},
                    "provider_profile_binding": {"type": "object", "description": "Gateway-owned protected provider profile recipe; native values resolve only during dispatch."},
                    "model_binding": {"type": "object", "description": "Gateway-owned Authoring resource and declaration proof."},
                    "layout_binding": {"type": "object", "description": "Gateway-owned scoped Authoring layout identity proof; never forwarded."},
                    "result_projection": {
                        "type": "object",
                        "description": (
                            "Gateway-owned bounded result projection for the exact "
                            "closed business route; never forwarded to WAAPI."
                        ),
                    },
                },
                optional=("args", "options", "io_root", "result_projection", "layout_binding", "model_binding", "source_control_binding", "provider_profile_binding", "history_binding"),
            ),
            constraints=(
                "api must be reflected by the requested Wwise version",
                "api must resolve to transaction, managed_transaction, or isolated_transaction",
                "args/options must pass the packaged reflected schema",
                "isolated transactions audit absolute paths and confine explicit writes under io_root",
                "execution is bound to immutable preview authorization",
            ),
        ),
    }


def _verification_plan(
    *,
    api: str,
    version: str,
    args: Mapping[str, Any],
    strategy: str,
    result_projection: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    common = {"uri": api, "version": version}
    if api in CLI_PROJECT_FILE_URIS:
        return operation_project_files.process_plan(common, strategy)
    if api == operation_project_setting.ACTIVE_SOURCE_URI:
        return operation_project_setting.active_source_plan(common, args, strategy)
    if api == operation_project_setting.RANGE_URI:
        return operation_project_setting.range_plan(common, args, strategy)
    if api in {REMOTE_CONNECT_URI, REMOTE_DISCONNECT_URI}:
        return operation_remote.connection_plan(common, api, version, args, strategy)
    if api in {PROFILER_MOVE_CURSOR_URI, PROFILER_SET_CURSOR_TIME_URI} and version == "2025.1":
        return operation_profiler.cursor_plan(common, strategy)
    if api == TRANSPORT_EXECUTE_ACTION_URI:
        return operation_transport.action_plan(common, args, strategy)
    if api in {LOG_ADD_ITEM_URI, LOG_CLEAR_URI} and version in {"2023.1", "2024.1", "2025.1"}:
        return operation_log.channel_plan(common, api, args, strategy)
    if api == TRANSPORT_CREATE_URI:
        return operation_transport.creation_plan(common, args, strategy)
    if api == TRANSPORT_DESTROY_URI:
        return operation_transport.removal_plan(common, api, args, strategy)
    return {
        "kind": "result-schema",
        **common,
        "strategy": strategy,
        **(
            {"result_projection": dict(result_projection)}
            if result_projection is not None
            else {}
        ),
    }


def prepare(
    *, request: OperationRequest, arguments, parsed_call, read: ReadCall, read_call: ReadCall,
    metadata, roles, history_resolver, warnings,
) -> tuple[SemanticPreview, Mapping[str, Any], Mapping[str, Any]]:
    api, call_args, call_options, execution_contract = parsed_call
    call_metadata = {"execution_contract": execution_contract, "model_authored_code": False}
    if api == "ak.wwise.core.audio.setConversionPlugin":
        operation_conversion_plugin.prepare(
            call_args=call_args, request=request, read=read, metadata=metadata,
            call_metadata=call_metadata, warnings=warnings,
        )
    if api == operation_project_setting.ACTIVE_SOURCE_URI:
        operation_project_setting.disclose_linkage(
            call_metadata=call_metadata, warnings=warnings,
        )
    if api == "ak.wwise.core.object.pasteProperties":
        operation_paste.disclose_selection(call_args=call_args, call_metadata=call_metadata, warnings=warnings)
    blend_plan = None
    if api == "ak.wwise.core.blendContainer.addAssignment":
        call_args, blend_plan = operation_blend_assignment.prepare(
            api=api, call_args=call_args, request=request, read=read, metadata=metadata,
            call_metadata=call_metadata, warnings=warnings,
        )
    preview = SemanticPreview(
        envelope=SemanticEnvelope(
            uri=api,
            args=call_args,
            options=call_options,
            metadata=call_metadata,
        ),
        source_note_family="public-execution-contract",
        version=request.version,
        requires_destructive_gate=True,
        raw_dispatch_allowed=False,
    )
    verification = _verification_plan(
        api=api,
        version=request.version,
        args=call_args,
        strategy=str(execution_contract["verification_strategy"]),
        result_projection=(
            arguments.get("result_projection")
            if isinstance(arguments.get("result_projection"), Mapping)
            else None
        ),
    )
    if api == TRANSPORT_EXECUTE_ACTION_URI:
        operation_transport.prepare_action(
            metadata=metadata, call_args=call_args, request=request, read=read, verification=verification,
        )
    if api in {LOG_ADD_ITEM_URI, LOG_CLEAR_URI}:
        operation_log.prepare(
            api=api, request=request, metadata=metadata, read=read, read_call=read_call,
            verification=verification, warnings=warnings,
        )
    if blend_plan is not None:
        verification = blend_plan
    if api == SAVE_CAPTURE_URI:
        verification = operation_profiler.prepare_capture(
            call_args=call_args, arguments=arguments, execution_contract=execution_contract,
            request=request, warnings=warnings,
        )
    if api == operation_project_setting.ACTIVE_SOURCE_URI:
        operation_project_setting.prepare_source(
            api=api, call_args=call_args, read=read, request=request, metadata=metadata, roles=roles,
        )
    if api in {REMOTE_CONNECT_URI, REMOTE_DISCONNECT_URI}:
        operation_remote.prepare(metadata=metadata, request=request, read=read)
    if arguments.get("history_binding") is not None:
        preview, verification = operation_history.prepare(
            api=api, request=request, arguments=arguments, history_resolver=history_resolver,
            read=read, metadata=metadata, preview=preview, call_args=call_args, call_options=call_options,
        )
    if arguments.get("provider_profile_binding") is not None:
        verification = operation_source_control.prepare_provider(
            api=api, request=request, arguments=arguments, metadata=metadata,
        )
    if arguments.get("source_control_binding") is not None:
        operation_source_control.prepare_files(
            api=api, arguments=arguments, metadata=metadata, read=read,
        )
    if api in operation_project_files.PREPARED_URIS:
        preview, verification = operation_project_files.prepare(
            api, call_args, execution_contract, request.version, preview, verification, metadata,
        )
    if api == operation_tone.TONE_URI:
        verification = operation_tone.prepare(
            call_args=call_args, execution_contract=execution_contract, request=request,
        )
    if api in MODEL_OPERATIONS:
        verification = operation_authoring_model.prepare(
            api=api, request=request, arguments=arguments, call_args=call_args, metadata=metadata, read=read,
        )
    if api in LAYOUT_MUTATION_URIS:
        preview, verification = operation_authoring_layout.prepare(
            api=api, request=request, arguments=arguments, call_args=call_args, call_options=call_options, preview=preview, metadata=metadata, read=read,
        )
    cleanup = build_transaction_cleanup_spec(
        api,
        call_args,
        execution_contract,
    )
    if api.startswith("ak.soundengine."):
        verification = operation_soundengine.prepare(
            api=api, call_args=call_args, request=request, read=read,
            roles=roles, verification=verification, warnings=warnings,
        )
    metadata["execution_contract"] = execution_contract
    return preview, verification, cleanup


def guard(
    *, prepared, operation, roles, read_call: ReadCall, history_resolver, parse_call: Callable,
) -> Mapping[str, Any]:
    assertions: list[Mapping[str, Any]] = []
    readbacks: list[Mapping[str, Any]] = []
    request_payload = prepared.get("request")
    dispatch_payload = prepared.get("dispatch")
    if not isinstance(request_payload, Mapping) or not isinstance(dispatch_payload, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "waapi.call preview lacks request or dispatch data.")
    version = request_payload.get("version")
    arguments = request_payload.get("arguments")
    if not isinstance(version, str) or not isinstance(arguments, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "waapi.call preview lacks versioned arguments.")
    api, call_args, call_options, execution_contract = parse_call(version, arguments)
    if api == TRANSPORT_EXECUTE_ACTION_URI:
        terminal = operation_transport.guard_action(
            prepared=prepared, call_args=call_args, version=version, operation=operation,
            read_call=read_call, readbacks=readbacks,
        )
        if terminal is not None:
            return terminal
    if api == SAVE_CAPTURE_URI:
        operation_profiler.guard_capture(
            prepared=prepared, call_args=call_args, arguments=arguments,
            execution_contract=execution_contract, version=version,
        )
    if api == "ak.wwise.core.blendContainer.addAssignment" and "blend_assignment" in prepared.get("pre_state", {}):
        call_args = operation_blend_assignment.guard(
            prepared=prepared, call_args=call_args, read_call=read_call, version=version,
        )
    if api == "ak.wwise.core.audio.setConversionPlugin":
        operation_conversion_plugin.guard(
            prepared=prepared, call_args=call_args, read_call=read_call, version=version,
        )
    if api in {LOG_ADD_ITEM_URI, LOG_CLEAR_URI}:
        operation_log.guard(prepared=prepared, call_args=call_args, read_call=read_call, version=version)
    if api in {REMOTE_CONNECT_URI, REMOTE_DISCONNECT_URI}:
        operation_remote.guard(prepared=prepared, version=version, read_call=read_call, readbacks=readbacks)
    if arguments.get("provider_profile_binding") is not None:
        operation_source_control.guard_provider(
            arguments=arguments, prepared=prepared,
        )
    if api in operation_project_files.PREPARED_URIS:
        operation_project_files.guard(api, call_args, execution_contract, version, prepared)
    if api == operation_tone.TONE_URI:
        operation_tone.guard(
            prepared=prepared, call_args=call_args, execution_contract=execution_contract, version=version,
        )
    if api in LAYOUT_MUTATION_URIS:
        operation_authoring_layout.guard(
            api=api, arguments=arguments, prepared=prepared, call_args=call_args, read_call=read_call, readbacks=readbacks,
        )
    if api == 'ak.wwise.ui.model.setState':
        operation_authoring_model.guard(
            prepared=prepared, call_args=call_args, read_call=read_call,
        )
    expected = {"uri": api, "args": dict(call_args), "options": dict(call_options)}
    actual = {
        "uri": dispatch_payload.get("uri"),
        "args": dispatch_payload.get("args"),
        "options": dispatch_payload.get("options"),
    }
    passed = actual == expected
    assertions.append(
        {
            "name": "waapi.call dispatch still matches the reviewed versioned contract",
            "passed": passed,
            "evidence": {
                "expected": expected,
                "actual": actual,
                "route": execution_contract["route"],
            },
        }
    )
    if arguments.get("history_binding") is not None:
        history_unchanged = operation_history.guard(
            prepared=prepared, history_resolver=history_resolver, read_call=read_call,
            readbacks=readbacks, assertions=assertions,
        )
        passed = passed and history_unchanged
    if arguments.get("source_control_binding") is not None:
        binding_unchanged = operation_source_control.guard_files(
            api=api, arguments=arguments, prepared=prepared, read_call=read_call, readbacks=readbacks, assertions=assertions,
        )
        passed = passed and binding_unchanged
    source_guard = prepared.get("pre_state", {}).get("active_source_plugin_binding")
    roles_unchanged = _guard_roles(
        prepared=prepared, roles=roles, source_guard=source_guard, call_args=call_args,
        read_call=read_call, assertions=assertions, readbacks=readbacks,
    )
    passed = passed and roles_unchanged
    expose_readbacks = (
        api in LAYOUT_MUTATION_URIS
        or arguments.get("source_control_binding") is not None
        or arguments.get("history_binding") is not None
        or source_guard is not None
    )
    return {
        "contract": ROLE_VALIDATION_CONTRACT,
        "operation": operation,
        "ok": passed,
        "status": "valid" if passed else "repreview_required",
        "assertions": [_json_mapping(item) for item in assertions],
        "readbacks": [_json_mapping(item) for item in readbacks] if expose_readbacks else [],
    }


def _guard_roles(*, prepared, roles, source_guard, call_args, read_call: ReadCall, assertions, readbacks) -> bool:
    role_snapshots: list[tuple[str, Any, Mapping[str, Any]]] = []
    for role, snapshot_value in roles.items():
        if not isinstance(snapshot_value, Mapping):
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"Resolved role {role!r} is malformed.",
            )
        object_id = snapshot_value.get("object")
        expected_row = snapshot_value.get("row")
        if object_id is None or not isinstance(expected_row, Mapping):
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"Resolved role {role!r} lacks object/row evidence.",
            )
        _identity_key(object_id)
        role_snapshots.append((str(role), object_id, expected_row))
    if not role_snapshots:
        if source_guard is not None:
            raise OperationContractError("INVALID_PREVIEW", "Active source binding lacks resolved roles.")
        return True

    role_batch = _bounded_multi_identity_read(
        [object_id for _, object_id, _ in role_snapshots],
        fields=operation_project_setting.role_fields(prepared),
        read=read_call,
        context="Prepared waapi.call business role validation",
    )
    readbacks.append(
        {
            "role": "resolved-roles",
            "roles": [role for role, _, _ in role_snapshots],
            "uri": OBJECT_GET_URI,
            "args": role_batch["args"],
            "options": role_batch["options"],
            "result": role_batch["result"],
        }
    )
    passed = role_batch["exact"]
    assertions.append(
        {
            "name": "waapi.call resolved role GUID batch is exact",
            "passed": role_batch["exact"],
            "evidence": {
                "requested_unique_ids": role_batch["args"]["from"]["id"],
                "missing_ids": role_batch["missing_ids"],
                "duplicate_ids": role_batch["duplicate_ids"],
                "extra_rows": role_batch["extra_rows"],
                "malformed_rows": role_batch["malformed_rows"],
            },
        }
    )
    for role, object_id, expected_row in role_snapshots:
        rows = role_batch["rows_by_key"].get(_identity_key(object_id), [])
        role_passed = len(rows) == 1
        if role_passed:
            actual = rows[0]
            role_passed = all(
                (
                    _same_identity(actual.get(field_name), expected_row.get(field_name))
                    if field_name == "id"
                    else actual.get(field_name) == expected_row.get(field_name)
                )
                for field_name in ("id", "name", "type", "path")
                if field_name in expected_row
            )
        passed = passed and role_passed
        assertions.append(
            {
                "name": f"waapi.call {role} identity is unchanged",
                "passed": role_passed,
                "evidence": {
                    "expected": dict(expected_row),
                    "actual": rows,
                },
            }
        )
    if source_guard is not None:
        unchanged = operation_project_setting.guard_source(
            source_guard=source_guard, role_batch=role_batch, read_call=read_call,
            readbacks=readbacks, call_args=call_args, assertions=assertions,
        )
        passed = passed and unchanged
    return passed
