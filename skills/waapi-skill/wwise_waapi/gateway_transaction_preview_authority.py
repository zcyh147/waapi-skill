"""One durable transition and continuation for new and resumed Change Previews."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import gateway_copy
from .authorization import AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION, AUTHORIZATION_MODE_POLICY
from .draft_authorization import PreviewAuthorization
from .gateway_transaction_policy import POLICY_AUTHORIZATION_AUTHORITY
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
