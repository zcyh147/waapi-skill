"""Publish or retire runtime capabilities only after verification is recorded."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .canonical import canonical_sha256
from .gateway_business_context import (
    _runtime_game_object_context_from_live,
    _runtime_transport_context_from_live,
)
from .gateway_errors import GatewayResultShapeError
from .gateway_transaction_context import LeasedTransaction
from .gateway_transaction_verify_guard import VerificationInputs
from .operation_registry import VerificationResult
from .runtime_game_object_handles import RuntimeGameObjectHandleError, RuntimeGameObjectHandleStore
from .runtime_inspection_business_contracts import TRANSPORT_CREATE_URI, TRANSPORT_DESTROY_URI
from .runtime_playing_handles import RuntimePlayingHandleError, RuntimePlayingHandleStore
from .runtime_transport_handles import RuntimeTransportHandleError, RuntimeTransportHandleStore
from .soundengine_business_contracts import (
    POST_EVENT_URI,
    REGISTER_GAME_OBJECT_URI,
    STOP_PLAYING_ID_URI,
    UNREGISTER_GAME_OBJECT_URI,
)
from .transactions import TransactionRecord


@dataclass(frozen=True)
class ResourceReceipt:
    """Verified result and mutable reply before appending the exact agent_result."""

    transaction_api: str | None
    transaction_arguments: Mapping[str, Any]
    final_record: TransactionRecord
    verification: VerificationResult
    payload: dict[str, Any]
    agent_result: dict[str, Any]


def publish_transport(
    tx: LeasedTransaction, inputs: VerificationInputs, receipt: ResourceReceipt,
) -> dict[str, Any] | None:
    if receipt.transaction_api in {TRANSPORT_CREATE_URI, TRANSPORT_DESTROY_URI}:
        if inputs.project is None:  # pragma: no cover - invariant project guard
            raise GatewayResultShapeError(
                "Transport verification lacks its live project identity.",
                details={"transaction_id": tx.transaction_id, "api": receipt.transaction_api,
                    "phase": "post_verification_runtime_handle_binding", "state": receipt.final_record.state.value,
                    "executed": True, "verification_recorded": True,
                    "verified": receipt.verification.business_state_verified and receipt.verification.ok,
                    "project_identity_available": False, "handle_persistence": "not_attempted",
                    "automatic_retry": False},
                error_code="INVALID_STATUS_RESULT",
            )
        transport_context = _runtime_transport_context_from_live(
            endpoint=tx.common["endpoint"],
            project=inputs.project,
            detected_version=tx.detected_version,
            live_info=tx.live_info,
        )
        handle_store = RuntimeTransportHandleStore(tx.store.state_dir)
        try:
            if receipt.transaction_api == TRANSPORT_CREATE_URI:
                execution_payload = inputs.execution_result.get("result")
                transport_id = (
                    execution_payload.get("transport")
                    if isinstance(execution_payload, Mapping)
                    else None
                )
                list_readbacks = [
                    row
                    for row in receipt.verification.readbacks
                    if row.get("uri")
                    == "ak.wwise.core.transport.getList"
                    and isinstance(row.get("result"), Mapping)
                ]
                transport_list = (
                    list_readbacks[-1]["result"].get("list")
                    if list_readbacks
                    else None
                )
                bound_rows = (
                    [
                        row
                        for row in transport_list
                        if isinstance(row, Mapping)
                        and row.get("transport") == transport_id
                    ]
                    if isinstance(transport_list, list)
                    else []
                )
                if len(bound_rows) != 1:
                    raise RuntimeTransportHandleError(
                        "TRANSPORT_HANDLE_NOT_LIVE",
                        "Verified transport cannot be bound to one exact live row.",
                        details={"match_count": len(bound_rows)},
                    )
                issued = handle_store.issue(
                    transport_id=transport_id,
                    context=transport_context,
                    source_transaction_id=tx.transaction_id,
                    source_artifact_hash=tx.preview.artifact_hash,
                    transport_row_sha256=canonical_sha256(bound_rows[0]),
                    require_current_lifetime=True,
                )
                receipt.agent_result["business_result"] = {
                    "contract": "waapi-skill.runtime-control-result/v1",
                    "transport_handle": issued.handle,
                }
            else:
                native_args = receipt.transaction_arguments.get("args")
                transport_id = (
                    native_args.get("transport")
                    if isinstance(native_args, Mapping)
                    else None
                )
                retired = handle_store.retire_native_id(
                    transport_id,
                    context=transport_context,
                )
                receipt.agent_result["business_result"] = {
                    "contract": "waapi-skill.runtime-control-result/v1",
                    "retired_transport_handle_count": len(retired) + inputs.execution_result.get("transport_authority_revocation", {}).get("retired_transport_handle_count", 0),
                }
        except (RuntimeTransportHandleError, OSError, ValueError) as exc:
            receipt.payload.update(
                {
                    "ok": False,
                    "status": "transport_handle_persistence_failed",
                    "verified": False,
                    "error_code": getattr(
                        exc,
                        "error_code",
                        "TRANSPORT_HANDLE_PERSISTENCE_FAILED",
                    ),
                    "message": str(exc),
                    "agent_result": None,
                    "automatic_retry": False,
                }
            )
            return receipt.payload
    return None


def publish_playing(
    tx: LeasedTransaction, inputs: VerificationInputs, receipt: ResourceReceipt,
) -> dict[str, Any] | None:
    if receipt.transaction_api == POST_EVENT_URI:
        if inputs.project is None:  # pragma: no cover - invariant project guard
            raise GatewayResultShapeError(
                "SoundEngine verification lacks its live project identity.",
                details={"transaction_id": tx.transaction_id, "api": receipt.transaction_api,
                    "phase": "post_verification_runtime_handle_binding", "state": receipt.final_record.state.value,
                    "executed": True, "verification_recorded": True,
                    "verified": receipt.verification.business_state_verified and receipt.verification.ok,
                    "project_identity_available": False, "handle_persistence": "not_attempted",
                    "automatic_retry": False},
                error_code="INVALID_STATUS_RESULT",
            )
        execution_payload = inputs.execution_result.get("result")
        playing_id = (
            execution_payload.get("return")
            if isinstance(execution_payload, Mapping)
            else None
        )
        native_args = receipt.transaction_arguments.get("args")
        event_id = (
            native_args.get("event")
            if isinstance(native_args, Mapping)
            else None
        )
        game_object_id = (
            native_args.get("gameObject")
            if isinstance(native_args, Mapping)
            else None
        )
        try:
            issued = RuntimePlayingHandleStore(tx.store.state_dir).issue(
                playing_id=playing_id,
                event_id=event_id,
                game_object_id=game_object_id,
                context=_runtime_game_object_context_from_live(
                    endpoint=tx.common["endpoint"],
                    project=inputs.project,
                    detected_version=tx.detected_version,
                    live_info=tx.live_info,
                ),
                source_transaction_id=tx.transaction_id,
                source_artifact_hash=tx.preview.artifact_hash,
                require_current_lifetime=True,
            )
            receipt.agent_result["business_result"] = {
                "contract": "waapi-skill.soundengine-control-result/v1",
                "playing_handle": issued.handle,
            }
        except (RuntimePlayingHandleError, OSError, ValueError) as exc:
            receipt.payload.update(
                {
                    "ok": False,
                    "status": (
                        "soundengine_playback_not_started"
                        if getattr(exc, "error_code", None)
                        == "PLAYING_HANDLE_NOT_STARTED"
                        else "playing_authority_unavailable"
                        if getattr(exc, "error_code", None) in {
                            "PLAYING_HANDLE_LIFETIME_RETIRED", "PLAYING_HANDLE_GENERATION_DRIFT",
                        }
                        else "playing_handle_persistence_failed"
                    ),
                    "error_code": getattr(
                        exc,
                        "error_code",
                        "PLAYING_HANDLE_PERSISTENCE_FAILED",
                    ),
                    "message": str(exc),
                    "agent_result": None,
                    "automatic_retry": False,
                }
            )
            return receipt.payload
    return None


def publish_game_object(
    tx: LeasedTransaction, inputs: VerificationInputs, receipt: ResourceReceipt,
) -> dict[str, Any] | None:
    if receipt.transaction_api == REGISTER_GAME_OBJECT_URI:
        if inputs.project is None:  # pragma: no cover - invariant project guard
            raise GatewayResultShapeError(
                "SoundEngine verification lacks its live project identity.",
                details={"transaction_id": tx.transaction_id, "api": receipt.transaction_api,
                    "phase": "post_verification_runtime_handle_binding", "state": receipt.final_record.state.value,
                    "executed": True, "verification_recorded": True,
                    "verified": receipt.verification.business_state_verified and receipt.verification.ok,
                    "project_identity_available": False, "handle_persistence": "not_attempted",
                    "automatic_retry": False},
                error_code="INVALID_STATUS_RESULT",
            )
        native_args = receipt.transaction_arguments.get("args")
        game_object_id = (
            native_args.get("gameObject")
            if isinstance(native_args, Mapping)
            else None
        )
        game_object_name = (
            native_args.get("name")
            if isinstance(native_args, Mapping)
            else None
        )
        try:
            registration_epoch = inputs.event_details.get("soundengine_registration_epoch") if isinstance(inputs.event_details, Mapping) else None
            if isinstance(registration_epoch, bool) or not isinstance(registration_epoch, int):
                raise RuntimeGameObjectHandleError("GAME_OBJECT_REGISTRATION_EVIDENCE_MISSING", "Registration execution lacks its immutable epoch binding.")
            issued = RuntimeGameObjectHandleStore(tx.store.state_dir).issue(
                game_object_id=game_object_id,
                game_object_name=game_object_name,
                context=_runtime_game_object_context_from_live(
                    endpoint=tx.common["endpoint"],
                    project=inputs.project,
                    detected_version=tx.detected_version,
                    live_info=tx.live_info,
                ),
                source_transaction_id=tx.transaction_id,
                source_artifact_hash=tx.preview.artifact_hash,
                expected_registration_epoch=registration_epoch,
            )
            receipt.agent_result["business_result"] = {
                "contract": "waapi-skill.soundengine-control-result/v1",
                "game_object_handle": issued.handle,
                "game_object_name": issued.game_object_name,
            }
        except (RuntimeGameObjectHandleError, OSError, ValueError) as exc:
            receipt.payload.update(
                {
                    "ok": False,
                    "status": (
                        "game_object_authority_unavailable"
                        if getattr(exc, "error_code", None) in {"GAME_OBJECT_REGISTRATION_RETIRED", "GAME_OBJECT_REGISTRATION_EVIDENCE_MISSING"}
                        else "game_object_handle_persistence_failed"
                    ),
                    "error_code": getattr(
                        exc,
                        "error_code",
                        "GAME_OBJECT_HANDLE_PERSISTENCE_FAILED",
                    ),
                    "message": str(exc),
                    "agent_result": None,
                    "automatic_retry": False,
                }
            )
            return receipt.payload
    return None


def retire_soundengine_handles(
    tx: LeasedTransaction, inputs: VerificationInputs, receipt: ResourceReceipt,
) -> dict[str, Any] | None:
    soundengine_authority_revocation = (
        inputs.event_details.get("soundengine_authority_revocation")
        if isinstance(inputs.event_details, Mapping) else None
    )
    if isinstance(soundengine_authority_revocation, Mapping):
        receipt.agent_result["business_result"] = {
            "contract": "waapi-skill.soundengine-control-result/v1",
            **soundengine_authority_revocation,
        }
    if receipt.transaction_api == UNREGISTER_GAME_OBJECT_URI and soundengine_authority_revocation is None:
        if inputs.project is None:  # pragma: no cover - invariant project guard
            raise GatewayResultShapeError(
                "SoundEngine verification lacks its live project identity.",
                details={"transaction_id": tx.transaction_id, "api": receipt.transaction_api,
                    "phase": "post_verification_runtime_handle_binding", "state": receipt.final_record.state.value,
                    "executed": True, "verification_recorded": True,
                    "verified": receipt.verification.business_state_verified and receipt.verification.ok,
                    "project_identity_available": False, "handle_persistence": "not_attempted",
                    "automatic_retry": False},
                error_code="INVALID_STATUS_RESULT",
            )
        native_args = receipt.transaction_arguments.get("args")
        game_object_id = (
            native_args.get("gameObject")
            if isinstance(native_args, Mapping)
            else None
        )
        try:
            retired = RuntimeGameObjectHandleStore(
                tx.store.state_dir
            ).retire_native_id(
                game_object_id,
                context=_runtime_game_object_context_from_live(
                    endpoint=tx.common["endpoint"],
                    project=inputs.project,
                    detected_version=tx.detected_version,
                    live_info=tx.live_info,
                ),
            )
            receipt.agent_result["business_result"] = {
                "contract": "waapi-skill.soundengine-control-result/v1",
                "retired_game_object_handle_count": len(retired),
            }
        except (RuntimeGameObjectHandleError, OSError, ValueError) as exc:
            receipt.payload.update(
                {
                    "ok": False,
                    "status": "game_object_handle_retirement_failed",
                    "error_code": getattr(
                        exc,
                        "error_code",
                        "GAME_OBJECT_HANDLE_RETIREMENT_FAILED",
                    ),
                    "message": str(exc),
                    "agent_result": None,
                    "automatic_retry": False,
                }
            )
            return receipt.payload
    if receipt.transaction_api == STOP_PLAYING_ID_URI and soundengine_authority_revocation is None:
        if inputs.project is None:  # pragma: no cover - invariant project guard
            raise GatewayResultShapeError(
                "SoundEngine verification lacks its live project identity.",
                details={"transaction_id": tx.transaction_id, "api": receipt.transaction_api,
                    "phase": "post_verification_runtime_handle_binding", "state": receipt.final_record.state.value,
                    "executed": True, "verification_recorded": True,
                    "verified": receipt.verification.business_state_verified and receipt.verification.ok,
                    "project_identity_available": False, "handle_persistence": "not_attempted",
                    "automatic_retry": False},
                error_code="INVALID_STATUS_RESULT",
            )
        native_args = receipt.transaction_arguments.get("args")
        playing_id = (
            native_args.get("playingId")
            if isinstance(native_args, Mapping)
            else None
        )
        try:
            retired = RuntimePlayingHandleStore(
                tx.store.state_dir
            ).retire_native_id(
                playing_id,
                context=_runtime_game_object_context_from_live(
                    endpoint=tx.common["endpoint"],
                    project=inputs.project,
                    detected_version=tx.detected_version,
                    live_info=tx.live_info,
                ),
            )
            receipt.agent_result["business_result"] = {
                "contract": "waapi-skill.soundengine-control-result/v1",
                "retired_playing_handle_count": len(retired),
            }
        except (RuntimePlayingHandleError, OSError, ValueError) as exc:
            receipt.payload.update(
                {
                    "ok": False,
                    "status": "playing_handle_retirement_failed",
                    "error_code": getattr(
                        exc,
                        "error_code",
                        "PLAYING_HANDLE_RETIREMENT_FAILED",
                    ),
                    "message": str(exc),
                    "agent_result": None,
                    "automatic_retry": False,
                }
            )
            return receipt.payload
    return None
