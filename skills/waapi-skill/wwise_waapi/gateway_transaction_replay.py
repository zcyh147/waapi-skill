"""Reconcile a reserved Draft seal against the original immutable transaction."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from .canonical import canonical_sha256
from .gateway_errors import require_mapping
from .gateway_response import dispatch_call_summary
from .gateway_transaction_evidence import transaction_agent_result, transaction_cleanup_payload
from .gateway_transaction_policy import require_current_preview_authority
from .gateway_transaction_preview_authority import advance_preview, preview_continuation
from .gateway_transaction_review import transaction_show_summary
from .operation_drafts import OperationDraftSealReplayMismatch
from .transactions import TransactionState, TransactionStore


def _resume_reserved_transaction_preview(
    *,
    snapshot: Any,
    configuration: Mapping[str, Any],
    store: TransactionStore,
    canonical_request: Mapping[str, Any],
    project_guard: Mapping[str, Any],
    ttl_seconds: int,
    apply: bool,
    policy: str,
    common: Mapping[str, Any],
    project_call: Mapping[str, Any],
    continuation_state_dir: str | Path | None = None,
    candidate_artifact: Mapping[str, Any] | None = None,
    expected_prepared_digest: str | None = None,
    expected_runtime_guard_fingerprint: str | None = None,
    expected_artifact_hash: str | None = None,
    expected_transaction_state: str | None = None,
) -> dict[str, Any]:
    """Resume one reserved immutable Preview without allocating another id."""

    artifact = snapshot.preview.artifact
    if not isinstance(artifact, Mapping):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction Preview is not a JSON object."
        )
    if (
        artifact.get("request") != canonical_request
        or artifact.get("connection_configuration") != configuration
        or artifact.get("project_guard") != project_guard
        or _preview_artifact_ttl_seconds(artifact) != ttl_seconds
    ):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction Preview does not match the durable Draft seal."
        )
    prepared = artifact.get("prepared_operation")
    runtime_guard = artifact.get("runtime_guard")
    if not isinstance(prepared, Mapping) or not isinstance(runtime_guard, Mapping):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction is missing its checked prepared/runtime binding."
        )
    if (
        expected_prepared_digest is not None
        and canonical_sha256(prepared) != expected_prepared_digest
    ):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction prepared state differs from the checked Draft."
        )
    if (
        expected_runtime_guard_fingerprint is not None
        and runtime_guard.get("fingerprint")
        != expected_runtime_guard_fingerprint
    ):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction runtime differs from the checked Draft."
        )
    if candidate_artifact is not None and _preview_artifact_replay_core(
        artifact
    ) != _preview_artifact_replay_core(candidate_artifact):
        raise OperationDraftSealReplayMismatch(
            "Concurrent seal preparation disagreed with the immutable reserved Preview."
        )
    if (
        expected_artifact_hash is not None
        and snapshot.preview.artifact_hash != expected_artifact_hash
    ):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction artifact hash differs from the sealed Draft."
        )
    transaction_id = snapshot.record.transaction_id
    decision = require_current_preview_authority(artifact)
    desired_state = TransactionState(decision.preview_state(apply=apply, policy=policy))
    record = snapshot.record
    if (
        expected_transaction_state is not None
        and record.state.value != expected_transaction_state
    ):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction state differs from the sealed Draft.",
            details={
                "expected_state": expected_transaction_state,
                "actual_state": record.state.value,
            },
        )
    if record.state is TransactionState.DRAFT:
        record = advance_preview(store, transaction_id, desired_state)
    elif record.state is not desired_state:
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction already advanced to an incompatible state.",
            details={
                "expected_state": desired_state.value,
                "actual_state": record.state.value,
            },
        )
    authorization, next_command = preview_continuation(
        transaction_id, desired_state=desired_state, decision=decision,
        policy=policy, continuation_state_dir=continuation_state_dir,
    )
    cleanup = transaction_cleanup_payload(prepared, phase="preview")
    events = store.read_events(transaction_id)
    review = transaction_show_summary(artifact, events, state_dir=store.state_dir)
    agent_result = transaction_agent_result(
        request=require_mapping(artifact.get("request"), "transaction request"),
        transaction_id=transaction_id,
        artifact_hash=snapshot.preview.artifact_hash,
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
        "artifact_hash": snapshot.preview.artifact_hash,
        **review,
        "project_call": dispatch_call_summary(project_call),
        "executed": False,
        "verified": False,
        "change_requested": apply,
        "authorization": authorization,
        "cleanup": cleanup,
        "next_command": next_command,
        "agent_result": agent_result,
    }


def _validate_draft_transaction_snapshot(
    *,
    snapshot: Any,
    reservation: Any,
    artifact_hash: str,
    transaction_state: str,
    ttl_seconds: int,
) -> None:
    """Require the exact immutable transaction bound to one Draft reservation."""

    artifact = snapshot.preview.artifact
    if not isinstance(artifact, Mapping):
        raise OperationDraftSealReplayMismatch(
            "Operation Draft transaction Preview is not a JSON object."
        )
    prepared = artifact.get("prepared_operation")
    runtime_guard = artifact.get("runtime_guard")
    if not isinstance(prepared, Mapping) or not isinstance(runtime_guard, Mapping):
        raise OperationDraftSealReplayMismatch(
            "Draft transaction is missing its checked prepared/runtime binding."
        )
    if (
        snapshot.preview.artifact_hash != artifact_hash
        or snapshot.record.state.value != transaction_state
        or artifact.get("request") != reservation.request
        or artifact.get("project_guard") != reservation.project_guard
        or _preview_artifact_ttl_seconds(artifact) != ttl_seconds
        or canonical_sha256(prepared) != reservation.check_prepared_digest
        or runtime_guard.get("fingerprint")
        != reservation.check_runtime_guard_fingerprint
    ):
        raise OperationDraftSealReplayMismatch(
            "Immutable transaction state does not match the durable Draft binding."
        )


def _preview_artifact_ttl_seconds(artifact: Mapping[str, Any]) -> int | None:
    created_at = artifact.get("created_at")
    expires_at = artifact.get("expires_at")
    if not isinstance(created_at, str) or not isinstance(expires_at, str):
        return None
    try:
        created = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        expires = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    seconds = (expires - created).total_seconds()
    return int(seconds) if seconds.is_integer() and seconds > 0 else None


def _preview_artifact_replay_core(
    artifact: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        key: value
        for key, value in artifact.items()
        if key not in {"created_at", "expires_at"}
    }
