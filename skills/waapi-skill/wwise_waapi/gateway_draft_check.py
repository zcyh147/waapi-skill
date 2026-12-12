"""Check live evidence, then publish the exact revision and its authorized next step."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from . import gateway_config, gateway_copy
from .canonical import canonical_sha256
from .design_preview import design_preview
from .dispatcher import WwiseDispatcher
from .draft_authorization import DraftAction, draft_action
from .execution_contracts import PROJECT_GUARD_INVARIANT
from .gateway_boundaries import (
    live_authoring_transaction_boundary,
    live_capability,
    local_filesystem_transaction_boundary,
)
from .gateway_config import (
    load_gateway_config,
    require_runtime_directory_outside_project,
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from .gateway_connection import attest_draft_live_connection
from .gateway_draft_preview_command import _draft_preview_command
from .gateway_draft_read import dispatch_terminal_draft_read
from .gateway_draft_validation import validate_business_draft, validate_prepared_draft
from .gateway_draft_view import operation_draft_payload
from .gateway_project_guard import gateway_history_resolver, transaction_project_guard_spec
from .gateway_reads import current_project, transaction_read_call
from .gateway_response import dispatch_call_summary
from .gateway_schema_binding import operation_draft_schema_digest
from .gateway_source_copy_context import source_copy_preview_context, source_copy_save_choice
from .gateway_transport import GatewayConnection
from .gateway_voice_source import voice_source_boundary
from .operation_composer import operation_composer_digest
from .operation_drafts import OperationDraftBindingDrift, OperationDraftStore
from .operation_registry import parse_operation_request, prepare_object_set_batch_check
from .transaction_runtime import (
    DEFAULT_PREVIEW_TTL_SECONDS,
    build_project_guard,
    build_transaction_preview_artifact,
)
from .transactions import TransactionStore


def _checked_draft_payload(
    args, record, *, action, common, design, detected_version, prepared, project_call,
):
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "is_command_line": common["is_command_line"],
            "project_call": dispatch_call_summary(project_call),
        }
    )
    if design:
        payload["agent_result"] = payload.pop("agent_result")
        return payload
    if (
        record.composition is not None
        and record.composition.get("compound_parent") is not None
    ):
        return payload
    payload["next_command"] = _draft_preview_command(
        record,
        action=action,
        task_authority=args.task_authority,
        state_dir=args.state_dir,
    )
    saved_baseline = prepared.get('pre_state', {}).get('source_copy_saved_proof', {})
    if saved_baseline.get('status') == 'baseline_save_pending':
        payload['source_copy_saved_proof'] = {'status': 'baseline_save_pending', 'complete_copy_preservation': False,
            'save_notice': 'Save persists all pending changes in the current project, including changes outside this copy.'}
        payload['next_command'] = gateway_copy.transaction_next_command('continue-source-copy-proof',
            ['continue-source-copy-proof', record.draft_id, '--task-authority', args.task_authority,
                '--expected-revision', str(record.revision)], state_dir=args.state_dir)
        payload['continuation'] = source_copy_save_choice(payload['next_command'], stage='baseline', state_dir=args.state_dir)
    return payload


def dispatch_operation_draft_check(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    metadata_cached_read_call: Callable[..., Any],
) -> dict[str, Any]:
    """Run a bounded live validation, then CAS-publish only check evidence."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    store = OperationDraftStore(state_dir)
    inspected = store.inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    schema_digest = operation_draft_schema_digest(
        inspected.operation, inspected.version
    )
    composer_digest = operation_composer_digest(
        inspected.operation,
        inspected.version,
    )
    materialized = store.materialize_request(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
    )
    if materialized.record.version != detected_version:
        raise OperationDraftBindingDrift(
            "Operation Draft version does not match the connected Wwise version.",
            details={
                "draft_version": materialized.record.version,
                "live_version": detected_version,
            },
        )
    request_payload = dict(materialized.request)
    staged = voice_source_boundary(
        args, inspected, materialized, request_payload=request_payload,
        detected_version=detected_version, live_info=live_info,
    )
    if staged is not None:
        return staged
    authoring_boundary = live_authoring_transaction_boundary(
        request_payload, command="draft-check", live_info=live_info, common=common,
    )
    if authoring_boundary is not None:
        return authoring_boundary
    if inspected.operation.startswith("ak."):
        capability = live_capability(
            detected_version,
            inspected.operation,
            live_info=live_info,
        )
        action = draft_action(inspected.operation, detected_version, live_capability=capability)
        if action is DraftAction.TERMINAL_READ:
            return dispatch_terminal_draft_read(
                args, inspected, request_payload, env=env, connection=connection,
                detected_version=detected_version, live_info=live_info, dispatcher=dispatcher,
                common=common, capability=capability, schema_digest=schema_digest,
            )
    else:
        action = draft_action(inspected.operation, detected_version)
    canonical_request = parse_operation_request(
        request_payload,
        expected_version=detected_version,
    )
    locality_boundary = local_filesystem_transaction_boundary(
        request_payload,
        command=args.command,
        endpoint_host=connection.host,
        common=common,
    )
    if locality_boundary is not None:
        return locality_boundary
    project_guard_mode, target_project_path = transaction_project_guard_spec(
        request_payload,
        version=detected_version,
    )
    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
        allow_none=project_guard_mode != PROJECT_GUARD_INVARIANT,
        no_project_operation=request_payload.get("arguments", {}).get("api") if request_payload.get("operation") == "waapi.call" else None,
        live_info=live_info,
    )
    configuration = selected_connection_binding(env)
    attest_draft_live_connection(
        args, env=env, live_info=live_info, project=project, configuration=configuration,
    )
    if project is not None:
        require_runtime_directory_outside_project(state_dir, project=project)
    if target_project_path is not None:
        require_runtime_directory_outside_project(
            state_dir,
            project={"path": target_project_path},
        )
    project_guard = build_project_guard(
        endpoint=common["endpoint"],
        version=detected_version,
        live_info=live_info,
        project=project,
        project_guard_mode=project_guard_mode,
        target_project_path=target_project_path,
    )
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    read_call = metadata_cached_read_call(
        read_call,
        preparing_operation=True,
        connection=connection,
        version=detected_version,
        live_info=live_info,
        project=project,
        state_dir=state_dir,
    )
    business_operation = materialized.record.operation
    business_session, compiled_business = validate_business_draft(
        args, materialized, canonical_request, read_call,
    )
    if canonical_request.operation == "object.set":
        read_call = prepare_object_set_batch_check(
            canonical_request,
            read_call=read_call,
        )
    checked_artifact = build_transaction_preview_artifact(
        request_payload,
        live_version=detected_version,
        read_call=read_call,
        project_guard=project_guard,
        history_resolver=gateway_history_resolver(TransactionStore(state_dir), project_guard),
        copy_proof_context=source_copy_preview_context(request=canonical_request.as_dict(), configuration=configuration,
            project_guard=project_guard, state_dir=state_dir, draft=materialized.record, request_digest=materialized.request_digest),
        skill_root=gateway_config.SKILL_ROOT,
        ttl_seconds=DEFAULT_PREVIEW_TTL_SECONDS,
    ).as_dict()
    prepared, runtime_fingerprint = validate_prepared_draft(
        materialized, checked_artifact, business_session=business_session,
        compiled_business=compiled_business, request_payload=request_payload, common=common,
        project=project, state_dir=state_dir, detected_version=detected_version, live_info=live_info,
    )
    reviewing = materialized.record.intent == "design"
    design = reviewing and not args.request_change
    record = store.record_check(
        args.draft_id,
        request_change=args.request_change,
        design_preview=design_preview(business_operation, prepared) if reviewing else None,
        design_policy=load_gateway_config(env).config.project_modification_policy,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        request_digest=materialized.request_digest,
        project_guard=project_guard,
        runtime_guard_fingerprint=runtime_fingerprint,
        prepared_digest=canonical_sha256(prepared),
        source_copy_file_binding=(
            {key: prepared['pre_state']['source_copy_saved_proof'][key] for key in ('graph_format', 'source_id', 'destination_id', 'authority', 'files')}
            if prepared.get('pre_state', {}).get('source_copy_saved_proof', {}).get('status') == 'baseline_save_pending' else None),
        business_preview=(
            None if design or compiled_business is None else compiled_business.preview
        ),
    )
    return _checked_draft_payload(
        args, record, action=action, common=common, design=design, detected_version=detected_version,
        prepared=prepared, project_call=project_call,
    )
