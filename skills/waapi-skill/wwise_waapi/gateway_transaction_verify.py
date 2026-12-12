"""Record a terminal verification once, keeping deferred and partial outcomes distinct."""

from __future__ import annotations

from typing import Any

from .gateway_created_root import _created_root_business_result, _verified_created_root_identity
from .gateway_transaction_context import LeasedTransaction
from .gateway_transaction_copy_verification import verify_saved_copy
from .gateway_transaction_evidence import transaction_cleanup_payload
from .gateway_transaction_readback import read_back_execution
from .gateway_transaction_receipt import successful_verification_receipt
from .gateway_transaction_verify_guard import load_verification
from .transactions import TransactionState


def verify_transaction(tx: LeasedTransaction) -> dict[str, Any]:
    inputs = load_verification(tx)
    if isinstance(inputs, dict):
        return inputs
    readback = read_back_execution(tx, inputs)
    if isinstance(readback, dict):
        return readback
    verification = verify_saved_copy(tx, inputs, readback.verification)
    if isinstance(verification, dict):
        return verification
    outcome = {
        "verified": TransactionState.VERIFIED,
        "result_schema_checked": TransactionState.RESULT_SCHEMA_CHECKED,
        "verification_failed": TransactionState.VERIFICATION_FAILED,
        "indeterminate": TransactionState.INDETERMINATE,
    }[verification.status]
    final_record = tx.store.record_verification(
        tx.transaction_id,
        outcome,
        details={"verification": verification.as_dict()},
    )
    payload = {
        "ok": verification.ok,
        "status": verification.status,
        **tx.common,
        "transaction_id": tx.transaction_id,
        "state": final_record.state.value,
        "artifact_hash": tx.preview.artifact_hash,
        "verification": verification.as_dict(),
        **({"error_code": readback.transport_lifetime_error.error_code, "message": str(readback.transport_lifetime_error)}
            if readback.transport_lifetime_error is not None else {}),
        **({"error_code": readback.soundengine_observation_authority_error.error_code, "message": str(readback.soundengine_observation_authority_error)}
            if readback.soundengine_observation_authority_error is not None else {}),
        "guard_validation": inputs.guard_validation,
        "project_call": inputs.project_call,
        "executed": True,
        "verified": verification.business_state_verified and verification.ok,
        "result_schema_checked": verification.status == "result_schema_checked",
        "verification_strength": verification.verification_strength,
        "cleanup": transaction_cleanup_payload(
            tx.prepared,
            phase="verified",
            execution_result=inputs.execution_result,
        ),
        "automatic_retry": False,
    }
    staged_voice = (tx.sealed_request.get("operation") == "object.set"
        and tx.sealed_request.get("arguments", {}).get("voice_source_staging", {}).get("stage") == "voice")
    if tx.sealed_request.get("operation") == "object.create":
        payload["creation_result"] = _created_root_business_result(verification.as_dict(), tx.transaction_id)
    elif staged_voice:
        payload["creation_result"] = {"verified_root": _verified_created_root_identity(verification.as_dict()),
            "configuration_complete": False, "repeat_creation": False}
    if not verification.ok:
        return payload
    return successful_verification_receipt(
        tx, inputs, verification, final_record, payload, staged_voice=staged_voice,
    )
