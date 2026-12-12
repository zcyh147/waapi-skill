"""Revalidate the exact live transport and its sealed generation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .gateway_business_context import _runtime_transport_context_from_live
from .gateway_transaction_context import CheckedCall, ExecutionPlan, LeasedTransaction
from .gateway_transaction_evidence import transaction_cleanup_payload
from .recovery import PREWRITE_GUARD_REJECTION
from .runtime_inspection_business_contracts import (
    TRANSPORT_DESTROY_URI,
    TRANSPORT_EXECUTE_ACTION_URI,
)
from .runtime_transport_handles import (
    RuntimeTransportContext,
    RuntimeTransportHandleError,
    RuntimeTransportHandleStore,
)


@dataclass(frozen=True)
class TransportBinding:
    """Validated transport lifetime to consume before dispatch."""

    transport_binding_validation: Mapping[str, Any] | None
    transport_id: int | None
    handle_store: RuntimeTransportHandleStore | None
    transport_context: RuntimeTransportContext | None


def check_transport(
    tx: LeasedTransaction, plan: ExecutionPlan, call: CheckedCall,
) -> TransportBinding | dict[str, Any]:
    handle_store = None
    transport_context = None
    transport_binding_validation = None
    transport_id = (
        call.call_args.get("transport")
        if plan.call_uri in {TRANSPORT_DESTROY_URI, TRANSPORT_EXECUTE_ACTION_URI}
        else None
    )
    if isinstance(transport_id, int) and not isinstance(transport_id, bool):
        try:
            if plan.project is None:
                raise RuntimeTransportHandleError(
                    "TRANSPORT_HANDLE_CONTEXT_DRIFT",
                    "Transport execution lacks its live project identity.",
                )
            transport_context = _runtime_transport_context_from_live(
                endpoint=tx.common["endpoint"],
                project=plan.project,
                detected_version=tx.detected_version,
                live_info=tx.live_info,
            )
            handle_store = RuntimeTransportHandleStore(tx.store.state_dir)
            transport_record = handle_store.resolve_native_id(
                transport_id,
                context=transport_context,
            )
            if tx.prepared.get("pre_state", {}).get("transport_authority") != transport_record.binding_dict():
                raise RuntimeTransportHandleError("TRANSPORT_HANDLE_GENERATION_DRIFT",
                    "The immutable Preview binds an older transport capability; create a new Preview.")
            transport_list = tx.read_call(
                "ak.wwise.core.transport.getList",
                {},
                {},
            ).get("list")
            matches = (
                [
                    row
                    for row in transport_list
                    if isinstance(row, Mapping)
                    and row.get("transport") == transport_id
                ]
                if isinstance(transport_list, list)
                else []
            )
            if len(matches) != 1:
                raise RuntimeTransportHandleError(
                    "TRANSPORT_HANDLE_NOT_LIVE",
                    "Transport handle no longer resolves to exactly one live row.",
                    details={"match_count": len(matches)},
                )
            RuntimeTransportHandleStore.validate_live_row(
                transport_record,
                matches[0],
            )
            transport_binding_validation = {
                "transport_handle": transport_record.handle,
                "live_match": True,
                "row_identity_match": True,
            }
        except RuntimeTransportHandleError as exc:
            repreview = tx.store.require_repreview(
                tx.transaction_id,
                expected_authorization=tx.record.state,
                details={
                    "error_code": exc.error_code,
                    "transport_binding": exc.details,
                },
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
                "details": exc.details,
                "role_validation": plan.role_validation,
                "guard_validation": plan.guard_validation,
                "project_call": plan.project_call,
                "executed": False,
                "verified": False,
                "cleanup": transaction_cleanup_payload(tx.prepared, phase="preview"),
                "automatic_retry": False,
            }
    return TransportBinding(
        transport_binding_validation=transport_binding_validation,
        transport_id=transport_id,
        handle_store=handle_store,
        transport_context=transport_context,
    )
