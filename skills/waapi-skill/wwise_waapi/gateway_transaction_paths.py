"""Audit authorized filesystem paths and translate transient dispatch values."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .gateway_transaction_context import CheckedCall, ExecutionPlan, LeasedTransaction
from .gateway_transaction_evidence import transaction_cleanup_payload
from .platform_paths import (
    WWISE_WIRE_PATH_INPUT_AUDIT_CONTRACT,
    WwiseWirePathError,
    adapt_cli_dispatch_paths,
    requires_wwise_wire_path_adaptation,
)
from .recovery import PREWRITE_GUARD_REJECTION


NAMED_OPERATION_WIRE_PATH_URIS: Mapping[str, str] = {
    "audio.importTabDelimited": "ak.wwise.core.audio.importTabDelimited",
    "lua.executeCliFile": "ak.wwise.cli.executeLuaScript",
    "soundbank.convertExternalSources": (
        "ak.wwise.core.soundbank.convertExternalSources"
    ),
    "soundbank.processDefinitionFiles": (
        "ak.wwise.core.soundbank.processDefinitionFiles"
    ),
}


def _validated_tab_import_wire_path_input_audit(
    *,
    call_uri: str,
    prepared: Mapping[str, Any],
    import_guard: Mapping[str, Any],
    io_audit: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Bind the one reviewed tab-import read path to dispatch and file proof."""

    if (
        io_audit.get("contract") != WWISE_WIRE_PATH_INPUT_AUDIT_CONTRACT
        or io_audit.get("uri") != call_uri
        or io_audit.get("scope") != "transient_dispatch_read_paths_only"
    ):
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import path audit has an unsupported contract, URI, or scope.",
        )
    audit_paths = io_audit.get("paths")
    if not isinstance(audit_paths, list) or len(audit_paths) != 1:
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import path audit must contain exactly one path.",
        )
    audit_path = audit_paths[0]
    expected_path_keys = {
        "section",
        "json_path",
        "field",
        "role",
        "raw_path",
        "resolved_path",
    }
    if (
        not isinstance(audit_path, Mapping)
        or set(audit_path) != expected_path_keys
        or audit_path.get("section") != "args"
        or audit_path.get("json_path") != "$.args.importFile"
        or audit_path.get("field") != "importFile"
        or audit_path.get("role") != "read"
    ):
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import path audit does not name the reviewed importFile input.",
        )

    dispatch = prepared.get("dispatch")
    dispatch_args = dispatch.get("args") if isinstance(dispatch, Mapping) else None
    import_file = (
        dispatch_args.get("importFile")
        if isinstance(dispatch_args, Mapping)
        else None
    )
    file_proofs = import_guard.get("file_proofs")
    if (
        import_guard.get("source_operation") != "audio.importTabDelimited"
        or not isinstance(dispatch, Mapping)
        or dispatch.get("uri") != call_uri
        or not isinstance(import_file, str)
        or not isinstance(file_proofs, list)
    ):
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import path audit is not bound to one prepared importFile proof.",
        )
    import_file_proof_rows = [
        row
        for row in file_proofs
        if isinstance(row, Mapping) and row.get("field") == "import_file"
    ]
    if len(import_file_proof_rows) != 1:
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import path audit requires one unique importFile proof.",
        )
    file_proof = import_file_proof_rows[0].get("proof")
    proven_path = file_proof.get("path") if isinstance(file_proof, Mapping) else None
    if (
        not isinstance(proven_path, str)
        or not Path(proven_path).is_absolute()
        or audit_path.get("raw_path") != import_file
        or audit_path.get("resolved_path") != proven_path
        or import_file != proven_path
    ):
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import dispatch, path audit, and canonical file proof differ.",
        )
    return io_audit


