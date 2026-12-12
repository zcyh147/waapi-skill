"""Preconnection, confirmation and execution authority for sealed transactions."""

from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence

from . import gateway_config
from .authoring_model_business import MODEL_OPERATIONS
from .authorization import AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION, AUTHORIZATION_MODE_POLICY
from .builders.common import SemanticValidationError
from .builders.schema import validate_semantic_payload
from .capabilities import CapabilityNotFoundError
from .draft_authorization import PreviewAuthorization, transaction_capability
from .execution_contracts import PROJECT_GUARD_INVARIANT
from .gateway_config import load_gateway_config, resolve_transaction_store
from .gateway_errors import GatewayInputError, require_mapping
from .gateway_project_guard import transaction_project_guard_spec
from .transaction_runtime import TRANSACTION_PREVIEW_CONTRACT, build_runtime_guard
from .transactions import InvalidTransition, TransactionNotFound, TransactionState, TransactionStore


def require_project_modification_policy(
    *,
    env: Mapping[str, str],
    action: str,
) -> str:
    """Re-read and return the canonical policy at each mutation boundary."""

    policy = load_gateway_config(env).config.project_modification_policy
    if policy == "read_only":
        raise GatewayInputError(
            f"project_modification_policy=read_only blocks transaction {action}"
        )
    return policy


POLICY_AUTHORIZATION_AUTHORITY = "caller_asserted_current_user_change_request"


def sealed_read_transaction_contract(
    artifact: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    """Return a current, immutable read-transaction contract or fail closed.

    A handful of reflected read functions use the transaction lane for bounded
    schema validation and result verification.  ``read_only`` must permit those
    reads without permitting a model to relabel a mutation.  Classification is
    therefore restricted to a hash-checked ``waapi.call`` artifact whose
    request, dispatch, sealed contract, and current packaged catalog all agree.
    """

    if artifact.get("contract") != TRANSACTION_PREVIEW_CONTRACT:
        return None
    request = artifact.get("request")
    prepared = artifact.get("prepared_operation")
    if not isinstance(request, Mapping) or not isinstance(prepared, Mapping):
        return None
    if request.get("operation") != "waapi.call" or prepared.get("request") != request:
        return None
    version = request.get("version")
    arguments = request.get("arguments")
    dispatch_payload = prepared.get("dispatch")
    pre_state = prepared.get("pre_state")
    if (
        not isinstance(version, str)
        or not isinstance(arguments, Mapping)
        or not isinstance(dispatch_payload, Mapping)
        or not isinstance(pre_state, Mapping)
    ):
        return None
    api = arguments.get("api")
    call_args = arguments.get("args", {})
    call_options = arguments.get("options", {})
    if (
        not isinstance(api, str)
        or not isinstance(call_args, Mapping)
        or not isinstance(call_options, Mapping)
        or dict(dispatch_payload)
        != {
            "uri": api,
            "args": dict(call_args),
            "options": dict(call_options),
        }
    ):
        return None
    sealed_contract = pre_state.get("execution_contract")
    if not isinstance(sealed_contract, Mapping):
        return None
    try:
        capability = transaction_capability(version, api)
    except (CapabilityNotFoundError, ValueError):
        return None
    current_contract = capability.execution_contract
    try:
        request_validation = validate_semantic_payload(
            api,
            call_args,
            call_options,
            version=version,
            authoring_ui_profile=api in MODEL_OPERATIONS,
        )
    except (SemanticValidationError, TypeError, ValueError):
        return None
    expected_sealed_contract = {
        **dict(current_contract),
        "request_validation": request_validation.as_dict(),
        "request_validation_strength": (
            "partial_reflected_schema"
            if request_validation.unresolved_refs
            else "complete_reflected_schema"
        ),
        "io_audit": None,
    }
    if (
        capability.preferred_route != "transaction_operation"
        or "waapi.call" not in capability.transaction_operations
        or current_contract.get("effect") != "read"
        or tuple(current_contract.get("accepted_authorization_modes", ()))
        != (AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,)
        or dict(sealed_contract) != expected_sealed_contract
    ):
        return None
    execution_policy = artifact.get("execution_policy")
    if (
        not isinstance(execution_policy, Mapping)
        or execution_policy.get("requires_authorization") is not True
        or tuple(execution_policy.get("accepted_authorization_modes", ()))
        != (AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,)
    ):
        return None
    return current_contract


def require_transaction_preconnection_policy(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> str:
    """Block read-only policy violations before opening a WAAPI connection."""

    policy = load_gateway_config(env).config.project_modification_policy
    if policy != "read_only":
        return policy
    store = resolve_transaction_store(args, env=env)
    try:
        artifact = store.load_preview(args.transaction_id).artifact
    except TransactionNotFound as exc:
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction execution"
        ) from exc
    if not isinstance(artifact, Mapping) or sealed_read_transaction_contract(artifact) is None:
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction execution"
        )
    return policy


