"""Publish verified business results, staged continuations and exact final machine evidence."""

from __future__ import annotations

from typing import Any, Mapping

from . import gateway_copy
from .authoring_model_business import (
    MODEL_READ_URI,
    canonical_state_result,
    creation_resource_receipt,
)
from .authoring_resources import AuthoringResourceStore
from .gateway_config import resolve_transaction_state_directory
from .gateway_created_root import _created_root_business_result
from .gateway_errors import require_mapping
from .gateway_reads import authoring_resource_context
from .gateway_transaction_context import LeasedTransaction
from .gateway_transaction_evidence import transaction_agent_result
from .gateway_transaction_resources import (
    ResourceReceipt,
    publish_game_object,
    publish_playing,
    publish_transport,
    retire_soundengine_handles,
)
from .gateway_transaction_verify_guard import VerificationInputs
from .operation_registry import VerificationResult
from .soundengine_business_contracts import POST_EVENT_URI
from .source_control_business import project_source_control_result
from .source_control_business_contracts import SOURCE_CONTROL_GET_SOURCE_FILES_URI
from .transactions import TransactionRecord


def successful_verification_receipt(
    tx: LeasedTransaction, inputs: VerificationInputs, verification: VerificationResult,
    final_record: TransactionRecord, payload: dict[str, Any], *, staged_voice: bool,
) -> dict[str, Any]:
    transaction_request = require_mapping(
        tx.artifact.get("request"),
        "transaction request",
    )
    agent_result = transaction_agent_result(
        request=transaction_request,
        transaction_id=tx.transaction_id,
        artifact_hash=tx.preview.artifact_hash,
        state=final_record.state.value,
        executed=True,
        verified=verification.business_state_verified,
        cleanup=payload["cleanup"],
    )
    if transaction_request.get("operation") == "object.create":
        agent_result["business_result"] = _created_root_business_result(verification.as_dict(), tx.transaction_id)
    elif staged_voice:
        agent_result["business_result"] = dict(payload["creation_result"])
    from wwise_waapi.creation_observations import verified_created_objects
    created_objects = verified_created_objects(verification.as_dict())
    if created_objects:
        for created in created_objects:
            if ("parent_id" in created and "owner_id" not in created
                    and "compound_child_index" not in created and isinstance(created.get("result_handle"), str)
                    and transaction_request.get("operation") in {"object.create", "object.set"}):
                created["configuration_binding"] = {
                    "append": ["--verified-created-from", tx.transaction_id, "--created-result-handle", created["result_handle"]],
                    "requires_separate_Draft_and_Preview": True,
                    "identity": "sealed_created_node_then_fresh_exact_GUID_name_type_path",
                    "repeat_creation": False}
        agent_result.setdefault("business_result", {}).update(created_objects=created_objects,
            configuration_complete=verification.business_state_verified,
            identity_source="independently_verified_creation_occurrences")
    save_origin = tx.prepared.get('pre_state', {}).get('source_copy_save_origin')
    if isinstance(save_origin, Mapping) and save_origin.get('stage') == 'final':
        payload['next_command'] = gateway_copy.transaction_next_command('verify', ['verify', save_origin['parent']['transaction_id']], state_dir=tx.args.state_dir)
    elif isinstance(save_origin, Mapping) and save_origin.get('stage') == 'baseline':
        from wwise_waapi.source_copy_proof import child_capability
        child_id, _ = child_capability(save_origin)
        payload['next_command'] = gateway_copy.transaction_next_command('continue-source-copy-proof',
            ['continue-source-copy-proof', child_id], state_dir=tx.args.state_dir)
    transaction_arguments = transaction_request.get("arguments")
    if transaction_arguments.get("voice_source_staging") is not None:
        from wwise_waapi.voice_source_staging import projection as stage_projection
        staged_record = transaction_arguments["voice_source_staging"]
        stage_result = stage_projection(staged_record, verified=verification.business_state_verified)
        agent_result.setdefault("business_result", {})["staged_completion"] = stage_result
        payload["staged_completion"] = stage_result
        if staged_record["stage"] == "voice":
            agent_result["business_result"]["configuration_complete"] = False
            payload["creation_result"]["configuration_complete"] = False
            payload["next_command"] = gateway_copy.transaction_next_command("continue-voice-source",
                ["continue-voice-source", tx.transaction_id], state_dir=tx.args.state_dir)
    transaction_api = (
        transaction_arguments.get("api")
        if isinstance(transaction_arguments, Mapping)
        else None
    )
    if transaction_api == MODEL_READ_URI:
        observed = canonical_state_result(inputs.execution_result.get('result'), transaction_arguments['args'])
        agent_result['business_result'] = {'widgets': [{'widget': key, 'attributes': values} for key, values in observed.items()],
            'observation': 'selected_owned_widget_state', 'automatic_retry': False}
    if transaction_api in {'ak.wwise.ui.window.create', 'ak.wwise.ui.model.registerWafm', 'ak.wwise.ui.model.createHandle'}:
        context = authoring_resource_context(tx.args, env=tx.env, connection=tx.connection,
            detected_version=tx.detected_version, live_info=tx.live_info, dispatcher=tx.dispatcher)
        agent_result['business_result'] = creation_resource_receipt(transaction_request, inputs.execution_result,
            transaction_id=tx.transaction_id, context=context,
            store=AuthoringResourceStore(resolve_transaction_state_directory(tx.args, env=tx.env)))
    receipt = ResourceReceipt(
        transaction_api, transaction_arguments, final_record, verification, payload, agent_result,
    )
    for publish in (publish_transport, publish_playing, publish_game_object, retire_soundengine_handles):
        failure = publish(tx, inputs, receipt)
        if failure is not None:
            return failure
    if agent_result["operation"] in {"waapi.call", "waapi.undoGroup"}:
        projected_result = inputs.execution_result.get("result")
        if agent_result["operation"] == "waapi.undoGroup" and isinstance(projected_result, Mapping):
            from wwise_waapi.owned_result_stages import public_result
            projected_result = public_result(projected_result)
        if (
            transaction_api == POST_EVENT_URI
            and isinstance(agent_result.get("business_result"), Mapping)
        ):
            projected_result = {
                "playing_handle": agent_result["business_result"][
                    "playing_handle"
                ]
            }
        verification_plan = tx.prepared.get("verification_plan")
        if (
            agent_result["operation"] == "waapi.call"
            and isinstance(projected_result, Mapping)
            and isinstance(verification_plan, Mapping)
            and verification_plan.get("uri")
            == SOURCE_CONTROL_GET_SOURCE_FILES_URI
            and isinstance(
                verification_plan.get("result_projection"), Mapping
            )
        ):
            projected_result = project_source_control_result(
                SOURCE_CONTROL_GET_SOURCE_FILES_URI,
                projected_result,
                verification_plan["result_projection"],
            )
        agent_result["result"] = projected_result
    payload["agent_result"] = agent_result
    return payload
