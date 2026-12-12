"""Bind a compound Undo plan and journal its same-connection completion or cancellation."""

from __future__ import annotations

import json
from typing import Any, Mapping

from . import gateway_copy, gateway_dispatch
from .builders.common import SemanticValidationError
from .builders.schema import validate_semantic_payload, validate_semantic_result
from .capabilities import CapabilityCatalog
from .dispatcher import WwiseDispatcher
from .gateway_errors import require_mapping
from .gateway_response import dispatch_call_summary
from .gateway_transaction_context import ExecutionPlan, LeasedTransaction
from .gateway_transaction_evidence import (
    execution_success_persistence_failure_payload,
    transaction_cleanup_payload,
)
from .gateway_transaction_policy import require_transaction_execution_authorization
from .gateway_transaction_stages import dispatch_owned_result_stages
from .gateway_transport import GatewayConnection
from .operation_registry import OperationContractError, build_undo_group_execution_plan


UNDO_GROUP_CANCEL_RESERVE_MIN_SECONDS = 2.0
UNDO_GROUP_CANCEL_RESERVE_MAX_SECONDS = 10.0
UNDO_GROUP_CANCEL_RESERVE_RATIO = 0.20
# Keep the authoritative pretty-printed phase document well below the public
# 1 MiB gateway envelope.  The remaining space is reserved for the transaction
# identity, project/role guard summaries, cleanup projection, and JSON framing.
UNDO_GROUP_MAX_ACCUMULATED_RESULT_BYTES = 256 * 1024


