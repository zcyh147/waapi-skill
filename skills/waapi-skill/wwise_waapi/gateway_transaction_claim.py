"""Check the final policy, begin execution once and consume local authority."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .authoring_model_business import MODEL_OPERATIONS, model_resource_roles
from .authoring_resources import AuthoringResourceStore
from .gateway_business_context import _runtime_game_object_context_from_live
from .gateway_config import load_gateway_config, resolve_transaction_state_directory
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_reads import authoring_resource_context
from .gateway_transaction_context import CheckedCall, ExecutionPlan, LeasedTransaction
from .gateway_transaction_evidence import transaction_cleanup_payload
from .gateway_transaction_policy import require_transaction_execution_authorization
from .gateway_transaction_transport import TransportBinding
from .runtime_game_object_handles import RuntimeGameObjectHandleError
from .runtime_inspection_business_contracts import TRANSPORT_CREATE_URI, TRANSPORT_DESTROY_URI
from .runtime_playing_handles import RuntimePlayingHandleError
from .runtime_transport_handles import RuntimeTransportHandleError, RuntimeTransportHandleStore
from .soundengine_business_contracts import (
    EXECUTE_ACTION_ON_EVENT_URI,
    STOP_ALL_URI,
    STOP_PLAYING_ID_URI,
    UNREGISTER_GAME_OBJECT_URI,
)
from .soundengine_lifecycle import consume_soundengine_control_authority


@dataclass(frozen=True)
class ExecutionClaim:
    """Provider binding and local authority consumed at execution start."""

    protected_provider_binding: Mapping[str, Any] | None
    transport_authority_revocation: Mapping[str, Any] | None
    soundengine_authority_revocation: Mapping[str, Any] | None


def claim_execution(
    tx: LeasedTransaction, plan: ExecutionPlan, call: CheckedCall,
    transport: TransportBinding,
) -> ExecutionClaim | dict[str, Any]:
    # Re-read at the final mutation boundary as well as before connecting.
    # A policy change during live guard validation must still stop execution.
    require_transaction_execution_authorization(
        record=tx.record,
        events=plan.authorization_events,
        env=tx.env,
        read_only_transaction=plan.read_transaction_contract is not None,
    )
    if plan.call_uri == TRANSPORT_CREATE_URI:
        try:
            RuntimeTransportHandleStore(tx.store.state_dir).require_lifetime_capacity()
        except RuntimeTransportHandleError as exc:
            raise GatewayResultShapeError(str(exc), details={"operation_dispatched": False, "executed": False}, error_code=exc.error_code) from exc
    if plan.call_uri in MODEL_OPERATIONS:
        model_binding = plan.request_payload['arguments']['model_binding']
        context = authoring_resource_context(tx.args, env=tx.env, connection=tx.connection,
            detected_version=tx.detected_version, live_info=tx.live_info, dispatcher=tx.dispatcher)
        if context != model_binding['context']:
            raise GatewayInputError('Authoring host/session/configuration changed after Preview; create a new Preview')
        resource_store = AuthoringResourceStore(resolve_transaction_state_directory(tx.args, env=tx.env))
        for field, kind in model_resource_roles(plan.call_uri).items():
            receipt = resource_store.resolve(model_binding['plan'][field], context=context, kind=kind)
            if receipt != model_binding['resources'][field]:
                raise GatewayInputError('Authoring resource ownership changed after Preview')
        if plan.call_uri == 'ak.wwise.ui.window.close':
            resource_store.require_no_children(model_binding['plan']['window'], context=context)
    protected_provider_binding = plan.request_payload.get("arguments", {}).get("provider_profile_binding")
    if protected_provider_binding is not None:
        from wwise_waapi.source_control_profiles import check_profile, ProviderProfileError
        selected = load_gateway_config(tx.env)
        if (str(tx.store.state_dir) != protected_provider_binding["state_root"]
            or str(selected.external_path) != protected_provider_binding["config_file"]
            or selected.config.source_control_profile != protected_provider_binding["profile_file"]):
            raise ProviderProfileError("Provider profile/configuration binding changed; create a new Draft")
        check_profile(protected_provider_binding)
    tx.store.begin_execution(
        tx.transaction_id,
        expected_authorization=tx.record.state,
    )
    transport_authority_revocation = None
    if plan.call_uri == TRANSPORT_DESTROY_URI:
        try:
            retired = transport.handle_store.retire_native_id(transport.transport_id, context=transport.transport_context)
            transport_authority_revocation = {"retired_transport_handle_count": len(retired)}
        except (RuntimeTransportHandleError, OSError, ValueError) as exc:
            failed = tx.store.mark_execution_indeterminate(tx.transaction_id, details={
                "phase": "transport_authority_consumption_before_native_dispatch", "native_dispatch_attempted": False,
                "automatic_retry": False, "message": str(exc)})
            return {"ok": False, "status": "transport_handle_retirement_failed", **tx.common,
                "transaction_id": tx.transaction_id, "state": failed.state.value,
                "error_code": getattr(exc, "error_code", "TRANSPORT_HANDLE_PERSISTENCE_FAILED"), "message": str(exc),
                "native_dispatch_attempted": False, "executed": False, "verified": False, "automatic_retry": False}
    if plan.call_uri in {'ak.wwise.ui.window.close', 'ak.wwise.ui.model.destroyHandle', 'ak.wwise.ui.model.createHandle'}:
        try:
            if plan.call_uri == 'ak.wwise.ui.model.createHandle':
                resource_store.reserve_creation(tx.transaction_id, parents=[model_binding['plan']['window'], model_binding['plan']['template']], context=context)
            else:
                field = 'window' if plan.call_uri.endswith('window.close') else 'model'
                resource_store.consume(model_binding['plan'][field], context=context, transaction_id=tx.transaction_id)
        except Exception as exc:
            failed = tx.store.mark_execution_indeterminate(tx.transaction_id, details={'phase': 'resource_retirement_before_native_dispatch',
                'native_dispatch_attempted': False, 'automatic_retry': False, 'message': str(exc)})
            return {'ok': False, 'status': 'resource_retirement_failed', **tx.common, 'transaction_id': tx.transaction_id,
                'state': failed.state.value, 'error_code': 'AUTHORING_RESOURCE_PERSISTENCE_FAILED', 'message': str(exc),
                'native_dispatch_attempted': False, 'executed': False, 'verified': False, 'automatic_retry': False}
    soundengine_authority_revocation = None
    try:
        if plan.call_uri in {STOP_PLAYING_ID_URI, STOP_ALL_URI, EXECUTE_ACTION_ON_EVENT_URI, UNREGISTER_GAME_OBJECT_URI}:
            soundengine_authority_revocation = consume_soundengine_control_authority(
                plan.call_uri, call.call_args, state_dir=tx.store.state_dir,
                context=_runtime_game_object_context_from_live(
                    endpoint=tx.common["endpoint"], project=plan.project,
                    detected_version=tx.detected_version, live_info=tx.live_info,
                ),
            )
    except (RuntimePlayingHandleError, RuntimeGameObjectHandleError, OSError, ValueError) as exc:
        failed = tx.store.mark_execution_indeterminate(tx.transaction_id, details={
            "phase": "soundengine_authority_consumption_before_native_dispatch",
            "native_dispatch_attempted": False,
            "soundengine_authority_revocation": soundengine_authority_revocation,
            "automatic_retry": False,
            "error_code": getattr(exc, "error_code", "PLAYING_HANDLE_RETIREMENT_FAILED"),
            "message": str(exc),
        })
        return {
            "ok": False, "status": "playing_handle_retirement_failed", **tx.common,
            "transaction_id": tx.transaction_id, "state": failed.state.value,
            "error_code": getattr(exc, "error_code", "PLAYING_HANDLE_RETIREMENT_FAILED"),
            "message": str(exc), "native_dispatch_attempted": False,
            "executed": False, "verified": False,
            "soundengine_authority_revocation": soundengine_authority_revocation,
            "automatic_retry": False,
            "cleanup": transaction_cleanup_payload(tx.prepared, phase="indeterminate"),
        }
    return ExecutionClaim(
        protected_provider_binding=protected_provider_binding,
        transport_authority_revocation=transport_authority_revocation,
        soundengine_authority_revocation=soundengine_authority_revocation,
    )
