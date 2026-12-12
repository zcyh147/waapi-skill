"""Record execution-bound lifetimes and completed write evidence before replying."""

from __future__ import annotations

from typing import Any

from . import gateway_copy
from .gateway_business_context import (
    _runtime_game_object_context_from_live,
    _runtime_transport_context_from_live,
)
from .gateway_transaction_claim import ExecutionClaim
from .gateway_transaction_context import CheckedCall, ExecutionPlan, LeasedTransaction
from .gateway_transaction_evidence import (
    execution_success_persistence_failure_payload,
    transaction_cleanup_payload,
)
from .gateway_transaction_paths import WireDispatch
from .gateway_transaction_projection import project_successful_transaction_execute_payload
from .gateway_transaction_soundengine import SoundEngineBindings
from .gateway_transaction_transport import TransportBinding
from .runtime_game_object_handles import RuntimeGameObjectHandleError, RuntimeGameObjectHandleStore
from .runtime_inspection_business_contracts import TRANSPORT_CREATE_URI
from .runtime_playing_handles import RuntimePlayingHandleError
from .runtime_transport_handles import RuntimeTransportHandleError, RuntimeTransportHandleStore
from .soundengine_business_contracts import REGISTER_GAME_OBJECT_URI


def record_execution(
    tx: LeasedTransaction, plan: ExecutionPlan, call: CheckedCall,
    transport: TransportBinding, sound: SoundEngineBindings, wire: WireDispatch,
    claim: ExecutionClaim, result: dict[str, Any],
) -> dict[str, Any]:
    soundengine_registration_epoch = None
    if plan.call_uri == REGISTER_GAME_OBJECT_URI:
        try:
            soundengine_registration_epoch = RuntimeGameObjectHandleStore(tx.store.state_dir).registration_epoch(
                context=_runtime_game_object_context_from_live(
                    endpoint=tx.common["endpoint"], project=plan.project,
                    detected_version=tx.detected_version, live_info=tx.live_info,
                ), create=True,
            )
        except (RuntimeGameObjectHandleError, OSError, ValueError) as exc:
            failed = tx.store.mark_execution_indeterminate(tx.transaction_id, details={
                "phase": "soundengine_registration_epoch_after_native_dispatch",
                "dispatch_result": result, "automatic_retry": False, "message": str(exc),
            })
            return {
                "ok": False, "status": "game_object_handle_persistence_failed", **tx.common,
                "transaction_id": tx.transaction_id, "state": failed.state.value,
                "error_code": getattr(exc, "error_code", "GAME_OBJECT_HANDLE_PERSISTENCE_FAILED"),
                "message": str(exc), "dispatch_result": result,
                "executed": True, "verified": False, "automatic_retry": False,
                "cleanup": transaction_cleanup_payload(tx.prepared, phase="indeterminate", execution_result=result),
            }
    if claim.transport_authority_revocation is not None:
        result["transport_authority_revocation"] = claim.transport_authority_revocation
    if plan.call_uri == TRANSPORT_CREATE_URI:
        try:
            RuntimeTransportHandleStore(tx.store.state_dir).begin_lifetime(
                transport_id=result.get("result", {}).get("transport"),
                context=_runtime_transport_context_from_live(endpoint=tx.common["endpoint"], project=plan.project,
                    detected_version=tx.detected_version, live_info=tx.live_info),
                source_transaction_id=tx.transaction_id, source_artifact_hash=tx.preview.artifact_hash)
        except (RuntimeTransportHandleError, OSError, ValueError) as exc:
            failed = tx.store.mark_execution_indeterminate(tx.transaction_id, details={
                "phase": "transport_lifetime_after_native_dispatch", "dispatch_result": result,
                "automatic_retry": False, "message": str(exc)})
            return {"ok": False, "status": "transport_handle_persistence_failed", **tx.common,
                "transaction_id": tx.transaction_id, "state": failed.state.value,
                "error_code": getattr(exc, "error_code", "TRANSPORT_HANDLE_PERSISTENCE_FAILED"), "message": str(exc),
                "dispatch_result": result, "executed": True, "verified": False, "automatic_retry": False,
                "cleanup": transaction_cleanup_payload(tx.prepared, phase="indeterminate", execution_result=result)}
    if sound.playing_lifetimes is not None:
        native_playing_id = result.get("result", {}).get("return")
        if isinstance(native_playing_id, int) and not isinstance(native_playing_id, bool) and native_playing_id > 0:
            try:
                sound.playing_lifetimes.begin_lifetime(
                    playing_id=native_playing_id,
                    event_id=call.call_args["event"], game_object_id=call.call_args.get("gameObject"),
                    context=_runtime_game_object_context_from_live(
                        endpoint=tx.common["endpoint"], project=plan.project,
                        detected_version=tx.detected_version, live_info=tx.live_info,
                    ),
                    source_transaction_id=tx.transaction_id, source_artifact_hash=tx.preview.artifact_hash,
                    capacity_checked=True,
                )
            except (RuntimePlayingHandleError, OSError, ValueError) as exc:
                failed = tx.store.mark_execution_indeterminate(tx.transaction_id, details={
                    "phase": "soundengine_playing_lifetime_after_native_dispatch",
                    "dispatch_result": result, "automatic_retry": False, "message": str(exc),
                })
                return {
                    "ok": False, "status": "playing_handle_persistence_failed", **tx.common,
                    "transaction_id": tx.transaction_id, "state": failed.state.value,
                    "error_code": getattr(exc, "error_code", "PLAYING_HANDLE_PERSISTENCE_FAILED"),
                    "message": str(exc), "dispatch_result": result,
                    "executed": True, "verified": False, "automatic_retry": False,
                    "cleanup": transaction_cleanup_payload(tx.prepared, phase="indeterminate", execution_result=result),
                }
    try:
        executed = tx.store.mark_executed_unverified(
            tx.transaction_id,
            details={
                "dispatch_result": result,
                "schema_validation": call.schema_validation.as_dict(),
                "role_validation": plan.role_validation,
                "guard_validation": plan.guard_validation,
                "project_call": plan.project_call,
                "transport_binding_validation": transport.transport_binding_validation,
                "game_object_binding_validation": sound.game_object_binding_validation,
                "playing_binding_validation": sound.playing_binding_validation,
                "game_object_collection_validation": sound.game_object_collection_validation,
                "soundengine_authority_revocation": claim.soundengine_authority_revocation,
                "soundengine_registration_epoch": soundengine_registration_epoch,
                "automatic_retry": False,
                **wire.wire_path_output,
            },
        )
    except Exception as exc:  # noqa: BLE001 - WAAPI success must survive a local journal failure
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
                "schema_validation": call.schema_validation.as_dict(),
                "role_validation": plan.role_validation,
                "guard_validation": plan.guard_validation,
                "project_call": plan.project_call,
                "transport_binding_validation": transport.transport_binding_validation,
                "game_object_binding_validation": sound.game_object_binding_validation,
                "playing_binding_validation": sound.playing_binding_validation,
                "game_object_collection_validation": sound.game_object_collection_validation,
                **wire.wire_path_output,
            }
        )
        return persistence_payload
    execute_payload = {
        "ok": True,
        "status": "executed_unverified",
        **tx.common,
        "transaction_id": tx.transaction_id,
        "state": executed.state.value,
        "artifact_hash": tx.preview.artifact_hash,
        "dispatch_result": result,
        **wire.wire_path_output,
        "schema_validation": call.schema_validation.as_dict(),
        "role_validation": plan.role_validation,
        "guard_validation": plan.guard_validation,
        "project_call": plan.project_call,
        "transport_binding_validation": transport.transport_binding_validation,
        "game_object_binding_validation": sound.game_object_binding_validation,
        "playing_binding_validation": sound.playing_binding_validation,
        "game_object_collection_validation": sound.game_object_collection_validation,
        "executed": True,
        "verified": False,
        "cleanup": transaction_cleanup_payload(
            tx.prepared,
            phase="executed",
            execution_result=result,
        ),
        "soundengine_authority_revocation": claim.soundengine_authority_revocation,
        "automatic_retry": False,
    }
    execute_payload["agent_control"] = {
        "terminal": False,
        "required_outcome_before_reply": (
            "verified_or_structured_verification_failure"
        ),
        "next": (
            "execute next_command.copy_instruction.source_field in same turn"
        ),
        "reply_before_next_command": "invalid",
    }
    execute_payload["next_command"] = gateway_copy.transaction_next_command(
        "verify",
        ["verify", tx.transaction_id],
        state_dir=tx.args.state_dir,
    )
    return project_successful_transaction_execute_payload(execute_payload)
