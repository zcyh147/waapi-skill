"""Review, confirm or reject one immutable transaction without connecting."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Mapping

from . import gateway_copy
from .gateway_config import (
    load_gateway_config,
    resolve_transaction_state_directory,
    resolve_transaction_store,
)
from .gateway_contracts import GATEWAY_RESULT_CONTRACT
from .gateway_encoding import gateway_json_document_size
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_transaction_outcomes import (
    transaction_history_view_payload,
    transaction_none_state_outcome_payload,
)
from .gateway_transaction_policy import (
    require_current_preview_authority,
    require_transaction_confirmation_policy,
    transaction_authorization,
)
from .gateway_transaction_review import transaction_show_summary
from .transaction_cleanup import project_persistent_artifact
from .transactions import CONFIRMATION_TOKEN_MATERIAL_CONTRACT, TransactionState


TRANSACTION_CONFIRMATION_BINDING_CONTRACT = (
    "waapi-skill.confirmation-binding/v1"
)


def transaction_state_payload(
    command: str,
    record: Any,
    *,
    offline: bool,
    state_dir: str | Path | None = None,
) -> dict[str, Any]:
    payload = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": record.state.value,
        "command": command,
        "offline": offline,
        "transaction_id": record.transaction_id,
        "state": record.state.value,
        "artifact_hash": record.artifact_hash,
    }
    if command == "confirm" and record.state is TransactionState.CONFIRMED:
        payload["next_command"] = gateway_copy.transaction_next_command(
            "execute",
            ["execute", record.transaction_id],
            state_dir=state_dir,
        )
    return payload


def show_transaction(
    args: argparse.Namespace, *, env: Mapping[str, str],
) -> dict[str, Any]:
    store = resolve_transaction_store(args, env=env)
    transaction_id = args.transaction_id
    snapshot = store.load_snapshot(transaction_id)
    record = snapshot.record
    preview = snapshot.preview
    events = snapshot.events
    payload = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": "ok",
        "command": "transaction-show",
        "offline": True,
        "transaction_id": transaction_id,
        "state": record.state.value,
        "artifact_hash": preview.artifact_hash,
    }
    if args.history_view is not None:
        if args.summary_only or args.none_state_outcome is not None:
            raise GatewayInputError('History detail pages cannot be combined with summary or None-state views')
        payload.update(transaction_history_view_payload(snapshot, args, envelope=payload,
            state_dir=resolve_transaction_state_directory(args, env=env)))
        # Strictly read-only: no confirmation/execute continuation fallthrough.
        return payload
    if args.none_state_outcome is not None:
        if args.summary_only:
            raise GatewayInputError('A None-state outcome detail page cannot be combined with --summary-only')
        payload.update(transaction_none_state_outcome_payload(snapshot, args, envelope=payload,
            state_dir=resolve_transaction_state_directory(args, env=env)))
        # This fixed read-only view never falls through to confirm/execute.
        if gateway_json_document_size(payload) > 32 * 1024:
            raise GatewayResultShapeError('The complete outcome page and continuation exceed their fixed output bound',
                details={'transaction_id': args.transaction_id, 'view': args.none_state_outcome,
                    'max_utf8_bytes': 32 * 1024, 'observed_utf8_bytes': gateway_json_document_size(payload)})
        return payload
    if args.outcome_artifact_hash or args.outcome_event_hash or args.outcome_page:
        raise GatewayInputError('Outcome hash/page options require --none-state-outcome or --history-view')
    if args.summary_only:
        try:
            payload.update(transaction_show_summary(preview.artifact, events,
                state_dir=resolve_transaction_state_directory(args, env=env)))
        except GatewayResultShapeError as exc:
            exc.details.update(
                {
                    "transaction_id": transaction_id,
                    "state": record.state.value,
                    "artifact_hash": preview.artifact_hash,
                }
            )
            raise
    else:
        artifact_view = project_persistent_artifact(preview.artifact)
        payload.update({"artifact": artifact_view, "events": list(events)})
    staged = preview.artifact.get("request", {}).get("arguments", {}).get("voice_source_staging")
    if staged is not None:
        from wwise_waapi.voice_source_staging import projection as stage_projection
        payload["staged_completion"] = stage_projection(staged, verified=record.state is TransactionState.VERIFIED)
    if project_persistent_artifact(preview.artifact) != preview.artifact:
        payload["artifact_projection"] = "persistent_project_guidance; artifact_hash_identifies_unchanged_stored_artifact"
    if record.state is TransactionState.AWAITING_CONFIRMATION:
        require_current_preview_authority(preview.artifact)
        confirmation_token = snapshot.confirmation_token
        if confirmation_token is None:
            raise GatewayInputError(
                "awaiting transaction snapshot did not produce a confirmation token"
            )
        # Keep the actionable continuation after the complete review
        # body.  If a large result is truncated before the immutable
        # request or event evidence is visible, the confirm argv is
        # not exposed early enough to invite an unsafe continuation.
        payload["confirmation"] = {
            "contract": TRANSACTION_CONFIRMATION_BINDING_CONTRACT,
            "token": confirmation_token,
            "binding": {
                "material_contract": CONFIRMATION_TOKEN_MATERIAL_CONTRACT,
                "transaction_id": transaction_id,
                "artifact_hash": preview.artifact_hash,
                "state": record.state.value,
                "event_sequence": record.event_sequence,
                "last_event_hash": record.last_event_hash,
            },
        }
        payload["next_command"] = gateway_copy.transaction_next_command(
            "confirm",
            [
                "confirm",
                transaction_id,
                "--confirmation-token",
                confirmation_token,
            ],
            state_dir=args.state_dir,
            requires_explicit_user_confirmation=True,
        )
    elif record.state is TransactionState.POLICY_AUTHORIZED:
        require_current_preview_authority(preview.artifact, policy_authorized=True)
        authorization = transaction_authorization(
            record=record,
            events=events,
        )
        current_policy = load_gateway_config(env).config.project_modification_policy
        payload["authorization"] = {
            **authorization,
            "current_policy": current_policy,
        }
        if current_policy == "allow_changes":
            payload["next_command"] = gateway_copy.transaction_next_command(
                "execute",
                ["execute", transaction_id],
                state_dir=args.state_dir,
            )
        else:
            payload["policy_execution_blocked"] = True
            payload["repreview_required"] = True
    return payload


def confirm_transaction(
    args: argparse.Namespace, *, env: Mapping[str, str],
) -> dict[str, Any]:
    store = resolve_transaction_store(args, env=env)
    transaction_id = args.transaction_id
    require_transaction_confirmation_policy(
        store=store,
        transaction_id=transaction_id,
        env=env,
    )
    require_current_preview_authority(store.load_preview(transaction_id).artifact)
    record = store.confirm(
        transaction_id,
        confirmation_token=args.confirmation_token,
    )
    return transaction_state_payload(
        "confirm",
        record,
        offline=True,
        state_dir=args.state_dir,
    )


def reject_transaction(
    args: argparse.Namespace, *, env: Mapping[str, str],
) -> dict[str, Any]:
    store = resolve_transaction_store(args, env=env)
    transaction_id = args.transaction_id
    record = store.reject(transaction_id, details={"reason": args.reason})
    return transaction_state_payload(
        "reject",
        record,
        offline=True,
        state_dir=args.state_dir,
    )
