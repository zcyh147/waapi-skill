"""Validate source-control file scopes and inspect status under project roots."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from . import gateway_dispatch
from .builders.common import SemanticValidationError
from .builders.schema import validate_semantic_result
from .business_declaration_state import BusinessDeclarationSession
from .canonical import canonical_sha256
from .gateway_boundaries import live_capability, local_filesystem_transaction_boundary
from .gateway_business_context import _business_context_from_live
from .gateway_errors import GatewayInputError, GatewayResultShapeError, GatewayTimeoutError
from .gateway_reads import current_project
from .gateway_response import dispatch_call_summary
from .source_control_business_contracts import source_control_business_contract_data


def preflight_source_control_status(
    args: argparse.Namespace,
    version: str,
    *,
    parse_args: Callable[[list[str]], argparse.Namespace],
) -> None:
    from wwise_waapi.source_control_status_read import status_file_plan
    try:
        source_control_business_contract_data(args.api, version)
        defaults = vars(parse_args(["core-call", args.api]))
        allowed = {"api", "command", "version", "timeout", "evidence_dir", "state_dir",
                   "project_file", "originals_file", "exact_file", "io_root"}
        unexpected = [key for key, value in vars(args).items() if key not in allowed and value != defaults.get(key)]
        if unexpected:
            raise ValueError("Status read accepts only its disclosed file locators and I/O root: " + ", ".join(unexpected))
        args.source_status_plan = status_file_plan(args)
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    args.core_business_version = version


def _source_control_roots_from_project(
    project: Mapping[str, Any],
) -> dict[str, str]:
    directories = project.get("directories")
    if not isinstance(directories, Mapping):
        raise GatewayResultShapeError(
            "Live project information lacks source-control directory roots.",
            details={"reason": "directory_map_missing", "required_fields": ["directories.root", "directories.originals"],
                "actual_directories_type": type(directories).__name__, "operation_dispatched": False},
            error_code="SOURCE_CONTROL_ROOTS_UNAVAILABLE",
        )
    project_root = directories.get("root")
    originals_root = directories.get("originals")
    if not all(
        isinstance(value, str) and bool(value)
        for value in (project_root, originals_root)
    ):
        raise GatewayResultShapeError(
            "Live project information contains invalid source-control roots.",
            details={"reason": "directory_roots_invalid", "required_fields": ["directories.root", "directories.originals"],
                "invalid_fields": ["directories." + key for key, value in (("root", project_root), ("originals", originals_root))
                    if not isinstance(value, str) or not value], "operation_dispatched": False},
            error_code="SOURCE_CONTROL_ROOTS_UNAVAILABLE",
        )
    return {
        "project": str(project_root),
        "originals": str(originals_root),
    }


def dispatch_source_control_status_read(args, *, connection, detected_version, live_info, dispatcher, common):
    """Observe each exact file through one catalog-proven read-only call."""
    locality = local_filesystem_transaction_boundary(
        {"operation": "waapi.call", "version": detected_version, "arguments": {"api": args.api}},
        command=args.command, endpoint_host=connection.host, common=common,
    )
    if locality is not None:
        return locality
    from wwise_waapi.source_control_status_read import observe_status_files, MAX_STATUS_NATIVE_BYTES
    from wwise_waapi.source_control_business import materialize_source_control_business_request
    from wwise_waapi.builders.schema import validate_resolved_semantic_payload
    project, project_call = current_project(dispatcher, connection=connection, version=detected_version)
    assert project is not None
    authority = "da1-" + canonical_sha256({"operation": args.api, "plan": args.source_status_plan})[:40]
    context = _business_context_from_live(task_authority=authority, project=project,
        detected_version=detected_version, live_info=live_info)
    session = BusinessDeclarationSession.create(context).with_settings({
        "source_control_roots": _source_control_roots_from_project(project), "source_control_plan": args.source_status_plan})
    request = materialize_source_control_business_request(args.api, session)
    files = request["arguments"]["args"]["files"]
    capability = live_capability(detected_version, args.api, live_info=live_info)
    if capability.execution_contract.get("effect") != "read":
        raise GatewayInputError("Status observation requires the matching catalog read-only effect")
    def read_file(path):
        native_args = {"files": [path]}
        request_validation = validate_resolved_semantic_payload(args.api, native_args, {}, version=detected_version)
        try:
            outcome = gateway_dispatch.dispatch(dispatcher, args.api, connection=connection, version=detected_version,
                args=native_args, options={}, allow_destructive=True,
                result_limit_bytes=min(MAX_STATUS_NATIVE_BYTES, int(capability.execution_contract["result_limit_bytes"])),
                operation_timeout=float(capability.execution_contract["timeout_seconds"]))
        except GatewayTimeoutError as exc:
            # Deadline exhaustion between file calls must retain earlier observations.
            return {"ok": False, "call": {"api": args.api, "ok": False, "api_attempted": False,
                    **exc.as_dict()}, "failure": exc.as_dict()}
        if outcome.get("ok") is not True:
            return {"ok": False, "call": dispatch_call_summary(outcome), "failure": dict(outcome)}
        native = outcome.get("result")
        try:
            result_validation = validate_semantic_result(args.api, native, version=detected_version)
        except SemanticValidationError as exc:
            return {"ok": False, "call": dispatch_call_summary(outcome),
                "failure": {"native_result": native, "validation": exc.as_dict()}}
        return {"ok": True, "result": native, "call": dispatch_call_summary(outcome),
            "schema_validation": {"request": request_validation.as_dict(), "result": result_validation.as_dict()}}
    try:
        report = observe_status_files(files, version=detected_version, call=read_file)
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    return {"ok": report["complete"], "status": "ok" if report["complete"] else "partial",
            **common, "api_attempted": args.api, "complete": report["complete"],
            "project_call": dispatch_call_summary(project_call), "read_only": True,
            "mutation_dispatched": False, "provider_effects_verified": False, "agent_result": report}