def prepared_wire_path_io_audit(
    *,
    operation: str,
    call_uri: str,
    prepared: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Return the sealed I/O audit for one closed path-bearing dispatch."""

    pre_state = prepared.get("pre_state")
    if not isinstance(pre_state, Mapping):
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISSING",
            "The authorized preview lacks sealed execution state for path adaptation.",
        )
    import_guard: Mapping[str, Any] | None = None
    if operation == "waapi.call" and requires_wwise_wire_path_adaptation(call_uri):
        execution_contract = pre_state.get("execution_contract")
        io_audit = (
            execution_contract.get("io_audit")
            if isinstance(execution_contract, Mapping)
            else None
        )
        context = "CLI or Console"
    else:
        expected_uri = NAMED_OPERATION_WIRE_PATH_URIS.get(operation)
        if expected_uri != call_uri:
            raise WwiseWirePathError(
                "WIRE_PATH_OPERATION_MISMATCH",
                "The path-bearing dispatch does not match a reviewed named operation.",
                details={
                    "operation": operation,
                    "uri": call_uri,
                    "expected_uri": expected_uri,
                },
            )
        if operation == "lua.executeCliFile":
            io_audit = pre_state.get("lua_io_audit")
            context = "Lua"
        elif operation == "audio.importTabDelimited":
            import_guard = pre_state.get("import_guard")
            io_audit = (
                import_guard.get("wire_path_input_audit")
                if isinstance(import_guard, Mapping)
                else None
            )
            context = "tab-delimited import"
        else:
            soundbank_guard = pre_state.get("soundbank_guard")
            io_audit = (
                soundbank_guard.get("io_audit")
                if isinstance(soundbank_guard, Mapping)
                else None
            )
            context = "SoundBank"
    if not isinstance(io_audit, Mapping):
        audit_name = (
            "path audit"
            if operation == "audio.importTabDelimited"
            else "isolated-I/O audit"
        )
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISSING",
            f"The authorized {context} preview lacks its sealed {audit_name}.",
        )
    if operation == "audio.importTabDelimited":
        if not isinstance(import_guard, Mapping):
            raise WwiseWirePathError(
                "WIRE_PATH_AUDIT_MISSING",
                "The authorized tab-delimited import preview lacks its sealed import guard.",
            )
        return _validated_tab_import_wire_path_input_audit(
            call_uri=call_uri,
            prepared=prepared,
            import_guard=import_guard,
            io_audit=io_audit,
        )
    if io_audit.get("uri") != call_uri:
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The sealed isolated-I/O audit names a different dispatch URI.",
            details={"uri": call_uri, "audit_uri": io_audit.get("uri")},
        )
    return io_audit


@dataclass(frozen=True)
class WireDispatch:
    """Transient dispatch values and the adaptation proof for the journal."""

    runtime_call_args: Mapping[str, Any]
    runtime_call_options: Mapping[str, Any]
    wire_path_output: Mapping[str, Any]


def adapt_dispatch(
    tx: LeasedTransaction, plan: ExecutionPlan, call: CheckedCall,
) -> WireDispatch | dict[str, Any]:
    runtime_call_args = call.call_args
    runtime_call_options = call.call_options
    wire_path_adaptation: Mapping[str, Any] | None = None
    if requires_wwise_wire_path_adaptation(plan.call_uri) and not (plan.call_uri == 'ak.wwise.ui.model.registerWafm' and not isinstance(call.call_args.get('wafm'), str)):
        sealed_project_guard = tx.artifact.get("project_guard")
        try:
            io_audit = prepared_wire_path_io_audit(
                operation=plan.operation,
                call_uri=plan.call_uri,
                prepared=tx.prepared,
            )
            if not isinstance(sealed_project_guard, Mapping):
                raise WwiseWirePathError(
                    "WIRE_PATH_CONTEXT_UNAVAILABLE",
                    "The authorized path-bearing preview lacks its sealed project guard.",
                )
            adapted_dispatch = adapt_cli_dispatch_paths(
                uri=plan.call_uri,
                args=call.call_args,
                options=call.call_options,
                io_audit=io_audit,
                project_guard=sealed_project_guard,
                current_project_guard=plan.current_guard,
            )
        except WwiseWirePathError as exc:
            adaptation_error = exc.as_dict()
            repreview = tx.store.require_repreview(
                tx.transaction_id,
                expected_authorization=tx.record.state,
                details={
                    "error_code": exc.error_code,
                    "wire_path_adaptation": adaptation_error,
                },
            )
            return {
                "ok": False,
                "status": "repreview_required",
                "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                **tx.common,
                "transaction_id": tx.transaction_id,
                "state": repreview.state.value,
                "artifact_hash": tx.preview.artifact_hash,
                "error_code": exc.error_code,
                "message": str(exc),
                "details": exc.details,
                "schema_validation": call.schema_validation.as_dict(),
                "wire_path_adaptation": adaptation_error,
                "role_validation": plan.role_validation,
                "guard_validation": plan.guard_validation,
                "project_call": plan.project_call,
                "executed": False,
                "verified": False,
                "cleanup": transaction_cleanup_payload(tx.prepared, phase="preview"),
                "automatic_retry": False,
            }
        runtime_call_args = adapted_dispatch.args
        runtime_call_options = adapted_dispatch.options
        wire_path_adaptation = adapted_dispatch.proof
    wire_path_output = (
        {"wire_path_adaptation": dict(wire_path_adaptation)}
        if wire_path_adaptation is not None
        else {}
    )
    return WireDispatch(
        runtime_call_args=runtime_call_args,
        runtime_call_options=runtime_call_options,
        wire_path_output=wire_path_output,
    )
