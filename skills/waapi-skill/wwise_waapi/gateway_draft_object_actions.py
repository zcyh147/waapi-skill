"""Copy-ready object actions for the current business Draft."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .business_declaration_state import BusinessDeclarationSession
from .gateway_copy import operation_draft_prefix_copy_binding
from .gateway_draft_continuation import DraftContinuation
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS


def _object_lifecycle_handles_by_role(
    session: BusinessDeclarationSession,
    roles: Sequence[str],
) -> dict[str, str]:
    """Return Draft-owned lifecycle handles without exposing them as inputs."""

    object_rows = session.handles.as_dict()["objects"]
    handles_by_role = {
        row["role"]: row["handle"]
        for row in object_rows
        if isinstance(row, Mapping)
        and isinstance(row.get("role"), str)
        and isinstance(row.get("handle"), str)
    }
    if (
        len(roles) == 1
        and len(object_rows) == 1
        and roles[0] not in handles_by_role
        and isinstance(object_rows[0], Mapping)
        and isinstance(object_rows[0].get("handle"), str)
    ):
        handles_by_role[roles[0]] = object_rows[0]["handle"]
    return handles_by_role


def lifecycle_next_action(context: DraftContinuation) -> dict[str, Any]:
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_object_change_prefix = context.prefix("draft-declare-object-change")
    forbidden_inputs = context.forbidden_inputs
    object_binding = context.object_binding
    record = context.record
    role_object_binding = context.role_object_binding
    session = context.session
    roles = list(business_contract["binding"]["roles"])

    def lifecycle_object_binding(next_role: str) -> dict[str, Any]:
        result = (
            role_object_binding(next_role)
            if len(roles) > 1
            else dict(object_binding)
        )
        result["result"] = (
            "gateway_stores_the_bound_role;_do_not_copy_the_handle_into_"
            "the_declaration"
        )
        result["role_assignment"] = (
            "the_Gateway-owned_route_fixes_the_role_and_the_Draft_keeps_"
            "the_returned_handle"
            if len(roles) > 1
            else "the_Draft_keeps_the_single_returned_handle"
        )
        return result

    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_object_lifecycle_outcome",
            "gateway": (
                "bound_objects_and_business_values_to_exact_waapi_preview"
            ),
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "native_request",
            "native_object_identity",
            "object_handle",
            "parent_handle",
            "request_fragment",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is None:
        return {
            **shared,
            "required_next_phase": "bind_next_object_lifecycle_role",
            "object_binding": lifecycle_object_binding(roles[0]),
        }
    handles_by_role = _object_lifecycle_handles_by_role(session, roles)
    if session.declarations:
        return {
            **shared,
            "required_next_phase": "check_complete_business_declaration",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    next_role = next(
        (role for role in roles if role not in handles_by_role),
        None,
    )
    if next_role is not None:
        return {
            **shared,
            "required_next_phase": "bind_next_object_lifecycle_role",
            "object_binding": lifecycle_object_binding(next_role),
        }
    declaration_append: list[str] = []
    if record.operation == "object.setName":
        declaration_append.extend(["--new-name", "<exact-new-name>"])
    elif record.operation == "object.setNotes":
        declaration_append.extend(["--notes", "<exact-notes>"])
    optional_fields = business_contract["declaration"]["optional_fields"]
    if "name_conflict" in optional_fields:
        declaration_append.append("[--name-conflict fail|rename|replace]")
    if "add_to_source_control" in optional_fields:
        declaration_append.append(
            "[--add-to-source-control|--no-add-to-source-control]"
        )
    if "check_out_from_source_control" in optional_fields:
        declaration_append.append(
            "[--check-out-from-source-control|--no-check-out-from-source-control]"
        )
    if "verify_saved_source" in optional_fields:
        declaration_append.append("[--verify-saved-source|--no-verify-saved-source]")
    return {
        **shared,
        "required_next_phase": "declare_complete_object_change",
        "declaration": {
            **operation_draft_prefix_copy_binding(
                declare_object_change_prefix,
                append_action=(
                    "copy_verbatim_then_append_only_the_disclosed_business_values"
                ),
            ),
            "append": declaration_append,
            "opaque_handles_inferred_from_bound_roles": True,
            "submit_once": True,
        },
    }


def initial_binding_next_action(context: DraftContinuation) -> dict[str, Any]:
    business_contract = context.business_contract
    forbidden_inputs = context.forbidden_inputs
    object_binding = context.object_binding
    role_declaration = context.adapter.role_declaration
    role_object_binding = context.role_object_binding
    if role_declaration is not None:
        next_role = role_declaration.roles[0]
        return {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "required_next_phase": "bind_remaining_switch_assignment_roles",
            "responsibility_split": {
                "agent": "natural_language_to_closed_high_level_business_facts",
                "gateway": (
                    "business_facts_to_exact_waapi_request_and_execution_plan"
                ),
            },
            "business_contract": business_contract,
            "object_binding": role_object_binding(next_role),
            "forbidden_inputs": [
                *forbidden_inputs,
                *role_declaration.forbidden_inputs,
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
        }
    return {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "required_next_phase": "bind_existing_business_object",
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "object_binding": object_binding,
        "forbidden_inputs": forbidden_inputs,
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }


def assignment_next_action(context: DraftContinuation) -> dict[str, Any]:
    base = context.base
    binding = context.binding
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    forbidden_inputs = context.forbidden_inputs
    role_declaration = context.adapter.role_declaration
    role_object_binding = context.role_object_binding
    session = context.session
    bound_count = len(session.handles.as_dict()["objects"])
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            *role_declaration.forbidden_inputs,
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session.declarations:
        return {
            **shared,
            "required_next_phase": "check_complete_business_declaration",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
    }
    if bound_count < len(role_declaration.roles):
        next_role = role_declaration.roles[bound_count]
        return {
            **shared,
            "required_next_phase": "bind_remaining_switch_assignment_roles",
            "object_binding": role_object_binding(next_role),
        }
    return {
        **shared,
        "required_next_phase": "declare_complete_switch_assignment",
        "declaration": {
            **operation_draft_prefix_copy_binding(
                [*base, role_declaration.command, *binding]
            ),
            "append": list(role_declaration.continuation_argv),
            "submit_once": True,
        },
    }


def object_change_next_action(context: DraftContinuation) -> dict[str, Any]:
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_object_change_prefix = context.prefix("draft-declare-object-change")
    forbidden_inputs = context.forbidden_inputs
    object_binding = context.object_binding
    session = context.session
    if session.declarations:
        return {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "required_next_phase": "check_complete_business_declaration",
            "business_contract": business_contract,
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
            "forbidden_inputs": forbidden_inputs,
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
    return {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "required_next_phase": (
            "bind_remaining_business_objects_then_declare_complete_object_change"
            if len(session.handles.as_dict()["objects"])
            < len(business_contract["binding"]["roles"])
            else "declare_complete_object_change"
        ),
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "object_binding": object_binding,
        "declaration": {
            **operation_draft_prefix_copy_binding(
                declare_object_change_prefix
            ),
            "append_fields": business_contract["declaration"],
            "submit_once": True,
        },
        "forbidden_inputs": forbidden_inputs,
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
