"""Copy-ready fields actions for the current business Draft."""

from __future__ import annotations

from typing import Any

from .gateway_copy import operation_draft_prefix_copy_binding
from .gateway_draft_continuation import DraftContinuation
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS


def field_change_next_action(context: DraftContinuation) -> dict[str, Any]:
    base = context.base
    binding = context.binding
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_field_change_prefix = context.prefix("draft-declare-field-change")
    declare_rtpc_prefix = context.prefix("draft-declare-rtpc")
    field_discover_prefix = context.prefix("draft-discover-fields")
    forbidden_inputs = context.forbidden_inputs
    object_binding = context.object_binding
    record = context.record
    session = context.session
    if record.operation == "object.setRTPC":
        handle_state = session.handles.as_dict()
        bound_objects = handle_state["objects"]
        bound_fields = handle_state["fields"]
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_high_level_business_facts",
                "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "property_token",
                "rtpc_list_row",
                "native_curve_fragment",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
            "new_control_input": {
                "type_discovery": {**operation_draft_prefix_copy_binding([*base, "draft-discover-types", *binding]),
                    "append": ["--role", "object", "--meaning", "<LFO, Envelope, or Time Modulator meaning>"]},
                "field_discovery": {**operation_draft_prefix_copy_binding(field_discover_prefix),
                    "append": ["--type-handle", "<selected-Modulator-Type-Handle>", "--meaning", "<requested-property-meaning>"]},
                "declaration": {**operation_draft_prefix_copy_binding(declare_rtpc_prefix),
                    "append": ["--object-handle", "<bound-owner>", "--field-handle", "<RTPC-property-Field-Handle>",
                        "--new-control-input-kind", "<selected-Modulator-Type-Handle>", "--new-control-input-name", "<requested-name>",
                        "[--new-control-input-notes <requested-input-notes>]", "[--new-control-input-field-value <class-Field-Handle> <typed-value>]...",
                        "--point", "<x>", "<y>", "<shape>", "[--point <x> <y> <shape>]..."]},
            },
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
        if not bound_fields:
            discovery = {
                **operation_draft_prefix_copy_binding(field_discover_prefix),
                "append": [
                    "--object-handle",
                    "<bound-rtpc-owner-handle>",
                    "--meaning",
                    "<user-facing-rtpc-property-meaning>",
                ],
                "result": "copy_one_returned_property_candidate.handle",
                "token_input": "forbidden",
            }
            return {
                **shared,
                "required_next_phase": "discover_rtpc_property_for_bound_object",
                "field_discovery": discovery,
            }
        if len(bound_objects) < 2:
            return {
                **shared,
                "required_next_phase": "bind_rtpc_control_input",
                "object_binding": {
                    **object_binding,
                    "use_only_for": ["control_input"],
                },
            }
        return {
            **shared,
            "required_next_phase": "declare_complete_rtpc_curve",
            "declaration": {
                **operation_draft_prefix_copy_binding(declare_rtpc_prefix),
                "append": [
                    "--object-handle",
                    "<bound-rtpc-owner-handle>",
                    "--field-handle",
                    "<selected-property-handle>",
                    "--control-input-handle",
                    "<bound-control-input-handle>",
                    "--point",
                    "<x>",
                    "<y>",
                    "<Wwise-shape>",
                    "[--point <x> <y> <Wwise-shape>]...",
                    "[--mode add-only|add-or-update]",
                    "[--notes <exact-user-notes>]",
                ],
                "submit_once": True,
            },
        }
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
    handle_state = session.handles.as_dict()
    bound_objects = handle_state["objects"]
    bound_fields = handle_state["fields"]
    field_discovery = {
        **operation_draft_prefix_copy_binding(field_discover_prefix),
        "append": [
            "--object-handle",
            "<bound-target-object-handle>",
            "--meaning",
            "<user-facing-field-meaning>",
            "[--platform <exact-user-requested-platform>]",
        ],
        "result": "copy_one_returned_field_candidate.handle",
        "token_input": "forbidden",
        "refine_only_when": "returned_candidates_do_not_identify_user_intent",
    }
    declaration_prefix = {
        **operation_draft_prefix_copy_binding(
            declare_field_change_prefix
        ),
        "submit_once": True,
    }
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "property_token",
            "reference_token",
            "field_scope",
            "field_wire_type",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if not bound_fields:
        return {
            **shared,
            "required_next_phase": "discover_field_for_bound_object",
            "field_discovery": field_discovery,
        }
    if record.operation == "object.setReference" and len(bound_objects) < 2:
        clear_declaration = {
            **declaration_prefix,
            "append": [
                "--object-handle",
                "<bound-source-object-handle>",
                "--field-handle",
                "<selected-field-handle>",
                "--clear-reference",
            ],
        }
        return {
            **shared,
            "required_next_phase": "choose_clear_or_bind_reference_target",
            "decision": {
                "clear": clear_declaration,
                "set_target": "bind_the_exact_reference_target_then_read_next_response",
            },
            "object_binding": {
                **object_binding,
                "use_only_for": ["reference_target"],
            },
        }
    if record.operation == "object.setProperty":
        declaration_append = [
            "--object-handle",
            "<bound-source-object-handle>",
            "--field-handle",
            "<selected-field-handle>",
            "--business-value",
            "<user-requested-business-value>",
        ]
    elif record.operation == "object.setReference":
        declaration_append = [
            "--object-handle",
            "<bound-source-object-handle>",
            "--field-handle",
            "<selected-field-handle>",
            "--target-handle",
            "<bound-reference-target-handle>",
        ]
    else:
        declaration_append = [
            "--object-handle",
            "<bound-source-object-handle>",
            "--field-handle",
            "<selected-field-handle>",
            "--link-state",
            "<linked-or-unlinked>",
        ]
    return {
        **shared,
        "required_next_phase": "declare_complete_field_change",
        "declaration": {
            **declaration_prefix,
            "append": declaration_append,
        },
    }
