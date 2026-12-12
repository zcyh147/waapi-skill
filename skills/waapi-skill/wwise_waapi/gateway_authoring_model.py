"""Bind Authoring models and recover owned resources without repeating creation."""

from __future__ import annotations

import argparse
import secrets
from typing import Any, Mapping

from .authoring_model_business import (
    MODEL_OPERATIONS,
    creation_resource_receipt,
    model_resource_roles,
    validate_model_plan,
)
from .authoring_resources import AuthoringResourceStore
from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .canonical import canonical_sha256
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import live_authoring_api_boundary
from .gateway_config import resolve_transaction_state_directory, resolve_transaction_store
from .gateway_draft_binding import _open_business_binding
from .gateway_draft_view import operation_draft_payload
from .gateway_errors import GatewayInputError
from .gateway_json_input import parse_json_object
from .gateway_reads import authoring_resource_context
from .gateway_schema_binding import operation_draft_schema_digest
from .gateway_transport import GatewayConnection
from .operation_composer import operation_composer_digest
from .operation_drafts import OperationDraftStore
from .transaction_locality import is_loopback_waapi_host


def dispatch_business_model_plan(args: argparse.Namespace, *, env: Mapping[str, str], connection: GatewayConnection,
    detected_version: str, live_info: Mapping[str, Any], dispatcher: WwiseDispatcher, common: Mapping[str, Any]) -> dict[str, Any]:
    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(args.draft_id, task_authority=args.task_authority)
    if pending.operation not in MODEL_OPERATIONS:
        raise GatewayInputError('This Draft does not expose an Authoring resource plan')
    boundary = live_authoring_api_boundary(pending.operation, command=args.command, live_info=live_info, common=common)
    if boundary is not None:
        return boundary
    binding = _open_business_binding(args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher)
    plan = validate_model_plan(pending.operation, detected_version,
        parse_json_object(args.plan, '--plan', max_document_bytes=256 * 1024))
    context = authoring_resource_context(args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher)
    resource_store = AuthoringResourceStore(state_dir)
    resources = {field: resource_store.resolve(plan[field], context=context, kind=kind)
        for field, kind in model_resource_roles(pending.operation).items()}
    if pending.operation == 'ak.wwise.ui.model.registerWafm':
        resources['registration_name'] = 'Gateway_' + secrets.token_hex(16)
        if plan.get('registration_medium', 'inline') == 'file':
            from wwise_waapi.authoring_wafm import compile_template_registration
            from wwise_waapi.filesystem_security import path_is_link_or_reparse
            from wwise_waapi.operation_import import regular_file_proof
            from wwise_waapi.transactions import _atomic_write_json
            if not is_loopback_waapi_host(connection.host):
                raise GatewayInputError('Gateway-owned WAFM data files require a local Authoring host')
            artifact_root = resource_store.root / 'wafm-artifacts'
            if artifact_root.exists() and (path_is_link_or_reparse(artifact_root) or not artifact_root.is_dir()):
                raise GatewayInputError('Owned WAFM artifact directory is not a plain directory')
            artifact_root.mkdir(mode=0o700, exist_ok=True)
            document = compile_template_registration(plan, version=detected_version, namespace=resources['registration_name'])
            artifact_path = artifact_root / (resources['registration_name'] + '.wafm')
            _atomic_write_json(artifact_path, document)
            resources['wafm_file'] = regular_file_proof(artifact_path, field='owned_wafm_file')
    if pending.operation == 'ak.wwise.ui.window.close':
        resource_store.require_no_children(plan['window'], context=context)
    descriptor = {'operation': pending.operation, 'context': context, 'plan': plan, 'resources': resources}
    descriptor['sha256'] = canonical_sha256(descriptor)
    adapter = business_adapter(pending.operation)
    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings({'authoring_model_plan': plan, 'authoring_model_binding': descriptor})
        adapter.materialize(candidate)
        return candidate
    record = binding.store.apply_business_update(args.draft_id, task_authority=args.task_authority,
        expected_revision=args.expected_revision, schema_digest=operation_draft_schema_digest(pending.operation, detected_version),
        composer_digest=operation_composer_digest(pending.operation, detected_version), context=binding.context,
        update=update, event_type='settings.revised')
    return operation_draft_payload(args.command, record, offline=False, state_dir=args.state_dir, task_authority=args.task_authority)


def dispatch_authoring_resource(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    resource_store = AuthoringResourceStore(resolve_transaction_state_directory(args, env=env))
    with resource_store.lease():
        transaction_store = resolve_transaction_store(args, env=env)
        snapshot = transaction_store.load_snapshot(args.transaction_id)
        request = snapshot.preview.artifact['request']
        operation = request.get('arguments', {}).get('api')
        if operation not in MODEL_OPERATIONS:
            raise GatewayInputError('This transaction owns no Authoring creation resource')
        boundary = live_authoring_api_boundary(operation, command=args.command, live_info=live_info, common=common)
        if boundary is not None:
            return boundary
        events = [event for event in transaction_store.read_events(args.transaction_id) if event.get('event_type') == 'execution_completed']
        if len(events) != 1:
            raise GatewayInputError('Resource recovery requires exactly one sealed successful native execution; never repeat creation')
        execution = events[0].get('details', {}).get('dispatch_result', {})
        context = authoring_resource_context(args, env=env, connection=connection,
            detected_version=detected_version, live_info=live_info, dispatcher=dispatcher)
        result = creation_resource_receipt(request, execution, transaction_id=args.transaction_id, context=context, store=resource_store)
        return {'ok': True, 'status': 'owned_identity_recovered', **common,
            'transaction_id': args.transaction_id, 'executed': False, 'verified': False, 'agent_result': result}
