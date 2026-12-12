"""Revalidate the game object, its listeners and playing authority before dispatch."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .gateway_business_context import _runtime_game_object_context_from_live
from .gateway_transaction_context import CheckedCall, ExecutionPlan, LeasedTransaction
from .gateway_transaction_evidence import transaction_cleanup_payload
from .recovery import PREWRITE_GUARD_REJECTION
from .runtime_game_object_handles import RuntimeGameObjectHandleError, RuntimeGameObjectHandleStore
from .runtime_playing_handles import RuntimePlayingHandleError, RuntimePlayingHandleStore
from .soundengine_business_contracts import (
    EXECUTE_ACTION_ON_EVENT_URI,
    POST_EVENT_URI,
    POST_TRIGGER_URI,
    RESET_GAME_PARAMETER_URI,
    SEEK_ON_EVENT_URI,
    SET_AUX_SENDS_URI,
    SET_GAME_PARAMETER_URI,
    SET_MULTIPLE_POSITIONS_URI,
    SET_POSITION_URI,
    SET_SCALING_FACTOR_URI,
    SET_SWITCH_URI,
    STOP_ALL_URI,
    STOP_PLAYING_ID_URI,
    UNREGISTER_GAME_OBJECT_URI,
    soundengine_control_business_operations,
)
from .soundengine_lifecycle import soundengine_authority_snapshot


@dataclass(frozen=True)
class SoundEngineBindings:
    """Validated SoundEngine handles and playing lifetime capacity."""

    playing_lifetimes: RuntimePlayingHandleStore | None
    game_object_binding_validation: Mapping[str, Any] | None
    game_object_collection_validation: Mapping[str, Any] | None
    playing_binding_validation: Mapping[str, Any] | None


def check_soundengine(
    tx: LeasedTransaction, plan: ExecutionPlan, call: CheckedCall,
) -> SoundEngineBindings | dict[str, Any]:
    playing_lifetimes = None
    if plan.call_uri in soundengine_control_business_operations():
        try:
            current_authority = soundengine_authority_snapshot(
                tx.sealed_request, state_dir=tx.store.state_dir,
                context=_runtime_game_object_context_from_live(
                    endpoint=tx.common["endpoint"], project=plan.project,
                    detected_version=tx.detected_version, live_info=tx.live_info,
                ),
            )
            if plan.call_uri == POST_EVENT_URI:
                playing_lifetimes = RuntimePlayingHandleStore(tx.store.state_dir)
                playing_lifetimes.require_lifetime_capacity()
            if tx.prepared.get("pre_state", {}).get("soundengine_authority") != current_authority:
                raise RuntimePlayingHandleError(
                    "SOUNDENGINE_AUTHORITY_GENERATION_DRIFT",
                    "The immutable Preview does not bind the current runtime capability generation; create a new Preview.",
                )
        except (RuntimeGameObjectHandleError, RuntimePlayingHandleError) as exc:
            repreview = tx.store.require_repreview(
                tx.transaction_id, expected_authorization=tx.record.state,
                details={"error_code": exc.error_code},
            )
            return {
                "ok": False, "status": "repreview_required", **tx.common,
                "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                "transaction_id": tx.transaction_id, "state": repreview.state.value,
                "artifact_hash": tx.preview.artifact_hash, "error_code": exc.error_code,
                "message": str(exc), "executed": False, "verified": False,
                "cleanup": transaction_cleanup_payload(tx.prepared, phase="preview"),
                "automatic_retry": False,
            }
    game_object_binding_validation = None
    game_object_id = (
        call.call_args.get("gameObject")
        if plan.call_uri
        in {
            UNREGISTER_GAME_OBJECT_URI,
            POST_EVENT_URI,
            EXECUTE_ACTION_ON_EVENT_URI,
            SEEK_ON_EVENT_URI,
            SET_SWITCH_URI,
            POST_TRIGGER_URI,
            SET_GAME_PARAMETER_URI,
            RESET_GAME_PARAMETER_URI,
            STOP_ALL_URI,
            SET_POSITION_URI,
            SET_MULTIPLE_POSITIONS_URI,
            SET_SCALING_FACTOR_URI,
            SET_AUX_SENDS_URI,
        }
        else None
    )
    if (
        isinstance(game_object_id, int)
        and not isinstance(game_object_id, bool)
        and 0 <= game_object_id <= 0xFFFFFFFFFFFFFFDF
    ):
        try:
            if plan.project is None:
                raise RuntimeGameObjectHandleError(
                    "GAME_OBJECT_HANDLE_CONTEXT_DRIFT",
                    "SoundEngine execution lacks its live project identity.",
                )
            game_object_record = RuntimeGameObjectHandleStore(
                tx.store.state_dir
            ).resolve_native_id(
                game_object_id,
                context=_runtime_game_object_context_from_live(
                    endpoint=tx.common["endpoint"],
                    project=plan.project,
                    detected_version=tx.detected_version,
                    live_info=tx.live_info,
                ),
            )
            game_object_binding_validation = {
                "game_object_handle": game_object_record.handle,
                "active": True,
                "native_observability": "gateway_registration_lifecycle_only",
            }
        except RuntimeGameObjectHandleError as exc:
            repreview = tx.store.require_repreview(
                tx.transaction_id,
                expected_authorization=tx.record.state,
                details={"error_code": exc.error_code},
            )
            return {
                "ok": False,
                "status": "repreview_required",
                "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                **tx.common,
                "transaction_id": tx.transaction_id,
                "state": repreview.state.value,
                "artifact_hash": tx.preview.artifact_hash,
                "error_code": exc.error_code,
                "message": str(exc),
                "role_validation": plan.role_validation,
                "guard_validation": plan.guard_validation,
                "project_call": plan.project_call,
                "executed": False,
                "verified": False,
                "cleanup": transaction_cleanup_payload(tx.prepared, phase="preview"),
                "automatic_retry": False,
            }
    game_object_collection_validation = None
    runtime_game_object_ids: list[int] = []
    for field in ("emitter", "listener"):
        value = call.call_args.get(field)
        if (
            isinstance(value, int)
            and not isinstance(value, bool)
            and 0 <= value <= 0xFFFFFFFFFFFFFFDF
        ):
            runtime_game_object_ids.append(value)
    listeners = call.call_args.get("listeners")
    if isinstance(listeners, list):
        runtime_game_object_ids.extend(
            value
            for value in listeners
            if isinstance(value, int)
            and not isinstance(value, bool)
            and 0 <= value <= 0xFFFFFFFFFFFFFFDF
        )
    aux_send_values = call.call_args.get("auxSendValues")
    if isinstance(aux_send_values, list):
        runtime_game_object_ids.extend(
            listener_id
            for row in aux_send_values
            if isinstance(row, Mapping)
            and isinstance((listener_id := row.get("listener")), int)
            and not isinstance(listener_id, bool)
            and 0 <= listener_id <= 0xFFFFFFFFFFFFFFDF
        )
    if runtime_game_object_ids:
        try:
            if plan.project is None:
                raise RuntimeGameObjectHandleError(
                    "GAME_OBJECT_HANDLE_CONTEXT_DRIFT",
                    "SoundEngine execution lacks its live project identity.",
                )
            context = _runtime_game_object_context_from_live(
                endpoint=tx.common["endpoint"],
                project=plan.project,
                detected_version=tx.detected_version,
                live_info=tx.live_info,
            )
            resolved = [
                RuntimeGameObjectHandleStore(tx.store.state_dir).resolve_native_id(
                    native_id,
                    context=context,
                )
                for native_id in dict.fromkeys(runtime_game_object_ids)
            ]
            game_object_collection_validation = {
                "game_object_handles": [record.handle for record in resolved],
                "active": True,
                "native_observability": "gateway_registration_lifecycle_only",
            }
        except RuntimeGameObjectHandleError as exc:
            repreview = tx.store.require_repreview(
                tx.transaction_id,
                expected_authorization=tx.record.state,
                details={"error_code": exc.error_code},
            )
            return {
                "ok": False,
                "status": "repreview_required",
                "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                **tx.common,
                "transaction_id": tx.transaction_id,
                "state": repreview.state.value,
                "artifact_hash": tx.preview.artifact_hash,
                "error_code": exc.error_code,
                "message": str(exc),
                "role_validation": plan.role_validation,
                "guard_validation": plan.guard_validation,
                "project_call": plan.project_call,
                "executed": False,
                "verified": False,
                "cleanup": transaction_cleanup_payload(tx.prepared, phase="preview"),
                "automatic_retry": False,
            }
    playing_binding_validation = None
    playing_id = (
        call.call_args.get("playingId")
        if plan.call_uri in {STOP_PLAYING_ID_URI, SEEK_ON_EVENT_URI}
        else None
    )
    if (
        isinstance(playing_id, int)
        and not isinstance(playing_id, bool)
        and 1 <= playing_id <= 0xFFFFFFFF
    ):
        try:
            if plan.project is None:
                raise RuntimePlayingHandleError(
                    "PLAYING_HANDLE_CONTEXT_DRIFT",
                    "SoundEngine execution lacks its live project identity.",
                )
            playing_record = RuntimePlayingHandleStore(
                tx.store.state_dir
            ).resolve_native_id(
                playing_id,
                context=_runtime_game_object_context_from_live(
                    endpoint=tx.common["endpoint"],
                    project=plan.project,
                    detected_version=tx.detected_version,
                    live_info=tx.live_info,
                ),
            )
            playing_binding_validation = {
                "playing_handle": playing_record.handle,
                "active": True,
                "native_observability": "gateway_post_event_lifecycle_only",
            }
        except RuntimePlayingHandleError as exc:
            repreview = tx.store.require_repreview(
                tx.transaction_id,
                expected_authorization=tx.record.state,
                details={"error_code": exc.error_code},
            )
            return {
                "ok": False,
                "status": "repreview_required",
                "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                **tx.common,
                "transaction_id": tx.transaction_id,
                "state": repreview.state.value,
                "artifact_hash": tx.preview.artifact_hash,
                "error_code": exc.error_code,
                "message": str(exc),
                "role_validation": plan.role_validation,
                "guard_validation": plan.guard_validation,
                "project_call": plan.project_call,
                "executed": False,
                "verified": False,
                "cleanup": transaction_cleanup_payload(tx.prepared, phase="preview"),
                "automatic_retry": False,
            }
    return SoundEngineBindings(
        playing_lifetimes=playing_lifetimes,
        game_object_binding_validation=game_object_binding_validation,
        game_object_collection_validation=game_object_collection_validation,
        playing_binding_validation=playing_binding_validation,
    )
