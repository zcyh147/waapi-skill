"""Seal and replay project-bound plans for SoundBank generation, conversion and Definition files."""

from __future__ import annotations

from typing import Any, Callable, Mapping

from . import (
    operation_soundbank_definition,
    operation_soundbank_external,
    operation_soundbank_generation,
)
from .builders.common import SemanticPreview
from .builders.identity import ResolvedObject
from .io_policy import IOPolicyError, validate_isolated_io
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ReadCall,
    _mapping_sequence,
    json_mapping as _json_mapping,
)
from .operation_field_metadata import _non_empty_string
from .operation_preview import _closed_operation_preview
from .operation_soundbank import (
    SoundBankContractError,
    build_external_sources_operation_plan,
    build_generate_operation_plan,
    build_process_definition_operation_plan,
    capture_artifact_tree,
    compare_artifact_trees,
    verify_file_proof as verify_soundbank_file_proof,
)
from .operation_soundbank_evidence import _soundbank_input_file_proofs
from .operation_soundbank_project import _soundbank_project_info
from .operation_verification import VerificationResult, _execution_payload, _verification
from .versions import SUPPORTED_WWISE_VERSION_KEYS


def prepare(
    request: OperationRequest,
    *,
    uri: str,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    roles: dict[str, ResolvedObject] = {}
    io_root = _non_empty_string(arguments.get("io_root"), field="io_root")
    project_info, project_authority, project_validation = _soundbank_project_info(
        request.version,
        io_root=io_root,
        roles=roles,
        read=read,
    )
    if request.operation == "soundbank.generate":
        plan_arguments = operation_soundbank_generation.normalize_arguments(arguments, roles=roles, read=read)
    elif request.operation == "soundbank.convertExternalSources":
        plan_arguments = {"sources": [dict(row) for row in _mapping_sequence(arguments.get("sources"), field="sources")]}
    else:
        files = arguments.get("files")
        if not isinstance(files, list):  # parse_operation_request closes this branch.
            raise OperationContractError("INVALID_ARGUMENT", "files must be an array.")
        plan_arguments = {"files": list(files)}

    plan = _build_soundbank_plan(
        request.operation,
        plan_arguments,
        version=request.version,
        project_info=project_info,
        io_root=io_root,
        project_context_authority=project_authority,
        read=read,
    )
    if request.operation == "soundbank.convertExternalSources":
        operation_soundbank_external.resolve_conversions(plan, roles=roles, read=read)

    snapshots = _capture_soundbank_artifact_snapshots(plan, io_root=io_root)
    definition_oracle: Mapping[str, Any] | None = None
    if request.operation == "soundbank.processDefinitionFiles":
        definition_oracle = operation_soundbank_definition.prepare_oracle(plan, version=request.version, roles=roles, read=read)

    dispatch_args = plan.get("dispatch_args")
    if not isinstance(dispatch_args, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Closed SoundBank plan lacks dispatch_args.")
    wire_path_io_audit: Mapping[str, Any] | None = None
    if request.operation in {
        "soundbank.convertExternalSources",
        "soundbank.processDefinitionFiles",
    }:
        try:
            wire_path_io_audit = validate_isolated_io(
                version=request.version,
                uri=uri,
                args=dispatch_args,
                options={},
                io_root=io_root,
            ).as_dict()
        except IOPolicyError as exc:
            raise OperationContractError(
                exc.error_code,
                str(exc),
                details={"io_policy": exc.as_dict()},
            ) from exc
    preview = _closed_operation_preview(
        uri=uri,
        args=dispatch_args,
        options={},
        version=request.version,
        family="closed-soundbank",
        metadata={
            "closed_soundbank_plan": plan.get("contract"),
            "plan_sha256": plan.get("plan_sha256"),
            "project_context_authority": project_authority,
            "project_info_validation": project_validation,
            "artifact_snapshot_count": len(snapshots),
            "caller_expected_rows_accepted": False,
        },
    )
    guard: dict[str, Any] = {
        "kind": request.operation,
        "version": request.version,
        "plan_arguments": _json_mapping(plan_arguments),
        "io_root": io_root,
        "project_context_authority": project_authority,
        "plan_sha256": plan.get("plan_sha256"),
        "artifact_snapshots": snapshots,
    }
    if request.operation == "soundbank.generate":
        guard["generation_selection_reads"] = operation_soundbank_generation.selection_reads(
            arguments, plan_arguments, read=read,
        )
    if wire_path_io_audit is not None:
        guard["io_audit"] = _json_mapping(wire_path_io_audit)
    if definition_oracle is not None:
        guard["definition_oracle"] = _json_mapping(definition_oracle)
    verification: dict[str, Any] = {
        "kind": (
            "soundbank-definition-exact"
            if request.operation == "soundbank.processDefinitionFiles"
            else "soundbank-artifact-exact"
        ),
        "source_operation": request.operation,
        "uri": uri,
        "version": request.version,
        "plan": _json_mapping(plan),
        "artifact_snapshots": snapshots,
    }
    if request.operation == "soundbank.generate":
        operation_soundbank_generation.bind_verification(verification, plan)
    if definition_oracle is not None:
        operation_soundbank_definition.bind_verification(verification, definition_oracle)
    cleanup = {
        "kind": "retain-project-and-outputs",
        "automatic": False,
        "automatic_retry": False,
        "failure_policy": "retain_project_and_outputs_for_diagnosis",
        "success_policy": "retain_project_and_outputs",
        "io_root": io_root,
    }
    return preview, roles, {"soundbank_guard": guard}, verification, cleanup


def _build_soundbank_plan(
    operation: str,
    arguments: Mapping[str, Any],
    *,
    version: str,
    project_info: Mapping[str, Any],
    io_root: str,
    project_context_authority: str,
    read: ReadCall | None = None,
) -> dict[str, Any]:
    try:
        if operation == "soundbank.generate":
            return build_generate_operation_plan(
                arguments,
                version=version,
                project_info=project_info,
                io_root=io_root,
                project_context_authority=project_context_authority,
            )
        if operation == "soundbank.convertExternalSources":
            if any("output" not in row for row in arguments["sources"]):
                if read is None:
                    raise OperationContractError("INVALID_PREVIEW", "Omitted External Sources output requires its live Project property binding.")
                project_info = operation_soundbank_external.output_settings(
                    project_info, arguments, io_root=io_root, read=read,
                )
            return build_external_sources_operation_plan(
                arguments,
                version=version,
                project_info=project_info,
                io_root=io_root,
                project_context_authority=project_context_authority,
            )
        if operation == "soundbank.processDefinitionFiles":
            return build_process_definition_operation_plan(
                arguments,
                version=version,
                project_info=project_info,
                io_root=io_root,
                project_context_authority=project_context_authority,
            )
    except SoundBankContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    raise OperationContractError("INVALID_PREVIEW", f"Unsupported closed SoundBank operation {operation!r}.")


def _capture_soundbank_artifact_snapshots(
    plan: Mapping[str, Any],
    *,
    io_root: str,
) -> list[dict[str, Any]]:
    artifact_plan = plan.get("artifact_plan")
    if not isinstance(artifact_plan, Mapping):
        return []
    roots = artifact_plan.get("snapshot_roots")
    if not isinstance(roots, list):
        return []
    snapshots: list[dict[str, Any]] = []
    try:
        for root in roots:
            if not isinstance(root, str):
                raise SoundBankContractError("INVALID_EVIDENCE", "SoundBank snapshot root must be a string.")
            snapshots.append(capture_artifact_tree(root, io_root=io_root))
    except SoundBankContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    return snapshots


def guard(
    *, operation, prepared, pre_state, read_call: ReadCall, readbacks, assertions,
    resolve_uri: Callable[[str], str],
) -> None:
    soundbank_guard = pre_state.get("soundbank_guard") if isinstance(pre_state, Mapping) else None
    if isinstance(soundbank_guard, Mapping):
        guard_operation = soundbank_guard.get("kind")
        version = soundbank_guard.get("version")
        plan_arguments = soundbank_guard.get("plan_arguments")
        io_root = soundbank_guard.get("io_root")
        authority = soundbank_guard.get("project_context_authority")
        if (
            guard_operation not in {
                "soundbank.generate",
                "soundbank.convertExternalSources",
                "soundbank.processDefinitionFiles",
            }
            or guard_operation != operation
            or not isinstance(version, str)
            or not isinstance(plan_arguments, Mapping)
            or not isinstance(io_root, str)
            or not isinstance(authority, str)
        ):
            raise OperationContractError("INVALID_PREVIEW", "Closed SoundBank execution guard is malformed.")

        def soundbank_read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
            result = read_call(uri, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", f"{uri} SoundBank guard readback must be an object.")
            normalized = dict(result)
            readbacks.append({"role": "soundbank-guard", "uri": uri, "args": dict(args), "options": dict(options), "result": normalized})
            return normalized

        operation_soundbank_generation.guard_selection(
            soundbank_guard, soundbank_read=soundbank_read, assertions=assertions,
        )

        try:
            project_info, fresh_authority, project_validation = _soundbank_project_info(
                version,
                io_root=io_root,
                roles={},
                read=soundbank_read,
            )
            if fresh_authority != authority:
                raise OperationContractError(
                    "PROJECT_CONTEXT_AUTHORITY_CHANGED",
                    "The live SoundBank project-context authority changed after preview.",
                    details={"expected": authority, "actual": fresh_authority},
                )
            fresh_plan = _build_soundbank_plan(
                str(guard_operation),
                plan_arguments,
                version=version,
                project_info=project_info,
                io_root=io_root,
                project_context_authority=fresh_authority,
                read=soundbank_read,
            )
        except OperationContractError as exc:
            assertions.append(
                {
                    "name": "closed SoundBank inputs and project context can be replayed unchanged",
                    "passed": False,
                    "evidence": exc.as_dict(),
                }
            )
            fresh_plan = None
        else:
            assertions.append(
                {
                    "name": "live SoundBank project evidence still matches its closed versioned authority",
                    "passed": True,
                    "evidence": dict(project_validation),
                }
            )
        if isinstance(fresh_plan, Mapping):
            expected_sha = soundbank_guard.get("plan_sha256")
            actual_sha = fresh_plan.get("plan_sha256")
            assertions.append(
                {
                    "name": "closed SoundBank plan hash is unchanged since preview",
                    "passed": isinstance(expected_sha, str) and actual_sha == expected_sha,
                    "evidence": {"expected": expected_sha, "actual": actual_sha},
                }
            )
            prepared_dispatch = prepared.get("dispatch")
            expected_dispatch = {
                "uri": resolve_uri(str(guard_operation)),
                "args": fresh_plan.get("dispatch_args"),
                "options": {},
            }
            assertions.append(
                {
                    "name": "closed SoundBank dispatch still matches the replayed plan",
                    "passed": isinstance(prepared_dispatch, Mapping) and dict(prepared_dispatch) == expected_dispatch,
                    "evidence": {"expected": expected_dispatch, "actual": prepared_dispatch},
                }
            )

        expected_snapshots = soundbank_guard.get("artifact_snapshots")
        if not isinstance(expected_snapshots, list):
            raise OperationContractError("INVALID_PREVIEW", "SoundBank artifact snapshot guard is malformed.")
        for index, expected in enumerate(expected_snapshots):
            if not isinstance(expected, Mapping) or not isinstance(expected.get("root"), str):
                raise OperationContractError("INVALID_PREVIEW", "A SoundBank artifact snapshot is malformed.")
            try:
                actual = capture_artifact_tree(expected["root"], io_root=io_root)
            except SoundBankContractError as exc:
                passed = False
                evidence: Any = {"expected": dict(expected), "error": exc.as_dict()}
            else:
                passed = actual.get("snapshot_sha256") == expected.get("snapshot_sha256")
                evidence = {
                    "root": expected.get("root"),
                    "expected_snapshot_sha256": expected.get("snapshot_sha256"),
                    "actual_snapshot_sha256": actual.get("snapshot_sha256"),
                }
            assertions.append(
                {
                    "name": f"SoundBank artifact tree {index} is unchanged since preview",
                    "passed": passed,
                    "evidence": evidence,
                }
            )

        definition_oracle = soundbank_guard.get("definition_oracle")
        if isinstance(definition_oracle, Mapping):
            operation_soundbank_definition.guard(
                definition_oracle, soundbank_read=soundbank_read, assertions=assertions,
            )


def verify_artifacts(
    *, operation: str, plan: Mapping[str, Any], execution_result: Mapping[str, Any],
    assertions, readbacks, check, check_result_schema,
) -> VerificationResult:
    success_status = "verified"
    verification_strength = "operation_specific_readback"
    business_state_verified = True
    source_operation = plan.get("source_operation")
    version = plan.get("version")
    uri = plan.get("uri")
    closed_plan = plan.get("plan")
    before_snapshots = plan.get("artifact_snapshots")
    expected_uri = {
        "soundbank.generate": "ak.wwise.core.soundbank.generate",
        "soundbank.convertExternalSources": "ak.wwise.core.soundbank.convertExternalSources",
    }.get(source_operation)
    if (
        source_operation not in {"soundbank.generate", "soundbank.convertExternalSources"}
        or source_operation != operation
        or uri != expected_uri
        or version not in SUPPORTED_WWISE_VERSION_KEYS
        or not isinstance(closed_plan, Mapping)
        or not isinstance(before_snapshots, list)
        or not all(isinstance(item, Mapping) for item in before_snapshots)
    ):
        raise OperationContractError("INVALID_PREVIEW", "Closed SoundBank artifact verification plan is malformed.")
    check_result_schema(str(uri), str(version))
    payload = _execution_payload(execution_result)
    for proof_index, proof in enumerate(_soundbank_input_file_proofs(closed_plan, include_project=True)):
        try:
            actual_proof = verify_soundbank_file_proof(proof, field=f"soundbank.input_proof[{proof_index}]")
        except SoundBankContractError as exc:
            check(f"SoundBank input file proof {proof_index} is unchanged after execution", False, exc.as_dict())
        else:
            check(
                f"SoundBank input file proof {proof_index} is unchanged after execution",
                True,
                {"expected": dict(proof), "actual": actual_proof},
            )
    if source_operation == "soundbank.generate":
        operation_soundbank_generation.verify_diagnostics(payload, check=check)

    after_snapshots: list[dict[str, Any]] = []
    for index, before in enumerate(before_snapshots):
        root = before.get("root")
        io_root = before.get("io_root")
        if not isinstance(root, str) or not isinstance(io_root, str):
            raise OperationContractError("INVALID_PREVIEW", "SoundBank artifact snapshot lacks root/io_root.")
        try:
            after = capture_artifact_tree(root, io_root=io_root)
        except SoundBankContractError as exc:
            check(f"SoundBank artifact tree {index} can be captured after execution", False, exc.as_dict())
            after_snapshots.append(
                {
                    "root": root,
                    "resolved_root": before.get("resolved_root", root),
                    "io_root": io_root,
                    "files": [],
                    "capture_error": exc.as_dict(),
                }
            )
            continue
        after_snapshots.append(after)
        try:
            delta = compare_artifact_trees(before, after, require_expected_change=False)
        except SoundBankContractError as exc:
            check(f"SoundBank artifact tree {index} delta is valid", False, exc.as_dict())
        else:
            check(
                f"SoundBank artifact tree {index} changed or remained structurally valid",
                bool(delta.get("verified")),
                delta,
            )
    check(
        "every reviewed SoundBank artifact root was captured after execution",
        len(after_snapshots) == len(before_snapshots)
        and all("capture_error" not in item for item in after_snapshots),
        {
            "expected": len(before_snapshots),
            "actual": len(after_snapshots),
            "capture_errors": [item.get("capture_error") for item in after_snapshots if "capture_error" in item],
        },
    )

    if source_operation == "soundbank.generate" and not closed_plan.get("oracle", {}).get("business_state_requires_artifacts"):
        success_status = "result_schema_checked"
        verification_strength = "result_schema_and_diagnostics_only"
        business_state_verified = False
        check("generation has a result-only boundary without verified artifact or bank-data delivery", True,
            {"boundary": closed_plan.get("oracle", {}).get("verification_boundary")})
    elif source_operation == "soundbank.generate":
        operation_soundbank_generation.verify_artifacts(
            closed_plan=closed_plan, before_snapshots=before_snapshots,
            after_snapshots=after_snapshots, check=check,
        )
    else:
        operation_soundbank_external.verify_outputs(
            closed_plan=closed_plan, before_snapshots=before_snapshots,
            after_snapshots=after_snapshots, check=check,
        )

    return _verification(
        operation,
        assertions,
        readbacks,
        success_status=success_status,
        verification_strength=verification_strength,
        business_state_verified=business_state_verified,
        verification_scope=plan.get("verification_scope") if plan.get("source_copy_live_fields") is True else None,
    )