def execute_undo_group(tx: LeasedTransaction, plan: ExecutionPlan) -> dict[str, Any]:
    request_arguments = plan.request_payload.get("arguments")
    if not isinstance(request_arguments, Mapping):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Immutable waapi.undoGroup request lacks its arguments object.",
        )
    request_plan = build_undo_group_execution_plan(
        tx.detected_version,
        request_arguments,
    )
    stored_pre_state = tx.prepared.get("pre_state")
    stored_plan = (
        stored_pre_state.get("execution_plan")
        if isinstance(stored_pre_state, Mapping)
        else None
    )
    if not isinstance(stored_plan, Mapping):
        raise OperationContractError(
            "PREVIEW_DISPATCH_MISMATCH",
            "Immutable waapi.undoGroup execution plan is missing.",
        )
    stored_calls = stored_plan.get("calls")
    request_calls = request_plan.get("calls")
    binding_keys = (
        "child_operation", "child_request", "child_schema_digest", "api",
        "timeout_seconds", "result_limit_bytes",
    )
    plan_bound = (
        isinstance(stored_calls, list)
        and isinstance(request_calls, list)
        and len(stored_calls) == len(request_calls)
        and stored_plan.get("begin") == request_plan.get("begin")
        and stored_plan.get("end") == request_plan.get("end")
        and stored_plan.get("cancel") == request_plan.get("cancel")
        and all(
            isinstance(stored, Mapping)
            and all(stored.get(key) == requested.get(key) for key in binding_keys)
            for stored, requested in zip(stored_calls, request_calls, strict=True)
        )
    )
    if not plan_bound:
        raise OperationContractError(
            "PREVIEW_DISPATCH_MISMATCH",
            "Immutable waapi.undoGroup execution plan no longer matches its request.",
        )
    execution_plan = stored_plan
    role_validation_output = undo_group_role_validation_summary(plan.role_validation)
    require_transaction_execution_authorization(
        record=tx.record,
        events=plan.authorization_events,
        env=tx.env,
        read_only_transaction=False,
    )
    tx.store.begin_execution(
        tx.transaction_id,
        expected_authorization=tx.record.state,
    )
    try:
        compound = dispatch_undo_group_execution_plan(
            tx.dispatcher,
            connection=tx.connection,
            version=tx.detected_version,
            execution_plan=execution_plan,
        )
    except Exception as exc:  # noqa: BLE001 - begin may already have reached Wwise
        indeterminate = tx.store.mark_execution_indeterminate(
            tx.transaction_id,
            details={
                "reason": "exception during same-connection Undo Group execution",
                "error_type": type(exc).__name__,
                "message": str(exc),
                "automatic_retry": False,
            },
        )
        return {
            "ok": False,
            "status": "indeterminate",
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": indeterminate.state.value,
            "message": str(exc),
            "same_connection": True,
            "cleanup": transaction_cleanup_payload(tx.prepared, phase="indeterminate"),
            "automatic_retry": False,
        }
    if compound["status"] == "execution_cancelled":
        cancelled = tx.store.mark_execution_cancelled(
            tx.transaction_id,
            details={"compound_execution": compound, "automatic_retry": False},
        )
        return {
            "ok": False,
            "status": "execution_cancelled",
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": cancelled.state.value,
            "artifact_hash": tx.preview.artifact_hash,
            "compound_execution": compound,
            "role_validation": role_validation_output,
            "guard_validation": plan.guard_validation,
            "project_call": plan.project_call,
            "executed": True,
            "cancelled": True,
            "rollback_verified": compound.get("rollback_verified") is True,
            "rollback_verification_scope": "sealed_child_preflight_readbacks_only",
            "verified": False,
            "cleanup": transaction_cleanup_payload(tx.prepared, phase="execution_cancelled"),
            "automatic_retry": False,
        }
    if compound["status"] == "indeterminate":
        indeterminate = tx.store.mark_execution_indeterminate(
            tx.transaction_id,
            details={"compound_execution": compound, "automatic_retry": False},
        )
        return {
            "ok": False,
            "status": "indeterminate",
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": indeterminate.state.value,
            "artifact_hash": tx.preview.artifact_hash,
            "compound_execution": compound,
            "role_validation": role_validation_output,
            "guard_validation": plan.guard_validation,
            "project_call": plan.project_call,
            "executed": True,
            "verified": False,
            "cleanup": transaction_cleanup_payload(tx.prepared, phase="indeterminate"),
            "automatic_retry": False,
        }
    result = require_mapping(compound.get("dispatch_result"), "Undo Group dispatch result")
    compound_summary = {
        "status": compound["status"],
        "same_connection": compound["same_connection"],
        "automatic_retry": compound["automatic_retry"],
        "phase_count": len(
            require_mapping(result.get("result"), "Undo Group result").get("phases", ())
        ),
        "authoritative_phases": "dispatch_result.result.phases",
    }
    try:
        executed = tx.store.mark_executed_unverified(
            tx.transaction_id,
            details={"dispatch_result": result, "automatic_retry": False},
        )
    except Exception as exc:  # noqa: BLE001 - same-session success must not become replayable
        persistence_payload = execution_success_persistence_failure_payload(
            tx.common,
            store=tx.store,
            transaction_id=tx.transaction_id,
            artifact_hash=tx.preview.artifact_hash,
            prepared=tx.prepared,
            dispatch_result=result,
            exc=exc,
        )
        persistence_payload.update(
            {
                "compound_execution": compound_summary,
                "role_validation": role_validation_output,
                "guard_validation": plan.guard_validation,
                "project_call": plan.project_call,
                "same_connection": True,
            }
        )
        return persistence_payload
    return {
        "ok": True,
        "status": "executed_unverified",
        **tx.common,
        "transaction_id": tx.transaction_id,
        "state": executed.state.value,
        "artifact_hash": tx.preview.artifact_hash,
        "dispatch_result": result,
        "compound_execution": compound_summary,
        "role_validation": role_validation_output,
        "guard_validation": plan.guard_validation,
        "project_call": plan.project_call,
        "executed": True,
        "verified": False,
        "same_connection": True,
        "cleanup": transaction_cleanup_payload(
            tx.prepared,
            phase="executed",
            execution_result=result,
        ),
        "automatic_retry": False,
        "next_command": gateway_copy.transaction_next_command(
            "verify",
            ["verify", tx.transaction_id],
            state_dir=tx.args.state_dir,
        ),
    }


