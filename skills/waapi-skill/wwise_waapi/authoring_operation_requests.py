"""Materialize Authoring Drafts through the canonical Operation Registry parser."""

from __future__ import annotations

from typing import Any, Mapping

from .authoring_model_business import compile_model_plan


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
