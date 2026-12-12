"""Materialize Authoring Drafts through the canonical Operation Registry parser."""

from __future__ import annotations

from typing import Any, Mapping

from .authoring_model_business import compile_model_plan
from .authoring_layout_business import (
    LAYOUT_CLOSE_URI, LAYOUT_DOCK_URI, LAYOUT_GET_OR_CREATE_URI, LAYOUT_RESET_URI,
    LAYOUT_SET_URI, LAYOUT_SPLITTER_URI, LAYOUT_UNDOCK_URI, layout_business_contract_data,
    native_dock_side, native_position_request, native_splitter_request, native_view_request,
    registration_layout, reset_native_args, validate_layout_binding, validate_new_layout_name,
)


def materialize_model_business(operation: str, session: Any) -> Mapping[str, Any]:
    from .operation_registry import parse_operation_request
    if set(session.settings) != {'authoring_model_plan', 'authoring_model_binding'}:
        raise ValueError('Submit the complete disclosed Authoring model/window plan')
    binding = session.settings['authoring_model_binding']
    args = compile_model_plan(operation, session.context.wwise_version,
        session.settings['authoring_model_plan'], binding['resources'])
    request = {'contract': 'waapi-skill.operation-request/v1', 'operation': 'waapi.call', 'version': session.context.wwise_version,
               'arguments': {'api': operation, 'args': args, 'options': {}, 'model_binding': binding}}
    parse_operation_request(request, expected_version=session.context.wwise_version)
    return request


def materialize_layout_business_request(operation: str, session: Any) -> Mapping[str, Any]:
    from .operation_registry import parse_operation_request
    contract = layout_business_contract_data(operation, session.context.wwise_version)
    if set(session.settings) != {'authoring_layout_plan', 'authoring_layout_binding'}:
        raise ValueError('Submit the complete disclosed layout business plan')
    plan = session.settings['authoring_layout_plan']
    binding = validate_layout_binding(session.settings['authoring_layout_binding'])
    if (not isinstance(plan, Mapping) or not set(contract['declaration']['required_fields']) <= set(plan)
            or not set(plan) <= set(contract['declaration']['public_fields']) or plan['layout_handle'] != binding['handle']):
        raise ValueError('Layout plan requires the exact discovered layout handle')
    native_args = {'name': binding['layout_name']}
    if operation == LAYOUT_RESET_URI:
        reset = binding.get('reset_request')
        if (not isinstance(reset, Mapping) or plan['reset_scope'] != reset['scope']
                or plan.get('reset_layout_handles', []) != [row['handle'] for row in reset['layouts']]):
            raise ValueError('Reset declaration differs from its exact discovered selection binding')
        native_args = reset_native_args(reset)
    elif operation == LAYOUT_SET_URI:
        name = validate_new_layout_name(plan['new_layout_name'])
        if name != binding.get('registration_name'):
            raise ValueError('New layout name differs from the Gateway-owned declaration binding')
        if plan.get('blueprint') != binding.get('layout_blueprint'):
            raise ValueError('Nested blueprint differs from its Gateway-owned declaration binding')
        native_args = {'name': name, 'layout': registration_layout(binding)}
    elif operation == LAYOUT_GET_OR_CREATE_URI:
        view_request = {key: value for key, value in plan.items() if key != 'layout_handle'}
        if binding.get('view_request') != view_request:
            raise ValueError('View declaration differs from its Gateway-owned binding')
        native_args = native_view_request(view_request)
    elif operation == LAYOUT_SPLITTER_URI:
        if (plan['splitter_handle'] != binding.get('splitter_identity', {}).get('handle')
                or {'pixel_delta': plan['pixel_delta']} != binding.get('splitter_request')):
            raise ValueError('Splitter declaration differs from its scoped identity and displacement binding')
        native_args = {'id': binding['splitter_identity']['native_id'], **native_splitter_request(binding['splitter_request'])}
    elif operation in {LAYOUT_CLOSE_URI, LAYOUT_UNDOCK_URI, LAYOUT_DOCK_URI}:
        view = binding.get('view_identity', {})
        if plan['view_handle'] != view.get('handle'):
            raise ValueError('View declaration differs from its Gateway-owned discovered identity')
        native_args = {'viewID': view['native_id']}
        if operation == LAYOUT_UNDOCK_URI:
            position = {key: value for key, value in plan.items() if key not in {'layout_handle', 'view_handle'}}
            if position != binding.get('position_request'):
                raise ValueError('Floating position differs from its Gateway-owned declaration binding')
            native_args.update(name=binding['layout_name'], **native_position_request(position))
        elif operation == LAYOUT_DOCK_URI:
            if (plan['target_element_handle'] != binding.get('target_identity', {}).get('handle')
                    or {'dock_side': plan['dock_side']} != binding.get('dock_request')):
                raise ValueError('Dock declaration differs from its exact target/side binding')
            native_args.update(name=binding['layout_name'], targetID=binding['target_identity']['native_id'],
                side=native_dock_side(binding['dock_request']))
    request = {'contract': 'waapi-skill.operation-request/v1', 'version': session.context.wwise_version,
        'operation': 'waapi.call', 'arguments': {'api': operation, 'args': native_args,
            'options': {}, 'layout_binding': binding}}
    parse_operation_request(request, expected_version=session.context.wwise_version)
    return request
