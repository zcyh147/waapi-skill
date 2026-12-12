"""Acquire ordered transaction and resource leases and recover interrupted writes."""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from typing import Any, Mapping

from .authoring_model_business import MODEL_OPERATIONS
from .authoring_resources import AuthoringResourceStore
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import (
    live_authoring_transaction_boundary,
    local_filesystem_transaction_boundary,
)
from .gateway_config import resolve_transaction_store
from .gateway_errors import GatewayInputError, require_mapping
from .gateway_reads import transaction_read_call
from .gateway_transaction_context import LeasedTransaction
from .gateway_transaction_evidence import transaction_cleanup_payload
from .gateway_transaction_execute import execute_transaction
from .gateway_transaction_verify import verify_transaction
from .gateway_transport import GatewayConnection
from .runtime_transport_handles import RuntimeTransportHandleStore
from .soundengine_business_contracts import soundengine_control_business_operations
from .soundengine_lifecycle import soundengine_resource_lease
from .transactions import TransactionExecutionInProgress, TransactionState, TransactionStore


def dispatch_transaction_command(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    store = resolve_transaction_store(args, env=env)
    transaction_id = args.transaction_id
    try:
        sealed = store.load_preview(transaction_id).artifact
        api = sealed.get('request', {}).get('arguments', {}).get('api')
        resource_lease = AuthoringResourceStore(store.state_dir).lease() if api in MODEL_OPERATIONS else nullcontext()
        runtime_resource_lease = (RuntimeTransportHandleStore(store.state_dir).lease() if str(api).startswith("ak.wwise.core.transport.") else
            soundengine_resource_lease(store.state_dir) if api in soundengine_control_business_operations() else nullcontext())
        save_origin = sealed.get('prepared_operation', {}).get('pre_state', {}).get('source_copy_save_origin')
        parent_lease = (store.execution_lease(save_origin['parent']['transaction_id'])
            if isinstance(save_origin, Mapping) and save_origin.get('stage') == 'final' else nullcontext())
        with parent_lease, store.execution_lease(transaction_id), resource_lease, runtime_resource_lease:
            return _dispatch_transaction_command_with_execution_lease(
                args,
                env=env,
                connection=connection,
                detected_version=detected_version,
                live_info=live_info,
                dispatcher=dispatcher,
                common=common,
                store=store,
            )
    except TransactionExecutionInProgress:
        record = store.load(transaction_id)
        return {
            "ok": False,
            "status": "execution_in_progress",
            **common,
            "transaction_id": transaction_id,
            "state": record.state.value,
            "error_code": "TRANSACTION_EXECUTION_IN_PROGRESS",
            "message": (
                "Another command currently owns this transaction's execution lease; "
                "no durable state was changed. Try again after that command finishes."
            ),
            "automatic_retry": False,
        }


def _dispatch_transaction_command_with_execution_lease(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    store: TransactionStore,
) -> dict[str, Any]:
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )

    transaction_id = args.transaction_id
    record = store.load(transaction_id)
    preview = store.load_preview(transaction_id)
    artifact = preview.artifact
    if not isinstance(artifact, Mapping):
        raise GatewayInputError("transaction preview artifact must be a JSON object")
    prepared = require_mapping(artifact.get("prepared_operation"), "prepared operation")
    sealed_request = require_mapping(artifact.get("request"), "transaction request")
    authoring_boundary = live_authoring_transaction_boundary(
        sealed_request,
        command=args.command,
        live_info=live_info,
        common=common,
    )
    if authoring_boundary is not None:
        return authoring_boundary
    locality_boundary = local_filesystem_transaction_boundary(
        sealed_request,
        command=args.command,
        endpoint_host=connection.host,
        common=common,
    )
    if locality_boundary is not None:
        return locality_boundary
    if record.state is TransactionState.EXECUTING:
        recovered = store.mark_execution_indeterminate(
            transaction_id,
            details={
                "reason": "A previous process stopped after execution_started without recording a result.",
                "automatic_retry": False,
            },
        )
        return {
            "ok": False,
            "status": "indeterminate",
            **common,
            "transaction_id": transaction_id,
            "state": recovered.state.value,
            "message": "The previous execution attempt is indeterminate and will not be retried automatically.",
            "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate"),
            "automatic_retry": False,
        }

    tx = LeasedTransaction(
        args=args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher, common=common, store=store,
        read_call=read_call, transaction_id=transaction_id, record=record, preview=preview,
        artifact=artifact, prepared=prepared, sealed_request=sealed_request,
    )
    if args.command == "execute":
        return execute_transaction(tx)
    if args.command == "verify":
        return verify_transaction(tx)
    raise GatewayInputError(f"unsupported transaction command: {args.command}")
