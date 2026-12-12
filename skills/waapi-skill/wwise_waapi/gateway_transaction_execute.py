"""Route a checked transaction through guard, claim, write and journal boundaries."""

from __future__ import annotations

from typing import Any

from .builders.schema import validate_semantic_payload
from .gateway_errors import require_mapping
from .gateway_transaction_claim import claim_execution
from .gateway_transaction_context import CheckedCall, LeasedTransaction
from .gateway_transaction_guard import check_execution
from .gateway_transaction_host import dispatch_host_control_transaction
from .gateway_transaction_journal import record_execution
from .gateway_transaction_paths import adapt_dispatch
from .gateway_transaction_soundengine import check_soundengine
from .gateway_transaction_transport import check_transport
from .gateway_transaction_undo import execute_undo_group
from .gateway_transaction_write import dispatch_once


def execute_transaction(tx: LeasedTransaction) -> dict[str, Any]:
    plan = check_execution(tx)
    if isinstance(plan, dict):
        return plan
    if plan.operation == "waapi.undoGroup":
        return execute_undo_group(tx, plan)
    call_args = require_mapping(plan.dispatch_payload.get("args", {}), "prepared dispatch args")
    call_options = require_mapping(plan.dispatch_payload.get("options", {}), "prepared dispatch options")
    schema_validation = validate_semantic_payload(
        plan.call_uri,
        call_args,
        call_options,
        version=tx.detected_version,
        authoring_ui_profile=tx.live_info.get("isCommandLine") is False,
    )
    verification_plan = require_mapping(
        tx.prepared.get("verification_plan"),
        "prepared verification plan",
    )
    if verification_plan.get("kind") == "host-control-terminal":
        return dispatch_host_control_transaction(
            env=tx.env,
            connection=tx.connection,
            detected_version=tx.detected_version,
            dispatcher=tx.dispatcher,
            common=tx.common,
            store=tx.store,
            transaction_id=tx.transaction_id,
            artifact_hash=tx.preview.artifact_hash,
            prepared=tx.prepared,
            call_uri=plan.call_uri,
            call_args=call_args,
            call_options=call_options,
            capability=plan.capability,
            schema_validation=schema_validation.as_dict(),
            role_validation=plan.role_validation,
            guard_validation=plan.guard_validation,
            project_call=plan.project_call,
            verification_plan=verification_plan,
        )
    call = CheckedCall(call_args, call_options, schema_validation)
    transport = check_transport(tx, plan, call)
    if isinstance(transport, dict):
        return transport
    sound = check_soundengine(tx, plan, call)
    if isinstance(sound, dict):
        return sound
    wire = adapt_dispatch(tx, plan, call)
    if isinstance(wire, dict):
        return wire
    claim = claim_execution(tx, plan, call, transport)
    if isinstance(claim, dict):
        return claim
    dispatched = dispatch_once(tx, plan, wire, claim)
    if isinstance(dispatched, dict):
        return dispatched
    return record_execution(tx, plan, call, transport, sound, wire, claim, dispatched.result)