def dispatch_undo_group_execution_plan(
    dispatcher: WwiseDispatcher,
    *,
    connection: GatewayConnection,
    version: str,
    execution_plan: Mapping[str, Any],
) -> dict[str, Any]:
    """Execute one reviewed Undo Group plan on the existing dispatcher/client.

    No phase is retried.  Only an inner-call failure attempts ``cancelGroup``;
    uncertainty in begin/end/cancel is terminal because replay could duplicate a
    mutation or close a different session-scoped group.
    """

    if execution_plan.get("kind") != "same_connection_undo_group":
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Undo Group execution plan kind is missing or unsupported.",
        )
    if execution_plan.get("version") != version:
        raise OperationContractError(
            "VERSION_MISMATCH",
            "Undo Group execution plan version does not match live Wwise.",
        )
    begin = require_mapping(execution_plan.get("begin"), "Undo Group begin phase")
    inner_calls = execution_plan.get("calls")
    end = require_mapping(execution_plan.get("end"), "Undo Group end phase")
    cancel = require_mapping(execution_plan.get("cancel"), "Undo Group cancel phase")
    if not isinstance(inner_calls, list):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Undo Group execution plan calls must be a JSON array.",
        )

    phases: list[dict[str, Any]] = []

    def run_phase(
        phase_name: str,
        phase: Mapping[str, Any],
        *,
        index: int | None = None,
        reserve_cancel_budget: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        uri_value = phase.get("uri", phase.get("api"))
        args_value = phase.get("args", {})
        options_value = phase.get("options", {})
        if (
            not isinstance(uri_value, str)
            or not isinstance(args_value, Mapping)
            or not isinstance(options_value, Mapping)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"Undo Group {phase_name} phase is malformed.",
            )
        validate_semantic_payload(
            uri_value,
            args_value,
            options_value,
            version=version,
        )
        capability = CapabilityCatalog().describe(version, uri_value)
        sealed_timeout = phase.get("timeout_seconds")
        sealed_result_limit = phase.get("result_limit_bytes")
        current_timeout = float(capability.execution_contract["timeout_seconds"])
        current_result_limit = int(
            capability.execution_contract["result_limit_bytes"]
        )
        if (
            not isinstance(sealed_timeout, (int, float))
            or isinstance(sealed_timeout, bool)
            or float(sealed_timeout) != current_timeout
            or not isinstance(sealed_result_limit, int)
            or isinstance(sealed_result_limit, bool)
            or sealed_result_limit != current_result_limit
        ):
            raise OperationContractError(
                "PREVIEW_DISPATCH_MISMATCH",
                "Undo Group child execution limits no longer match the sealed contract.",
                details={"index": index, "uri": uri_value},
            )
        remaining = connection.deadline.require_remaining(
            f"Undo Group {phase_name} {uri_value}"
        )
        cancel_reserve = 0.0
        if reserve_cancel_budget:
            cancel_reserve = min(
                UNDO_GROUP_CANCEL_RESERVE_MAX_SECONDS,
                max(
                    UNDO_GROUP_CANCEL_RESERVE_MIN_SECONDS,
                    remaining * UNDO_GROUP_CANCEL_RESERVE_RATIO,
                ),
            )
        operation_timeout = min(
            float(sealed_timeout),
            max(0.001, remaining - cancel_reserve),
        )
        prepared_child = phase.get("prepared_operation", {})
        if prepared_child.get("pre_state", {}).get("owned_result_stages"):
            from wwise_waapi.object_graph_paths import compound_rename_edits
            context = {'edits': compound_rename_edits(inner_calls[:index])} if index is not None else None
            result = dispatch_owned_result_stages(dispatcher, connection=connection, version=version,
                prepared=prepared_child, operation_timeout=operation_timeout, context=context, cancel_reserve_seconds=cancel_reserve)
        else:
            result = gateway_dispatch.dispatch(
                dispatcher,
                uri_value,
                connection=connection,
                version=version,
                args=args_value,
                options=options_value,
                allow_destructive=True,
                operation_timeout=operation_timeout,
                result_limit_bytes=(
                    int(sealed_result_limit)
                ),
            )
        row: dict[str, Any] = {
            "phase": phase_name,
            "uri": uri_value,
            "dispatch_result": result,
            "operation_timeout_seconds": operation_timeout,
            "cancel_reserve_seconds": cancel_reserve,
        }
        if index is not None:
            row["index"] = index
        try:
            accumulated_size = len(
                json.dumps(
                    [*phases, row],
                    ensure_ascii=False,
                    indent=2,
                    allow_nan=False,
                ).encode("utf-8")
            )
        except (TypeError, ValueError):
            accumulated_size = UNDO_GROUP_MAX_ACCUMULATED_RESULT_BYTES + 1
        if accumulated_size > UNDO_GROUP_MAX_ACCUMULATED_RESULT_BYTES:
            row["dispatch_result"] = dispatch_call_summary(result)
            row["failure"] = {
                "kind": "compound_result_limit_exceeded",
                "limit_bytes": UNDO_GROUP_MAX_ACCUMULATED_RESULT_BYTES,
                "observed_at_least_bytes": accumulated_size,
            }
            phases.append(row)
            return row, False
        if result.get("ok") is not True:
            row["failure"] = {
                "kind": "dispatch_failed",
                "error_code": result.get("error_code"),
                "message": result.get("message"),
            }
            phases.append(row)
            return row, False
        try:
            validate_semantic_result(
                uri_value,
                result.get("result"),
                version=version,
            )
        except SemanticValidationError as exc:
            row["failure"] = {
                "kind": "result_schema_mismatch",
                "validation": exc.as_dict(),
            }
            phases.append(row)
            return row, False
        # The immutable request plan already records request validation, and
        # verification re-validates every recorded dispatch result.  Avoid
        # copying both validation documents into the live phase envelope.
        phases.append(row)
        return row, True

    def best_effort_cancel() -> tuple[Mapping[str, Any], bool]:
        try:
            return run_phase("cancel", cancel)
        except Exception as exc:  # noqa: BLE001 - evidence only; caller remains indeterminate
            return (
                {
                    "phase": "cancel",
                    "failure": {
                        "kind": "cancel_exception",
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    },
                },
                False,
            )

    def cancellation_observation() -> dict[str, Any]:
        from wwise_waapi.compound_undo_observation import observe_cancelled_child_state
        from wwise_waapi.execution_contracts import ExecutionContractRegistry

        def observe(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
            contract = ExecutionContractRegistry().describe(version, uri)
            if contract.effect != "read":
                raise ValueError("Sealed cancellation observation is not a catalog-proven read")
            result = gateway_dispatch.dispatch(dispatcher, uri, connection=connection, version=version,
                              args=args, options=options, allow_destructive=False,
                              operation_timeout=min(contract.timeout_seconds, connection.deadline.require_remaining("compound cancellation readback")),
                              result_limit_bytes=contract.result_limit_bytes)
            summary = dispatch_call_summary(result)
            if result.get("ok") is not True:
                return {"call": summary, "error": "Cancellation readback failed: " + str(result.get("error_code"))}
            try:
                validate_semantic_result(uri, result.get("result"), version=version)
            except SemanticValidationError as exc:
                return {"call": summary, "error": str(exc)}
            return {"result": result["result"], "call": summary}
        return observe_cancelled_child_state(inner_calls, observe_read=observe)

    try:
        begin_row, begin_ok = run_phase("begin", begin, reserve_cancel_budget=True)
    except Exception as exc:  # noqa: BLE001 - begin may have reached Wwise
        cancel_row, cancel_ok = best_effort_cancel()
        return {
            "status": "indeterminate",
            "same_connection": True,
            "automatic_retry": False,
            "reason": "beginGroup raised and is not safely replayable",
            "failed_phase": {
                "phase": "begin",
                "failure": {
                    "kind": "begin_exception",
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                },
            },
            "cancel_phase": cancel_row,
            "cancel_succeeded": cancel_ok,
            "phases": phases,
        }
    if not begin_ok:
        cancel_row, cancel_ok = best_effort_cancel()
        return {
            "status": "indeterminate",
            "same_connection": True,
            "automatic_retry": False,
            "reason": "beginGroup outcome is not safely replayable",
            "failed_phase": begin_row,
            "cancel_phase": cancel_row,
            "cancel_succeeded": cancel_ok,
            "phases": phases,
        }

    for index, inner in enumerate(inner_calls):
        if not isinstance(inner, Mapping):
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"Undo Group inner call {index} is malformed.",
            )
        try:
            inner_row, inner_ok = run_phase(
                "inner",
                inner,
                index=index,
                reserve_cancel_budget=True,
            )
        except Exception as exc:  # noqa: BLE001 - inner mutation outcome is uncertain
            cancel_row, cancel_ok = best_effort_cancel()
            observation = cancellation_observation() if cancel_ok else None
            return {
                "status": "indeterminate",
                "same_connection": True,
                "automatic_retry": False,
                "reason": "an inner Undo Group mutation raised and is not safely replayable",
                "failed_phase": {
                    "phase": "inner",
                    "index": index,
                    "failure": {
                        "kind": "inner_exception",
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    },
                },
                "cancel_phase": cancel_row,
                "cancel_succeeded": cancel_ok,
                "phases": phases,
                **({"cancellation_observation": observation,
                    "rollback_verified": cancel.get("args", {}).get("undo") is True and observation["pre_state_restored"]}
                   if observation is not None else {}),
            }
        if inner_ok:
            continue
        cancel_row, cancel_ok = best_effort_cancel()
        if not cancel_ok:
            return {
                "status": "indeterminate",
                "same_connection": True,
                "automatic_retry": False,
                "reason": "cancelGroup outcome is uncertain after an inner-call failure",
                "failed_phase": inner_row,
                "cancel_phase": cancel_row,
                "phases": phases,
            }
        observation = cancellation_observation()
        return {
            "status": ("indeterminate" if inner_row.get("dispatch_result", {}).get("error_code") == "OWNED_RESULT_STAGE_INDETERMINATE" else "execution_cancelled"),
            "same_connection": True,
            "automatic_retry": False,
            "failed_phase": inner_row,
            "cancel_phase": cancel_row,
            "phases": phases,
            "rollback_verified": cancel.get("args", {}).get("undo") is True and observation["pre_state_restored"],
            "cancellation_observation": observation,
            "message": "The group cancellation was acknowledged; scoped pre-state restoration is reported separately.",
        }

    try:
        end_row, end_ok = run_phase("end", end, reserve_cancel_budget=True)
    except Exception as exc:  # noqa: BLE001 - best-effort cancel cannot make end certain
        cancel_row, cancel_ok = best_effort_cancel()
        return {
            "status": "indeterminate",
            "same_connection": True,
            "automatic_retry": False,
            "reason": "endGroup raised and is not safely replayable",
            "failed_phase": {
                "phase": "end",
                "failure": {
                    "kind": "end_exception",
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                },
            },
            "cancel_phase": cancel_row,
            "cancel_succeeded": cancel_ok,
            "phases": phases,
        }
    if not end_ok:
        cancel_row, cancel_ok = best_effort_cancel()
        return {
            "status": "indeterminate",
            "same_connection": True,
            "automatic_retry": False,
            "reason": "endGroup outcome is not safely replayable",
            "failed_phase": end_row,
            "cancel_phase": cancel_row,
            "cancel_succeeded": cancel_ok,
            "phases": phases,
        }
    dispatch_result = {
        "ok": True,
        "api": "waapi.undoGroup",
        "version": version,
        "result": {"same_connection": True, "phases": phases},
        "error_code": None,
        "message": "ok",
    }
    return {
        "status": "completed",
        "same_connection": True,
        "automatic_retry": False,
        "dispatch_result": dispatch_result,
    }


def undo_group_role_validation_summary(
    role_validation: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the successful Undo guard facts without duplicating its plan."""

    raw_assertions = role_validation.get("assertions")
    assertions = raw_assertions if isinstance(raw_assertions, list) else []
    return {
        "contract": role_validation.get("contract"),
        "operation": role_validation.get("operation"),
        "ok": role_validation.get("ok") is True,
        "status": role_validation.get("status"),
        "assertions": [
            {
                "name": assertion.get("name"),
                "passed": assertion.get("passed") is True,
            }
            for assertion in assertions
            if isinstance(assertion, Mapping)
        ],
        "readbacks": [],
        "evidence_location": "immutable transaction preview artifact",
    }
