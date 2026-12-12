"""Validate, discover and bind Authoring layouts and scoped views."""

from __future__ import annotations

import argparse
import re
from typing import Any, Mapping

from . import gateway_dispatch
from .authoring_layout import (
    LAYOUT_READS,
    LAYOUT_VERSIONS,
    MAX_LAYOUT_RESULT_BYTES,
    layout_identity_rows,
    layout_read_arguments,
    validate_layout_read_result,
)
from .authoring_layout_business import (
    LAYOUT_CLOSE_URI,
    LAYOUT_DOCK_URI,
    LAYOUT_GET_OR_CREATE_URI,
    LAYOUT_MUTATION_URIS,
    LAYOUT_RESET_URI,
    LAYOUT_SET_URI,
    LAYOUT_SPLITTER_URI,
    LAYOUT_UNDOCK_URI,
    layout_binding_descriptor,
)
from .authoring_layout_handles import LayoutHandleError, LayoutHandleStore
from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import (
    live_authoring_api_boundary,
    live_capability,
    unreflected_interface_payload,
)
from .gateway_config import (
    load_gateway_config,
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from .gateway_draft_binding import _open_business_binding
from .gateway_draft_view import operation_draft_payload
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_json_input import parse_json_object
from .gateway_reads import current_project
from .gateway_response import dispatch_call_summary
from .gateway_schema_binding import operation_draft_schema_digest
from .gateway_transaction_limits import layout_blueprint_terminal_budget
from .gateway_transport import GatewayConnection
from .layout_blueprint import validate_blueprint
from .metadata_cache import MetadataSessionIdentity
from .operation_composer import operation_composer_digest
from .operation_drafts import OperationDraftStore


def preflight_layout_blueprint(args: argparse.Namespace) -> None:
    """Validate the bounded layout declaration before connecting."""

    if args.blueprint is not None:
        try:
            validate_blueprint(parse_json_object(args.blueprint, '--blueprint', max_document_bytes=256 * 1024))
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc


def preflight_layout_read(args: argparse.Namespace, *, env: Mapping[str, str]) -> None:
    try:
        if args.command == "layout-inspect":
            layout_read_arguments("contents", args.layout_name)
        elif args.subject in {"rectangle", "frontend"}:
            expected = args.element_handle if args.subject == "rectangle" else args.view_handle
            other = args.view_handle if args.subject == "rectangle" else args.element_handle
            if not isinstance(expected, str) or not re.fullmatch(r"lh1-[0-9a-f]{32}", expected) or other is not None or args.layout_name is not None:
                raise ValueError("Scoped layout read requires only its Gateway-issued identity handle")
        else:
            if args.element_handle is not None or args.view_handle is not None:
                raise ValueError("This layout read does not accept an identity handle")
            layout_read_arguments(args.subject, args.layout_name)
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    configured_version = load_gateway_config(env).config.wwise_version
    if configured_version is not None and configured_version not in LAYOUT_VERSIONS:
        raise GatewayInputError("Layout reads require Wwise 2024.1 or 2025.1 Authoring; absent from the exact older native catalogs")


def read_layout_observation(subject: str, native_args: Mapping[str, Any], *,
    dispatcher: WwiseDispatcher, connection: GatewayConnection, version: str) -> Any:
    result = gateway_dispatch.dispatch(dispatcher, LAYOUT_READS[subject], connection=connection, version=version,
        args=native_args, options={}, operation_timeout=10, result_limit_bytes=MAX_LAYOUT_RESULT_BYTES)
    if not result.get('ok'):
        raise GatewayResultShapeError('Bounded layout identity observation failed',
            error_code='LAYOUT_IDENTITY_READ_FAILED', details={'call': dispatch_call_summary(result)})
    raw = result.get('result')
    try:
        validate_layout_read_result(subject, raw)
    except ValueError as exc:
        raise GatewayResultShapeError(str(exc), error_code='INVALID_LAYOUT_READ_RESULT',
            details={'native_observation': raw, 'business_arrangement_verified': False}) from exc
    return raw


def layout_identity_context(args: argparse.Namespace, *, env: Mapping[str, str],
    connection: GatewayConnection, detected_version: str, live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher, project: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if project is None:
        project, _ = current_project(dispatcher, connection=connection, version=detected_version)
    try:
        from wwise_waapi.authoring_layout import PINNED_SHA256
        identity = MetadataSessionIdentity.from_live_context(endpoint=connection.url,
            live_info=live_info, project=project, resource_digest=PINNED_SHA256[detected_version])
    except ValueError as exc:
        raise GatewayInputError('Layout identities require exact live session/process/build/project facts: ' + str(exc)) from exc
    return {'session': identity.as_dict(), 'configuration': selected_connection_binding(env),
            'project_path': project['path']}


def resolve_layout_identity(handle: str, *, role: str, context: Mapping[str, Any],
    args: argparse.Namespace, env: Mapping[str, str], connection: GatewayConnection,
    version: str, dispatcher: WwiseDispatcher,
    observations: dict[tuple[str, str], Any] | None = None) -> dict[str, Any]:
    try:
        record = LayoutHandleStore(resolve_transaction_state_directory(args, env=env)).resolve(
            handle, context=context, role=role)
        subject = 'instances' if role == 'view' else 'contents'
        name = record['layout_name']
        if observations is None:
            observations = {}
        key = (subject, name)
        if key not in observations:
            observations[key] = read_layout_observation(subject, {'name': name}, dispatcher=dispatcher,
                connection=connection, version=version)
        raw = observations[key]
        if role == 'layout':
            found = raw == record['observation']
        else:
            elements, views = layout_identity_rows(raw if role == 'element' else {},
                raw if role == 'view' else {'viewInstances': []})
            found = any(row['native_id'] == record['native_id'] and row['observation'] == record['observation']
                for row in (views if role == 'view' else elements))
        if not found:
            raise LayoutHandleError('Layout identity is stale or changed; inspect the layout again')
        return record
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc


def dispatch_layout_inspect(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    boundary = live_authoring_api_boundary(LAYOUT_READS['contents'], command=args.command, live_info=live_info, common=common)
    if boundary is not None:
        return boundary
    if detected_version not in LAYOUT_VERSIONS:
        return unreflected_interface_payload(LAYOUT_READS['contents'], detected_version, command=args.command, common=common)
    context = layout_identity_context(args, env=env, connection=connection,
        detected_version=detected_version, live_info=live_info, dispatcher=dispatcher)
    layout = read_layout_observation('contents', {'name': args.layout_name}, dispatcher=dispatcher,
        connection=connection, version=detected_version)
    instances = read_layout_observation('instances', {'name': args.layout_name}, dispatcher=dispatcher,
        connection=connection, version=detected_version)
    workspace = layout.get('Layout')
    if not isinstance(workspace, Mapping) or not isinstance(workspace.get('Name'), str):
        raise GatewayInputError('Layout contents are unavailable; no identity handles issued')
    # The lookup name selects getLayout; serialized Layout.Name is a separate
    # workspace name (the matching SDK documents divergent values). Retain
    # that exact observed document in the capability, without equating names.
    try:
        elements, views = layout_identity_rows(layout, instances)
        store = LayoutHandleStore(resolve_transaction_state_directory(args, env=env))
        layout_handle = store.issue(context=context, layout_name=args.layout_name, role='layout',
            native_id=args.layout_name, observation=layout)
        def issue(rows: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
            return [{'handle': store.issue(context=context, layout_name=args.layout_name, role=role,
                native_id=row['native_id'], observation=row['observation']), 'kind': row['kind'],
                **({'location': row['location'], 'name': row['observation'].get('Name')} if role == 'element'
                   else {'display_name': row['observation'].get('viewDisplayName'),
                         'docked': row['observation'].get('viewIsDocked')})}
                for row in rows]
        element_handles, view_handles = issue(elements, 'element'), issue(views, 'view')
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    projection = {'layout_name': args.layout_name, 'workspace_name': workspace['Name'],
                  'layout_handle': layout_handle,
                  'elements': element_handles, 'views': view_handles}
    return {**common, 'ok': True, 'status': 'ok', 'complete': True, 'truncated': False,
            **projection, 'identity_lifetime_seconds': 900, 'agent_result': projection}


def dispatch_layout_read(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    api = LAYOUT_READS[args.subject]
    boundary = live_authoring_api_boundary(
        api, command=args.command, live_info=live_info, common=common,
    )
    if boundary is not None:
        return boundary
    if detected_version not in LAYOUT_VERSIONS:
        return unreflected_interface_payload(api, detected_version, command=args.command, common=common)
    capability = live_capability(detected_version, api, live_info=live_info)
    if capability.execution_contract.get("route") != "bounded_call" or args.command not in capability.gateway_commands:
        raise GatewayInputError("Layout read is not bound to its packaged closed route")
    native_id = None
    if args.subject in {'rectangle', 'frontend'}:
        context = layout_identity_context(args, env=env, connection=connection,
            detected_version=detected_version, live_info=live_info, dispatcher=dispatcher)
        role = 'element' if args.subject == 'rectangle' else 'view'
        handle = args.element_handle if role == 'element' else args.view_handle
        record = resolve_layout_identity(handle, role=role, context=context, args=args, env=env,
            connection=connection, version=detected_version, dispatcher=dispatcher)
        native_id = record['native_id']
    native_args = layout_read_arguments(args.subject, args.layout_name, native_id)
    result = gateway_dispatch.dispatch(
        dispatcher, api, connection=connection, version=detected_version,
        args=native_args, options={}, operation_timeout=10,
        result_limit_bytes=MAX_LAYOUT_RESULT_BYTES,
    )
    if not result.get("ok"):
        return {**common, "ok": False, "status": "error", "api_attempted": api,
                "call": dispatch_call_summary(result)}
    raw = result.get("result")
    try:
        observation = validate_layout_read_result(args.subject, raw)
    except ValueError as exc:
        raise GatewayResultShapeError(str(exc), error_code="INVALID_LAYOUT_READ_RESULT",
            details={"api": api, "call": dispatch_call_summary(result),
                     "native_observation": raw, "business_arrangement_verified": False}) from exc
    return {**common, "ok": True, "status": "ok", "api_attempted": api,
            "complete": True, "truncated": False, "result": raw,
            "observation": observation, "call": dispatch_call_summary(result),
            "agent_result": raw}


def dispatch_business_layout_plan(args: argparse.Namespace, *, env: Mapping[str, str],
    connection: GatewayConnection, detected_version: str, live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher, common: Mapping[str, Any]) -> dict[str, Any]:
    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(args.draft_id, task_authority=args.task_authority)
    if pending.operation not in LAYOUT_MUTATION_URIS:
        raise GatewayInputError('This Draft does not expose a layout business plan')
    boundary = live_authoring_api_boundary(pending.operation, command=args.command, live_info=live_info, common=common)
    if boundary is not None:
        return boundary
    binding = _open_business_binding(args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher)
    adapter = business_adapter(binding.record.operation)
    context = layout_identity_context(args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher, project=binding.project)
    layout_observations: dict[tuple[str, str], Any] = {}
    identity = resolve_layout_identity(args.layout_handle, role='layout', context=context, args=args,
        env=env, connection=connection, version=detected_version, dispatcher=dispatcher, observations=layout_observations)
    plan = {'layout_handle': args.layout_handle}
    reset_request = None
    if pending.operation == LAYOUT_RESET_URI:
        selected = []
        if len(args.reset_layout_handle) > 32:
            raise GatewayInputError('Reset selection exceeds the disclosed 32-handle Gateway resource ceiling')
        for handle in args.reset_layout_handle:
            record = resolve_layout_identity(handle, role='layout', context=context, args=args,
                env=env, connection=connection, version=detected_version, dispatcher=dispatcher, observations=layout_observations)
            selected.append(layout_binding_descriptor(record))
        reset_request = {'scope': args.reset_scope, 'layouts': selected}
        plan.update(reset_scope=args.reset_scope, reset_layout_handles=list(args.reset_layout_handle))
    elif args.reset_scope is not None or args.reset_layout_handle:
        raise GatewayInputError('Reset selection choices belong only to reset-layouts')
    if pending.operation == LAYOUT_SET_URI:
        plan['new_layout_name'] = args.new_layout_name
    elif args.new_layout_name is not None:
        raise GatewayInputError('--new-layout-name belongs only to temporary layout registration')
    blueprint = None
    if args.blueprint is not None:
        if pending.operation != LAYOUT_SET_URI:
            raise GatewayInputError('Nested blueprint belongs only to temporary layout registration')
        blueprint = validate_blueprint(parse_json_object(args.blueprint, '--blueprint', max_document_bytes=256 * 1024))
        plan['blueprint'] = blueprint
    view_request = None
    if pending.operation == LAYOUT_GET_OR_CREATE_URI:
        view_request = {'view_type': args.view_type}
        for field in ('initial_x', 'initial_y'):
            if getattr(args, field) is not None:
                view_request[field] = getattr(args, field)
        plan.update(view_request)
    elif args.view_type is not None or args.initial_x is not None or args.initial_y is not None:
        raise GatewayInputError('View type and initial coordinates belong only to get-or-create-view')
    view_identity = None
    if pending.operation in {LAYOUT_CLOSE_URI, LAYOUT_UNDOCK_URI, LAYOUT_DOCK_URI}:
        view_identity = resolve_layout_identity(args.view_handle, role='view', context=context, args=args,
            env=env, connection=connection, version=detected_version, dispatcher=dispatcher, observations=layout_observations)
        if view_identity['layout_name'] != identity['layout_name']:
            raise GatewayInputError('View and layout handles must identify the same layout')
        plan['view_handle'] = args.view_handle
    elif args.view_handle is not None:
        raise GatewayInputError('--view-handle belongs only to a scoped view mutation')
    position_request = None
    if pending.operation == LAYOUT_UNDOCK_URI:
        position_request = {field: getattr(args, field) for field in ('position_x', 'position_y') if getattr(args, field) is not None}
        plan.update(position_request)
    elif args.position_x is not None or args.position_y is not None:
        raise GatewayInputError('Floating positions belong only to the undock-view plan')
    target_identity = None
    dock_request = None
    if pending.operation == LAYOUT_DOCK_URI:
        target_identity = resolve_layout_identity(args.target_element_handle, role='element', context=context, args=args,
            env=env, connection=connection, version=detected_version, dispatcher=dispatcher, observations=layout_observations)
        dock_request = {'dock_side': args.dock_side}
        plan.update(target_element_handle=args.target_element_handle, **dock_request)
    elif args.target_element_handle is not None or args.dock_side is not None:
        raise GatewayInputError('Target element and docking side belong only to dock-view')
    splitter_identity = None
    splitter_request = None
    if pending.operation == LAYOUT_SPLITTER_URI:
        splitter_identity = resolve_layout_identity(args.splitter_handle, role='element', context=context, args=args,
            env=env, connection=connection, version=detected_version, dispatcher=dispatcher, observations=layout_observations)
        splitter_request = {'pixel_delta': args.pixel_delta}
        plan.update(splitter_handle=args.splitter_handle, **splitter_request)
    elif args.splitter_handle is not None or args.pixel_delta is not None:
        raise GatewayInputError('Splitter identity and pixel displacement belong only to move-splitter')
    settings = {'authoring_layout_plan': plan,
                'authoring_layout_binding': layout_binding_descriptor(identity,
                    registration_name=args.new_layout_name if pending.operation == LAYOUT_SET_URI else None,
                    view_request=view_request, view_identity=view_identity, position_request=position_request,
                    target_identity=target_identity, dock_request=dock_request,
                    splitter_identity=splitter_identity, splitter_request=splitter_request, blueprint=blueprint,
                    reset_request=reset_request)}
    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings(settings)
        materialized = adapter.materialize(candidate)
        layout_blueprint_terminal_budget(materialized)
        return candidate
    record = binding.store.apply_business_update(args.draft_id, task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(binding.record.operation, detected_version),
        composer_digest=operation_composer_digest(binding.record.operation, detected_version),
        context=binding.context, update=update, event_type='settings.revised')
    return operation_draft_payload(args.command, record, offline=False, state_dir=args.state_dir,
        task_authority=args.task_authority)
