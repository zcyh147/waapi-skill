"""One durable transition and continuation for new and resumed Change Previews."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from . import gateway_copy
from .authorization import AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION, AUTHORIZATION_MODE_POLICY
from .draft_authorization import PreviewAuthorization
from .gateway_errors import GatewayResultShapeError, require_mapping
from .gateway_response import dispatch_call_summary
from .gateway_transaction_evidence import transaction_agent_result, transaction_cleanup_payload
from .gateway_transaction_policy import POLICY_AUTHORIZATION_AUTHORITY
from .gateway_transaction_review import transaction_show_summary
from .transactions import TransactionRecord, TransactionState, TransactionStore


def advance_preview(
    store: TransactionStore, transaction_id: str, desired_state: TransactionState,
) -> TransactionRecord:
    """Advance a newly created or still-draft Preview exactly once."""
    if desired_state is TransactionState.POLICY_AUTHORIZED:
        return store.authorize_by_policy(
            transaction_id,
            policy="allow_changes",
            authority=POLICY_AUTHORIZATION_AUTHORITY,
        )
    return store.submit_for_confirmation(transaction_id)


def preview_continuation(
    transaction_id: str, *, desired_state: TransactionState, decision: PreviewAuthorization,
    policy: str, continuation_state_dir: str | Path | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Describe durable authority and its next command only after the transition."""
    if desired_state is TransactionState.POLICY_AUTHORIZED:
        authorization = {
            "mode": AUTHORIZATION_MODE_POLICY,
            "policy": "allow_changes",
            "authority": POLICY_AUTHORIZATION_AUTHORITY,
            "explicit_confirmation": False,
            "notice_required": True,
        }
        next_command = gateway_copy.transaction_next_command(
            "execute",
            ["execute", transaction_id],
            state_dir=continuation_state_dir,
        )
    else:
        authorization = {
            "mode": AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,
            "policy": policy,
            "explicit_confirmation": False,
            "notice_required": True,
            "requires_later_user_message": True,
        }
        if decision.confirmation_only and not decision.read:
            authorization["reason"] = "dangerous_host_control_requires_confirmation"
        next_command = gateway_copy.transaction_next_command(
            "transaction-show",
            ["transaction-show", transaction_id, "--summary-only"],
            state_dir=continuation_state_dir,
            requires_later_user_message=True,
        )
    return authorization, next_command


def preview_receipt(
    *, store: TransactionStore, record: TransactionRecord, artifact: Mapping[str, Any],
    decision: PreviewAuthorization, policy: str, apply: bool,
    continuation_state_dir: str | Path | None, common: Mapping[str, Any],
    project_call: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Project the same durable state and bounded review for new and resumed Previews."""
    transaction_id = record.transaction_id
    prepared = require_mapping(artifact.get("prepared_operation"), "prepared operation")
    authorization, next_command = preview_continuation(
        transaction_id, desired_state=record.state, decision=decision,
        policy=policy, continuation_state_dir=continuation_state_dir,
    )
    cleanup = transaction_cleanup_payload(prepared, phase="preview")
    try:
        review = transaction_show_summary(
            artifact,
            store.read_events(transaction_id),
            state_dir=store.state_dir,
        )
    except GatewayResultShapeError as exc:
        exc.details.update(
            {
                "transaction_id": transaction_id,
                "state": record.state.value,
                "artifact_hash": record.artifact_hash,
            }
        )
        raise
    project_call_summary = (
        dispatch_call_summary(project_call)
        if isinstance(project_call, Mapping)
        else None
    )
    agent_result = transaction_agent_result(
        request=require_mapping(artifact.get("request"), "transaction request"),
        transaction_id=transaction_id,
        artifact_hash=record.artifact_hash,
        state=record.state.value,
        executed=False,
        authorization=authorization,
        cleanup=cleanup,
        next_command=next_command,
    )
    return {
        "ok": True,
        "status": record.state.value,
        **common,
        "transaction_id": transaction_id,
        "state": record.state.value,
        "artifact_hash": record.artifact_hash,
        **review,
        "project_call": project_call_summary,
        "executed": False,
        "verified": False,
        "change_requested": apply,
        "authorization": authorization,
        "cleanup": cleanup,
        "next_command": next_command,
        "agent_result": agent_result,
    }