def _verify_is_executed_project_transition(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> bool:
    """Recognize the one verify lane allowed to wait for Authoring to settle."""

    if args.command != "verify":
        return False
    try:
        store = resolve_transaction_store(args, env=env)
        if store.load(args.transaction_id).state is not TransactionState.EXECUTED_UNVERIFIED:
            return False
        artifact = store.load_preview(args.transaction_id).artifact
        request = require_mapping(artifact.get("request"), "transaction request")
        version = request.get("version")
        if not isinstance(version, str):
            return False
        mode, _target = transaction_project_guard_spec(request, version=version)
    except (GatewayInputError, TransactionNotFound, InvalidTransition, ValueError):
        return False
    return mode != PROJECT_GUARD_INVARIANT


def require_transaction_confirmation_policy(
    *,
    store: TransactionStore,
    transaction_id: str,
    env: Mapping[str, str],
) -> str:
    """Permit explicit confirmation in read-only mode only for sealed reads."""

    policy = load_gateway_config(env).config.project_modification_policy
    if policy != "read_only":
        return policy
    try:
        artifact = store.load_preview(transaction_id).artifact
    except TransactionNotFound as exc:
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction confirmation"
        ) from exc
    if not isinstance(artifact, Mapping) or sealed_read_transaction_contract(artifact) is None:
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction confirmation"
        )
    return policy


def require_current_preview_authority(
    artifact: Mapping[str, Any], *, policy_authorized: bool = False,
) -> PreviewAuthorization:
    """Never issue new authority from historical or incomplete Preview evidence."""

    decision = PreviewAuthorization.for_artifact(artifact, policy_authorized=policy_authorized)
    if artifact.get("runtime_guard") != build_runtime_guard(gateway_config.SKILL_ROOT, artifact["request"]["version"]):
        raise GatewayInputError("Packaged runtime changed. Recreate the Preview.")
    return decision


def transaction_authorization(
    *,
    record: Any,
    events: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Project the durable execution authority without conflating policy and consent."""

    if record.state is TransactionState.CONFIRMED:
        if not any(event.get("event_type") == "confirmed" for event in events):
            raise GatewayInputError(
                "confirmed transaction is missing its durable confirmation event"
            )
        return {
            "mode": AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,
            "explicit_confirmation": True,
            "notice_required": False,
        }
    if record.state is TransactionState.POLICY_AUTHORIZED:
        event = next(
            (
                candidate
                for candidate in reversed(events)
                if candidate.get("event_type") == "policy_authorized"
            ),
            None,
        )
        details = event.get("details") if isinstance(event, Mapping) else None
        if not isinstance(details, Mapping):
            raise GatewayInputError(
                "policy-authorized transaction is missing its durable authorization event"
            )
        if (
            details.get("policy") != "allow_changes"
            or details.get("authority") != POLICY_AUTHORIZATION_AUTHORITY
            or details.get("explicit_confirmation") is not False
        ):
            raise GatewayInputError(
                "policy-authorized transaction has invalid durable authorization evidence"
            )
        return {
            "mode": AUTHORIZATION_MODE_POLICY,
            "policy": "allow_changes",
            "authority": POLICY_AUTHORIZATION_AUTHORITY,
            "explicit_confirmation": False,
            "notice_required": True,
        }
    raise InvalidTransition(
        f"Transaction {record.transaction_id!r} is not authorized for execution; "
        f"current state is {record.state.value!r}."
    )


def require_transaction_execution_authorization(
    *,
    record: Any,
    events: Sequence[Mapping[str, Any]],
    env: Mapping[str, str],
    read_only_transaction: bool = False,
) -> dict[str, Any]:
    """Revalidate durable authority and the current external policy before dispatch."""

    authorization = transaction_authorization(record=record, events=events)
    current_policy = load_gateway_config(env).config.project_modification_policy
    if read_only_transaction:
        if (
            record.state is not TransactionState.CONFIRMED
            or authorization.get("mode")
            != AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION
        ):
            raise GatewayInputError(
                "Read transactions require durable explicit confirmation."
            )
        return {
            **authorization,
            "current_policy": current_policy,
            "read_only_transaction": True,
        }
    if current_policy == "read_only":
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction execution"
        )
    if (
        record.state is TransactionState.POLICY_AUTHORIZED
        and current_policy != "allow_changes"
    ):
        raise GatewayInputError(
            "A policy-authorized transaction can execute only while "
            "project_modification_policy=allow_changes; create a new preview "
            "under the current policy."
        )
    return {**authorization, "current_policy": current_policy}
