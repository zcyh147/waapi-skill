"""Execute the reviewed owned-result stages on the current connection."""

from __future__ import annotations

from . import gateway_dispatch
from .builders.schema import validate_semantic_payload, validate_semantic_result
from .gateway_response import dispatch_call_summary
from .operation_registry import OperationContractError


def dispatch_owned_result_stages(dispatcher, *, connection, version, prepared, operation_timeout, context=None, cancel_reserve_seconds=0.0):
    """Materialize Gateway-owned stages on the existing session, never retry."""
    from wwise_waapi.owned_result_stages import execute as execute_owned_stages
    from wwise_waapi.execution_contracts import ExecutionContractRegistry
    def call(uri, args, options, *, write):
        contract = ExecutionContractRegistry().describe(version, uri)
        if not write and contract.effect != "read":
            raise OperationContractError("INVALID_PREVIEW", "Owned result binding requires catalog-proven reads")
        validate_semantic_payload(uri, args, options, version=version)
        remaining = connection.deadline.require_remaining("owned result stage") - cancel_reserve_seconds
        if remaining <= 0:
            raise OperationContractError('OWNED_RESULT_STAGE_DEADLINE', 'Owned stage stopped before consuming the reserved group cancellation budget')
        result = gateway_dispatch.dispatch(dispatcher, uri, connection=connection, version=version, args=args, options=options,
            allow_destructive=write, operation_timeout=min(operation_timeout, contract.timeout_seconds, remaining),
            result_limit_bytes=contract.result_limit_bytes)
        if write:
            return result
        if result.get("ok") is not True:
            raise OperationContractError("READBACK_FAILED", "Owned result stage binding read failed", details=dispatch_call_summary(result))
        validate_semantic_result(uri, result.get("result"), version=version)
        return result["result"]
    return execute_owned_stages(prepared, write=lambda uri, args, options: call(uri, args, options, write=True),
        read=lambda uri, args, options: call(uri, args, options, write=False), context=context)
