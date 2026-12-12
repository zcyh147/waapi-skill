"""Dispatch once and persist an indeterminate outcome on execution failure."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import gateway_dispatch
from .gateway_transaction_claim import ExecutionClaim
from .gateway_transaction_context import ExecutionPlan, LeasedTransaction
from .gateway_transaction_evidence import transaction_cleanup_payload
from .gateway_transaction_paths import WireDispatch
from .gateway_transaction_stages import dispatch_owned_result_stages
from .runtime_inspection_business_contracts import LOG_ADD_ITEM_URI


@dataclass(frozen=True)
class Dispatched:
    """The single successful native reply, before runtime binding and journaling."""

    result: dict[str, Any]


def dispatch_once(
    tx: LeasedTransaction, plan: ExecutionPlan, wire: WireDispatch, claim: ExecutionClaim,
) -> Dispatched | dict[str, Any]:
    try:
        if tx.prepared.get("pre_state", {}).get("owned_result_stages"):
            result = dispatch_owned_result_stages(tx.dispatcher, connection=tx.connection, version=tx.detected_version,
                prepared=tx.prepared, operation_timeout=float(plan.capability.execution_contract["timeout_seconds"]))
        elif (plan.call_uri == LOG_ADD_ITEM_URI
                and tx.prepared.get('verification_plan', {}).get('console') is True
                and tx.prepared.get('verification_plan', {}).get('native_observation_support', {}).get('state') == 'supported'):
            from wwise_waapi.runtime_log_observer import observe_console_log_add
            result = observe_console_log_add(client=tx.dispatcher.client,
                plan=tx.prepared['verification_plan'], remaining=tx.connection.deadline.remaining,
                dispatch_once=lambda: gateway_dispatch.dispatch(tx.dispatcher, plan.call_uri,
                    connection=tx.connection, version=tx.detected_version,
                    args=wire.runtime_call_args, options=wire.runtime_call_options,
                    allow_destructive=True,
                    operation_timeout=float(plan.capability.execution_contract['timeout_seconds']),
                    result_limit_bytes=int(plan.capability.execution_contract['result_limit_bytes'])))
        else:
            result = gateway_dispatch.dispatch(
                tx.dispatcher,
                plan.call_uri,
                connection=tx.connection,
                version=tx.detected_version,
                args=wire.runtime_call_args,
                options=wire.runtime_call_options,
                protected_provider_binding=claim.protected_provider_binding,
                allow_destructive=True,
                operation_timeout=float(plan.capability.execution_contract["timeout_seconds"]),
                result_limit_bytes=int(plan.capability.execution_contract["result_limit_bytes"]),
            )
    except Exception as exc:  # noqa: BLE001 - execution may already have reached Wwise
        indeterminate = tx.store.mark_execution_indeterminate(
            tx.transaction_id,
            details={
                "reason": "exception after execution_started",
                "error_type": type(exc).__name__,
                "message": str(exc),
                "soundengine_authority_revocation": claim.soundengine_authority_revocation,
                "automatic_retry": False,
                **wire.wire_path_output,
            },
        )
        return {
            "ok": False,
            "status": "indeterminate",
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": indeterminate.state.value,
            "message": str(exc),
            **wire.wire_path_output,
            "cleanup": transaction_cleanup_payload(tx.prepared, phase="indeterminate"),
            "soundengine_authority_revocation": claim.soundengine_authority_revocation,
            "automatic_retry": False,
        }
    if result.get("ok") is not True:
        indeterminate = tx.store.mark_execution_indeterminate(
            tx.transaction_id,
            details={
                "dispatch_result": result,
                "soundengine_authority_revocation": claim.soundengine_authority_revocation,
                "automatic_retry": False,
                **wire.wire_path_output,
            },
        )
        return {
            "ok": False,
            "status": "indeterminate",
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": indeterminate.state.value,
            "dispatch_result": result,
            **wire.wire_path_output,
            "role_validation": plan.role_validation,
            "guard_validation": plan.guard_validation,
            "cleanup": transaction_cleanup_payload(
                tx.prepared,
                phase="indeterminate",
                execution_result=result,
            ),
            "soundengine_authority_revocation": claim.soundengine_authority_revocation,
            "automatic_retry": False,
        }
    return Dispatched(result)
