"""Finish a checked read-only Draft through its live capability and schema bounds."""

from __future__ import annotations

from . import gateway_dispatch
from .builders.schema import validate_semantic_payload, validate_semantic_result
from .gateway_boundaries import local_filesystem_transaction_boundary
from .gateway_connection import attest_draft_live_connection
from .gateway_contracts import GATEWAY_RESULT_CONTRACT
from .gateway_errors import require_mapping
from .gateway_reads import current_project, transaction_read_call
from .gateway_response import dispatch_call_summary
from .operation_registry import parse_operation_request


def dispatch_terminal_draft_read(
    args, inspected, request_payload, *, env, connection, detected_version, live_info,
    dispatcher, common, capability, schema_digest,
):
    project, _ = current_project(
        dispatcher, connection=connection, version=detected_version,
    )
    attest_draft_live_connection(
        args, env=env, live_info=live_info, project=project,
    )
    arguments = require_mapping(
        request_payload.get("arguments"),
        "typed Draft request arguments",
    )
    request_args = require_mapping(
        arguments.get("args"), "typed Draft request args"
    )
    request_options = require_mapping(
        arguments.get("options"), "typed Draft request options"
    )
    validation = validate_semantic_payload(
        inspected.operation,
        request_args,
        request_options,
        version=detected_version,
        authoring_ui_profile=live_info.get("isCommandLine") is False,
    )
    if inspected.operation == "ak.wwise.core.sourceControl.getStatus":
        # The existing Draft now terminates as a read. Retain the closed
        # request/I/O checks and fresh object-file proof it previously
        # received during transaction preparation.
        from wwise_waapi.operation_registry import prepare_operation
        status_request = parse_operation_request(request_payload, expected_version=detected_version)
        locality = local_filesystem_transaction_boundary(request_payload, command=args.command,
            endpoint_host=connection.host, common=common)
        if locality is not None:
            return locality
        prepare_operation(status_request, read_call=transaction_read_call(
            dispatcher, connection=connection, version=detected_version))
    result = gateway_dispatch.dispatch(
        dispatcher,
        inspected.operation,
        connection=connection,
        version=detected_version,
        args=request_args,
        options=request_options,
        allow_destructive=inspected.operation == "ak.wwise.core.sourceControl.getStatus",
        result_limit_bytes=int(
            capability.execution_contract["result_limit_bytes"]
        ),
        operation_timeout=float(
            capability.execution_contract["timeout_seconds"]
        ),
    )
    result_validation = (
        validate_semantic_result(
            inspected.operation,
            result.get("result"),
            version=detected_version,
            authoring_ui_profile=live_info.get("isCommandLine") is False,
        )
        if result.get("ok")
        else None
    )
    agent_result = result.get("result") if result.get("ok") else None
    payload = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        "command": args.command,
        "offline": False,
        **common,
        "api_attempted": inspected.operation,
        "typed_request": {
            "contract": "waapi-skill.typed-request/v1",
            "schema_digest": schema_digest,
        },
        "call": dispatch_call_summary(result),
        "schema_validation": {
            "request": validation.as_dict(),
            "result": (
                result_validation.as_dict()
                if result_validation is not None
                else None
            ),
        },
        "agent_result": agent_result,
    }
    return payload
