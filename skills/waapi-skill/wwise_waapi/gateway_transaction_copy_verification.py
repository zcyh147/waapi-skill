"""Complete or defer a saved Source proof without repeating a copy or a Save."""

from __future__ import annotations

from typing import Any

from . import gateway_copy
from .gateway_config import selected_connection_binding
from .gateway_source_copy_context import source_copy_proof_context, source_copy_save_choice
from .gateway_transaction_context import LeasedTransaction
from .gateway_transaction_evidence import (
    transaction_agent_result,
    transaction_cleanup_payload,
    verification_deferred_payload,
)
from .gateway_transaction_projection import successful_verification_result_summary
from .gateway_transaction_verify_guard import VerificationInputs
from .operation_registry import VerificationResult


def verify_saved_copy(
    tx: LeasedTransaction, inputs: VerificationInputs, verification: VerificationResult,
) -> VerificationResult | dict[str, Any]:
    saved_baseline = tx.prepared.get('pre_state', {}).get('source_copy_saved_proof', {})
    if verification.status == 'verified' and saved_baseline.get('status') == 'ready':
        from wwise_waapi.source_copy_proof import verify_saved, SavedCopyProofError
        try:
            proof_context = source_copy_proof_context(configuration=selected_connection_binding(tx.env),
                project_guard=inputs.current_guard, state_dir=tx.store.state_dir)
            if getattr(tx.args, 'source_copy_decline', None) is not None:
                from wwise_waapi.source_copy_proof import validate_decline
                declined_observation = validate_decline(saved_baseline, proof_context, tx.store.load_snapshot(tx.transaction_id), tx.read_call)
                saved_outcome = None
                verification = VerificationResult(verification.operation, verification.status, verification.assertions,
                    verification.readbacks, 'Live copy scope passed; optional final Save declined; complete preservation remains unfinished.',
                    verification.verification_strength, verification.business_state_verified,
                    {**dict(verification.verification_scope), 'saved_proof_incomplete_reason': 'final_Save_declined',
                        'declined_save_child': tx.args.source_copy_decline, 'declined_saved_observation': declined_observation})
            else:
                saved_outcome = verify_saved(saved_baseline, proof_context, tx.store.load_snapshot(tx.transaction_id), tx.read_call)
        except SavedCopyProofError as exc:
            verification = VerificationResult(verification.operation, 'verification_failed',
                (*verification.assertions, {'name': 'Strict saved Source preservation', 'passed': False,
                    'evidence': exc.as_dict()}), verification.readbacks, str(exc),
                'saved_source_graph_and_live_roles', False, verification.verification_scope)
            saved_outcome = None
        except Exception as exc:  # A missing file/transport/lock is not a failed graph comparison.
            payload = verification_deferred_payload(tx.common, transaction_id=tx.transaction_id, state=tx.record.state.value,
                exc=exc, cleanup=transaction_cleanup_payload(tx.prepared, phase='executed', execution_result=inputs.execution_result))
            payload['next_command'] = gateway_copy.transaction_next_command('verify', ['verify', tx.transaction_id], state_dir=tx.args.state_dir)
            return payload
        if saved_outcome is not None:
            verification = VerificationResult(verification.operation, verification.status,
                (*verification.assertions, {'name': 'Strict saved Source preservation', 'passed': True,
                    'evidence': saved_outcome}), verification.readbacks,
                'Live Source checks and the bound complete supported serialized Source graph passed.',
                'saved_source_graph_and_live_roles', True,
                {**dict(verification.verification_scope), **saved_outcome, 'unobserved': ['media_bytes_and_audio_effect']})
    if verification.status == 'verified' and saved_baseline.get('status') == 'ready' and saved_outcome is None and getattr(tx.args, 'source_copy_decline', None) is None:
        next_command = gateway_copy.transaction_next_command('continue-source-copy-proof',
            ['continue-source-copy-proof', tx.transaction_id], state_dir=tx.args.state_dir)
        cleanup = transaction_cleanup_payload(tx.prepared, phase='executed', execution_result=inputs.execution_result)
        return {'ok': True, 'status': 'source_copy_saved_proof_pending', **tx.common,
            'transaction_id': tx.transaction_id, 'state': tx.record.state.value, 'executed': True,
            'verified': False, 'automatic_retry': False, 'verification': successful_verification_result_summary(verification.as_dict()),
            'source_copy_saved_proof': {'baseline_origin': saved_baseline['origin'], 'baseline_digest': saved_baseline['digest'],
                'complete_copy_preservation': False, 'remaining': 'separately authorized final Save then strict saved readback'},
            'continuation': source_copy_save_choice(next_command, stage='final', state_dir=tx.args.state_dir),
            'next_command': next_command, 'cleanup': cleanup,
            'agent_result': transaction_agent_result(request=inputs.request_payload, transaction_id=tx.transaction_id,
                artifact_hash=tx.preview.artifact_hash, state=tx.record.state.value, executed=True, verified=False,
                cleanup=cleanup, next_command=next_command)}
    return verification
