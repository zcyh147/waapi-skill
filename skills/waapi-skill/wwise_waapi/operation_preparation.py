"""Build one sealed Preview with family-owned plans and ordered preflight evidence."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Mapping

from . import (
    operation_debug,
    operation_delete,
    operation_graph_guard,
    operation_import_preview,
    operation_lua,
    operation_manifest_call,
    operation_object_create,
    operation_object_fields,
    operation_object_set,
    operation_object_text,
    operation_platform_link,
    operation_plugin_creation,
    operation_rtpc,
    operation_soundbank_inclusions,
    operation_soundbank_workflow,
    operation_switch_assignment as switch_assignment,
    operation_transfer,
    operation_ui_capture,
    operation_ui_command_workflow,
    operation_undo_group,
)
from .authoring_model_business import MODEL_READ_URI
from .builders.identity import ResolvedObject
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ReadCall,
    json_mapping as _json_mapping,
)
from .operation_identity import _resolve_identity
from .operation_preview import PreparedOperation
from .operation_ui_command_workflow import UI_COMMAND_OPERATIONS
from .operation_verification import VerificationResult
from .switch_assignment_business_contracts import SWITCH_ASSIGNMENT_BUSINESS_OPERATIONS
from .transaction_cleanup import persistent_project_cleanup


def prepare(
    request: OperationRequest,
    *,
    uri: str,
    read_call: ReadCall,
    history_resolver,
    copy_proof_context,
    compound_child: bool,
    parse_request: Callable[..., OperationRequest],
    parse_call: Callable,
    build_plan: Callable,
    prepare_child: Callable[..., PreparedOperation],
    verify_copy: Callable[..., VerificationResult],
) -> PreparedOperation:
    """Collect reads in order and seal roles, metadata and cleanup once per Preview."""
    reads: list[Mapping[str, Any]] = []

    def read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
        result = read_call(uri, args, options)
        if uri == MODEL_READ_URI and isinstance(result, list):
            reads.append({"uri": uri, "args": dict(args), "options": dict(options), "result": [_json_mapping(row) for row in result]})
            return result
        if not isinstance(result, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                f"Readback for {uri} must be a JSON object.",
                details={"uri": uri, "actual_type": type(result).__name__},
            )
        normalized = dict(result)
        reads.append({"uri": uri, "args": dict(args), "options": dict(options), "result": normalized})
        return normalized

    arguments = dict(request.arguments)
    roles: dict[str, ResolvedObject] = {}
    metadata: dict[str, Any] = {}
    warnings: list[str] = []

    if request.operation == "waapi.undoGroup":
        preview, verification, cleanup = operation_undo_group.prepare(
            request=request, arguments=arguments, read=read, metadata=metadata, warnings=warnings,
            parse_child=parse_request, prepare_child=prepare_child,
            build_plan=build_plan,
        )
    elif request.operation == "waapi.call":
        preview, verification, cleanup = operation_manifest_call.prepare(
            request=request, arguments=arguments, parsed_call=parse_call(request.version, arguments),
            read=read, read_call=read_call, metadata=metadata, roles=roles,
            history_resolver=history_resolver, warnings=warnings,
        )
    elif request.operation in {
        "lua.executeCliFile",
        "lua.executeCoreFile",
        "lua.executeCoreInline",
    }:
        preview, metadata, verification, cleanup = operation_lua.prepare(
            request,
            arguments=arguments,
        )
    elif request.operation in {"debug.setAsserts", "debug.setAutomationMode"}:
        preview, metadata, verification, cleanup = operation_debug.prepare_mode_change(
            request,
            arguments=arguments,
        )
    elif request.operation in {
        "debug.restartWaapiServers",
        "debug.testAssert",
        "debug.testCrash",
    }:
        preview, metadata, verification, cleanup = operation_debug.prepare_host_control(
            request,
            arguments=arguments,
        )
    elif request.operation == "object.create":
        preview, roles, metadata, verification, cleanup = operation_object_create.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation == "object.createPlugin":
        preview, roles, metadata, verification, cleanup = operation_plugin_creation.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation == "object.set":
        preview, roles, metadata, verification, cleanup = operation_object_set.prepare(
            request, arguments=arguments, read=read,
            stage_new_graphs=compound_child,
        )
    elif request.operation == "object.setLinked":
        preview, roles, metadata, verification, cleanup = operation_platform_link.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation == "object.setRTPC":
        preview, roles, metadata, verification, cleanup = operation_rtpc.prepare(
            request, arguments=arguments, read=read,
            prepare_graph=operation_object_set.prepare,
        )
    elif request.operation in UI_COMMAND_OPERATIONS:
        preview, metadata, verification, cleanup = operation_ui_command_workflow.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation == "ui.captureScreen":
        preview, verification, cleanup = operation_ui_capture.prepare(
            request,
            arguments=arguments,
        )
    elif request.operation == "object.delete":
        preview, roles, metadata, verification, cleanup = operation_delete.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation in {"object.copy", "object.move"}:
        preview, roles, metadata, verification, cleanup = operation_transfer.prepare(
            request, arguments=arguments, read=read, copy_proof_context=copy_proof_context,
        )
    elif request.operation in {"object.setName", "object.setNotes"}:
        preview, roles, metadata, verification, cleanup = operation_object_text.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation in {"object.setProperty", "object.setReference"}:
        preview, roles, metadata, verification, cleanup = operation_object_fields.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation == "audio.import":
        preview, roles, metadata, verification, cleanup = operation_import_preview.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation == "audio.importTabDelimited":
        preview, roles, metadata, verification, cleanup = operation_import_preview.prepare_table(
            request, arguments=arguments, read=read,
        )
    elif request.operation in {
        "soundbank.generate",
        "soundbank.convertExternalSources",
        "soundbank.processDefinitionFiles",
    }:
        preview, roles, metadata, verification, cleanup = operation_soundbank_workflow.prepare(
            request, uri=uri, arguments=arguments, read=read,
        )
    elif request.operation == "soundbank.setInclusions":
        preview, roles, metadata, verification, cleanup = operation_soundbank_inclusions.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation in SWITCH_ASSIGNMENT_BUSINESS_OPERATIONS:
        preview, roles, metadata, verification, cleanup = switch_assignment.prepare(
            request, arguments=arguments, read=read,
            resolve_identity=_resolve_identity,
        )
    else:  # pragma: no cover - parse_operation_request closes this branch.
        raise OperationContractError("OPERATION_BOUNDARY", f"No preparer exists for {request.operation}.")

    # Own the mappings we extend after the family has produced its plan.
    roles = dict(roles)
    metadata = dict(metadata)
    if request.operation in {"object.create", "object.set"}:
        operation_graph_guard.prepare_control_surface(
            request=request, arguments=arguments, metadata=metadata, roles=roles,
            read=read, warnings=warnings,
        )

    if "voice_source_staging" in arguments:
        from .voice_source_staging import prepare as prepare_staging, projection as staging_projection
        metadata["voice_source_staging"] = prepare_staging(arguments["voice_source_staging"], read)
        preview = replace(preview, evidence_plan=(*preview.evidence_plan,
            {"staged_completion": staging_projection(arguments["voice_source_staging"])}))
    if isinstance(copy_proof_context, Mapping) and copy_proof_context.get('save_origin') is not None:
        from .source_copy_proof import ORIGIN, SAVE, revalidate_origin
        origin = copy_proof_context['save_origin']
        if request.operation != 'waapi.call' or request.arguments != {'api': SAVE, 'args': {}, 'options': {}}:
            raise OperationContractError('INVALID_SOURCE_COPY_SAVE', 'Generated Save cannot alter the fixed versioned request')
        revalidate_origin(origin, copy_proof_context, read=read, verify_copy=verify_copy)
        metadata[ORIGIN] = origin
    operation_graph_guard.apply_saved_boundaries(
        metadata=metadata, verification=verification, compound_child=compound_child, warnings=warnings,
    )
    return PreparedOperation(
        request=request,
        semantic_preview=preview,
        resolved_roles={name: value.as_dict() for name, value in roles.items()},
        preflight_reads=tuple(reads),
        pre_state={name: dict(value.row) for name, value in roles.items()} | metadata,
        verification_plan=verification,
        cleanup=persistent_project_cleanup(cleanup),
        warnings=tuple(warnings),
    )
