"""Check runtime lifetimes before trusting operation readback."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .execution_contracts import PROJECT_GUARD_INVARIANT
from .gateway_business_context import (
    _runtime_game_object_context_from_live,
    _runtime_transport_context_from_live,
)
from .gateway_project_guard import gateway_history_resolver
from .gateway_transaction_context import LeasedTransaction
from .gateway_transaction_evidence import transaction_cleanup_payload, verification_deferred_payload
from .gateway_transaction_transition import strengthen_project_transition_verification
from .gateway_transaction_verify_guard import VerificationInputs
from .operation_registry import VerificationResult, verify_prepared_operation
from .runtime_game_object_handles import RuntimeGameObjectHandleError
from .runtime_inspection_business_contracts import (
    TRANSPORT_CREATE_URI,
    TRANSPORT_EXECUTE_ACTION_URI,
)
from .runtime_playing_handles import RuntimePlayingHandleError
from .runtime_transport_handles import (
    RuntimeTransportHandleError,
    RuntimeTransportHandleStore,
    runtime_transport_authority_snapshot,
)
from .soundengine_lifecycle import soundengine_authority_snapshot


@dataclass(frozen=True)
class Readback:
    """Operation verdict and any unavailable runtime authority."""

    verification: VerificationResult
    transport_lifetime_error: RuntimeTransportHandleError | None
    soundengine_observation_authority_error: RuntimeGameObjectHandleError | RuntimePlayingHandleError | None


def read_back_execution(
    tx: LeasedTransaction, inputs: VerificationInputs,
) -> Readback | dict[str, Any]:
    transport_lifetime_error = None
    soundengine_observation_authority_error = None
    try:
        if inputs.request_payload.get("arguments", {}).get("api") == TRANSPORT_CREATE_URI:
            try:
                RuntimeTransportHandleStore(tx.store.state_dir).require_current_lifetime(
                    transport_id=inputs.execution_result.get("result", {}).get("transport"),
                    context=_runtime_transport_context_from_live(endpoint=tx.common["endpoint"], project=inputs.project,
                        detected_version=tx.detected_version, live_info=tx.live_info),
                    source_transaction_id=tx.transaction_id, source_artifact_hash=tx.preview.artifact_hash)
            except RuntimeTransportHandleError as exc:
                if exc.error_code not in {"TRANSPORT_HANDLE_GENERATION_DRIFT", "TRANSPORT_HANDLE_LIFETIME_RETIRED"}:
                    raise
                transport_lifetime_error = exc
        elif (inputs.request_payload.get("arguments", {}).get("api") == TRANSPORT_EXECUTE_ACTION_URI
                and inputs.request_payload.get("arguments", {}).get("args", {}).get("transport") is not None):
            try:
                current_authority = runtime_transport_authority_snapshot(
                    inputs.request_payload, state_dir=tx.store.state_dir,
                    context=_runtime_transport_context_from_live(endpoint=tx.common["endpoint"], project=inputs.project,
                        detected_version=tx.detected_version, live_info=tx.live_info))
                if tx.prepared.get("pre_state", {}).get("transport_authority") != current_authority:
                    raise RuntimeTransportHandleError("TRANSPORT_HANDLE_GENERATION_DRIFT",
                        "The executed transport action no longer binds its original local capability generation.")
            except RuntimeTransportHandleError as exc:
                if exc.error_code not in {"TRANSPORT_HANDLE_GENERATION_DRIFT", "TRANSPORT_HANDLE_LIFETIME_RETIRED", "TRANSPORT_HANDLE_NOT_BOUND"}:
                    raise
                transport_lifetime_error = exc
        if tx.prepared.get("verification_plan", {}).get("kind") == "soundengine-state-effect":
            try:
                current_authority = soundengine_authority_snapshot(
                    inputs.request_payload, state_dir=tx.store.state_dir,
                    context=_runtime_game_object_context_from_live(endpoint=tx.common["endpoint"], project=inputs.project,
                        detected_version=tx.detected_version, live_info=tx.live_info))
                if tx.prepared.get("pre_state", {}).get("soundengine_authority") != current_authority:
                    raise RuntimeGameObjectHandleError("SOUNDENGINE_AUTHORITY_GENERATION_DRIFT",
                        "The executed state/switch scope no longer binds its original runtime capability generation.")
            except (RuntimeGameObjectHandleError, RuntimePlayingHandleError) as exc:
                soundengine_observation_authority_error = exc
        if transport_lifetime_error is not None:
            verification = VerificationResult(
                operation="waapi.call", status="verification_failed",
                assertions=({"name": "Execution-bound transport lifetime still belongs to this transaction", "passed": False,
                    "evidence": {"error_code": transport_lifetime_error.error_code, "message": str(transport_lifetime_error),
                        "native_same_id_row_is_not_lifetime_proof": True}},),
                message="The executed transport lifetime was retired or replaced; its business state is not verified.",
                verification_strength="gateway_transport_lifetime_invalidated", business_state_verified=False)
        elif soundengine_observation_authority_error is not None:
            verification = VerificationResult(
                operation="waapi.call", status="verification_failed",
                assertions=({"name": "Runtime observation retains the execution-bound game-object generation", "passed": False,
                    "evidence": {"error_code": soundengine_observation_authority_error.error_code,
                        "message": str(soundengine_observation_authority_error)}},),
                message="The original runtime scope cannot be revalidated; no later getter value certifies its effect.",
                verification_strength="soundengine_observation_authority_unavailable", business_state_verified=False)
        else:
            verification = verify_prepared_operation(
                tx.prepared,
                execution_result=inputs.execution_result,
                read_call=tx.read_call,
                history_resolver=gateway_history_resolver(tx.store, tx.artifact["project_guard"]),
            )
        if inputs.project_guard_mode != PROJECT_GUARD_INVARIANT:
            verification = strengthen_project_transition_verification(
                verification,
                guard_validation=inputs.guard_validation,
                project_call=inputs.project_call,
                project_creation=(inputs.request_payload.get('arguments', {}).get('api') in {'ak.wwise.console.project.create', 'ak.wwise.ui.project.create'}),
                project_opening=(inputs.request_payload.get('arguments', {}).get('api') == 'ak.wwise.console.project.open'),
            )
    except Exception as exc:  # noqa: BLE001 - read-only verification may be retried manually
        return verification_deferred_payload(
            tx.common,
            transaction_id=tx.transaction_id,
            state=tx.record.state.value,
            exc=exc,
            cleanup=transaction_cleanup_payload(
                tx.prepared,
                phase="executed",
                execution_result=inputs.execution_result,
            ),
        )
    return Readback(verification, transport_lifetime_error, soundengine_observation_authority_error)
