"""Bind a complete log channel and verify bounded content or a Console event."""

from __future__ import annotations

from typing import Any, Mapping

from .builders.common import SemanticValidationError
from .operation_contracts import GET_INFO_URI, OperationContractError, OperationRequest, ReadCall
from .operation_verification import VerificationResult
from .runtime_inspection_business_contracts import (
    LOG_ADD_ITEM_URI,
    LOG_CLEAR_URI,
    LOG_GET_URI,
    runtime_log_observation_support,
)


def channel_plan(common, api, args, strategy) -> dict[str, Any]:
    return {"kind": "log-channel-effect", **common, "strategy": "operation_specific_readback",
        "base_result_strategy": strategy, "channel": args.get("channel", "general"),
        **({"message": args["message"], "severity": args.get("severity", "Message")} if api == LOG_ADD_ITEM_URI else {})}


def prepare(
    *, api, request: OperationRequest, metadata, read: ReadCall, read_call: ReadCall, verification, warnings,
) -> None:
    from .runtime_log_effects import channel_snapshot
    host = read(GET_INFO_URI, {}, {})
    if type(host.get("isCommandLine")) is not bool:
        raise OperationContractError("INVALID_LOG_OBSERVATION", "Log verification requires the actual host kind.")
    try:
        before = channel_snapshot(read_call(LOG_GET_URI, {"channel": verification["channel"]}, {}), version=request.version)
    except OperationContractError:
        raise
    except (ValueError, SemanticValidationError) as exc:
        raise OperationContractError("INVALID_LOG_OBSERVATION", "Log prestate did not match its pinned native schema.") from exc
    if before["outcome"] != "complete":
        raise OperationContractError("LOG_OBSERVATION_TOO_LARGE", "Log prestate exceeds the bounded complete-channel observation policy.", details=before)
    verification["console"] = host["isCommandLine"]
    verification['native_observation_support'] = runtime_log_observation_support(host)
    if host['isCommandLine'] and verification['native_observation_support']['state'] == 'supported' and api == LOG_ADD_ITEM_URI:
        from .runtime_inspection_business_contracts import CONSOLE_LOG_ADD_OBSERVER
        verification['console_add_observer'] = dict(CONSOLE_LOG_ADD_OBSERVER)
        warnings.append('Console add subscribes before one execution, waits at most 5 seconds for an exact matching addition event (64 events, 64 KiB per event), then unsubscribes. No exclusive writer or continuing contents proof.')
    elif host['isCommandLine'] and verification['native_observation_support']['state'] != 'supported':
        warnings.append('This Console build has no established log observation support; native acknowledgment does not prove an addition or removal (WG-80630, available from2025.1.4).')
    metadata["log_channel_before"] = before
    warnings.append("Log verification compares one bounded channel observation; concurrent identical messages cannot be attributed, and continuing channel state is unverified.")


def guard(*, prepared, call_args, read_call: ReadCall, version: str) -> None:
    from .runtime_log_effects import channel_snapshot, same_channel_contents
    before = prepared.get("pre_state", {}).get("log_channel_before")
    plan = prepared.get("verification_plan", {})
    try:
        current = channel_snapshot(read_call(LOG_GET_URI, {"channel": call_args.get("channel", "general")}, {}), version=version)
    except OperationContractError:
        raise
    except (ValueError, SemanticValidationError) as exc:
        raise OperationContractError("INVALID_LOG_OBSERVATION", "Current log channel did not match its pinned native schema.") from exc
    if current["outcome"] != "complete":
        raise OperationContractError("LOG_OBSERVATION_TOO_LARGE", "Current log channel exceeds the complete observation policy.", details=current)
    if not isinstance(before, Mapping) or not same_channel_contents(before, current) or plan.get("kind") != "log-channel-effect":
        raise OperationContractError("STALE_LOG_CHANNEL", "Log channel changed after Preview; inspect and preview again before changing it.")


def verify(
    *,
    plan, pre_state, execution_result, read_call: ReadCall, assertions, readbacks, check, check_result_schema,
) -> tuple[str, str, bool]:
    success_status = "verified"
    from .runtime_log_effects import channel_snapshot, compare_channel
    uri, version = plan.get("uri"), plan.get("version")
    before = (pre_state or {}).get("log_channel_before")
    if uri not in {LOG_ADD_ITEM_URI, LOG_CLEAR_URI} or version not in {"2023.1", "2024.1", "2025.1"} or not isinstance(before, Mapping) or before.get("outcome") != "complete" or type(plan.get("console")) is not bool:
        raise OperationContractError("INVALID_PREVIEW", "Log effect verification lacks its bounded channel prestate and host.")
    business_state_verified = False
    verification_strength = "bounded_log_channel_observation"
    check_result_schema(uri, version)
    if all(item["passed"] for item in assertions) and plan['console'] and plan.get('native_observation_support', {}).get('state') == 'supported' and uri == LOG_ADD_ITEM_URI:
        from .runtime_log_observer import event_observation
        verification_strength = 'bounded_execute_time_log_event'
        try:
            observation = event_observation(execution_result, plan)
        except (ValueError, SemanticValidationError):
            check('Execute-time log event matches its pinned publish schema', False, {})
            observation = {'outcome': 'malformed_event', 'effect_observed': False}
        check('Execute-time log observer integrity and unsubscribe succeeded',
            observation['outcome'] not in {'console_event_cleanup_failed', 'malformed_event',
                'overflow', 'invalid_event_ingress', 'console_event_mismatch'},
            {'outcome': observation['outcome']})
        readbacks.append({'kind': 'log-channel-observation', **observation})
        business_state_verified = observation['effect_observed']
        if not business_state_verified:
            success_status = 'result_schema_checked'
    elif all(item["passed"] for item in assertions):
        try:
            after = channel_snapshot(read_call(LOG_GET_URI, {"channel": plan["channel"]}, {}), version=version)
        except OperationContractError:
            raise
        except (ValueError, SemanticValidationError):
            check("Log channel readback matches its pinned schema", False, {"outcome": "malformed"})
            readbacks.append({"kind": "log-channel-observation", "outcome": "malformed", "effect_observed": False})
        else:
            observation = compare_channel(plan, before, after)
            readbacks.append({"kind": "log-channel-observation", **observation, "post_channel": after})
            business_state_verified = observation["effect_observed"]
            if not business_state_verified:
                success_status = "result_schema_checked"
    return success_status, verification_strength, business_state_verified


def channel_outcome(outcome, plan) -> VerificationResult:
    observation = next((dict(row) for row in outcome.readbacks if row.get("kind") == "log-channel-observation"), {"outcome": "malformed_control_result"})
    message = ("The requested log addition was delivered in one bounded execute-time event. Exclusive writer causation, individual entry identity and continuing channel contents are unverified."
        if outcome.business_state_verified and plan['console'] and plan.get('uri') == LOG_ADD_ITEM_URI else
        "The requested log effect was observed in one bounded channel comparison. Concurrent identical writers, individual entry identity and continuing channel state are unverified."
        if outcome.business_state_verified else
        "The log effect remains unverified; inspect the bounded channel observation. Missing or indistinguishable content does not prove the call never took effect. Do not replay the executed control.")
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
        outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified,
        {"log_observation": observation, "unrelated_channels": "not requested by the compiled native call; not independently observed"})
