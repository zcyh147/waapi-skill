"""Copy-ready core actions for the current business Draft."""

from __future__ import annotations

from typing import Any, Mapping

from .gateway_copy import operation_draft_prefix_copy_binding
from .gateway_draft_continuation import DraftContinuation
from .metadata_discovery import MAX_METADATA_DISCOVERY_QUERIES
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS
from .source_control_business_contracts import SOURCE_CONTROL_SET_PROVIDER_URI
from .typed_operations import compound_business_child_operations


def project_setting_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_project_setting_plan_prefix = context.prefix("draft-declare-project-setting-plan")
    forbidden_inputs = context.forbidden_inputs
    object_bind_prefix = context.prefix("draft-bind-object")
    record = context.record
    role_object_binding = context.role_object_binding
    session = context.session
    roles = business_contract["binding"]["roles"]
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_project_setting_outcome",
            "gateway": "bound_objects_and_business_values_to_exact_waapi_preview",
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "native_curve_update_enum",
            "complete_request",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is not None and adapter.is_complete(session):
        return {
            **shared,
            "required_next_phase": "check_complete_project_setting_plan",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    declaration = {
        **operation_draft_prefix_copy_binding(
            declare_project_setting_plan_prefix,
            append_action=(
                "copy_verbatim_then_append_one_complete_project_setting_plan"
            ),
        ),
        "append_fields": business_contract["declaration"],
        "append": (
            [
                "--game-parameter-handle <bound-game-parameter-handle>",
                "--minimum <finite-number>",
                "--maximum <finite-number>",
                "--curve-update-outcome stretch|preserve-x",
            ]
            if record.operation == "ak.wwise.core.gameParameter.setRange"
            else [
                "--sound-handle <bound-sound-handle>",
                "--source-handle <bound-sound-source-handle>",
                "[--platform-name <exact-installed-platform-name>]",
            ]
        ),
        "submit_once": True,
        "native_request_input": "forbidden",
    }
    bound_roles = (
        set()
        if session is None
        else {
            row.get("role")
            for row in session.handles.as_dict()["objects"]
            if isinstance(row, Mapping) and isinstance(row.get("role"), str)
        }
    )
    next_role = next((role for role in roles if role not in bound_roles), None)
    if next_role is not None:
        role_binding = role_object_binding(next_role)
        if next_role == "game_parameter":
            exact_name = operation_draft_prefix_copy_binding(
                [
                    *object_bind_prefix,
                    "--role",
                    next_role,
                    "--exact-type-name",
                    "GameParameter",
                ]
            )
            exact_name["append"] = ["<exact-game-parameter-name>"]
            role_binding = {
                **role_binding,
                "by_exact_name": exact_name,
                "direct_query_before_binding": "forbidden",
                "selection_rule": (
                    "user_supplied_exact_game_parameter_name_uses_by_exact_name; "
                    "user_supplied_complete_path_uses_by_path_segments; "
                    "user_selected_guid_uses_by_id"
                ),
                "name_rule": (
                    "the_gateway_fixes_type_GameParameter_and_requires_one_"
                    "unique_exact_name_match"
                ),
            }
        return {
            **shared,
            "required_next_phase": "bind_next_project_setting_role",
            "object_binding": role_binding,
        }
    return {
        **shared,
        "required_next_phase": "declare_complete_project_setting_plan",
        "declaration": declaration,
    }


def source_control_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_source_control_plan_prefix = context.prefix("draft-declare-source-control-plan")
    forbidden_inputs = context.forbidden_inputs
    object_bind_prefix = context.prefix("draft-bind-object")
    record = context.record
    session = context.session
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_source_control_file_action",
            "gateway": (
                "live_roots_and_file_locators_to_exact_absolute_paths_and_preview"
            ),
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "native_absolute_path_for_project_or_originals_locator",
            "source_control_provider_credentials",
            "complete_request",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is not None and adapter.is_complete(session):
        return {
            **shared,
            "required_next_phase": "check_complete_source_control_plan",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    if record.operation == SOURCE_CONTROL_SET_PROVIDER_URI:
        return {**shared, "responsibility_split": {
            "agent": "explicit_safe_profile_label_and_provider_configuration_intent",
            "gateway": "private_file_proof_immutable_preview_and_protected_dispatch"},
            "required_next_phase": "declare_complete_source_control_plan",
            "declaration": {**operation_draft_prefix_copy_binding(declare_source_control_plan_prefix,
                append_action="copy_verbatim_then_append_disclosed_configured_profile_choice"),
                "append": ["--provider-profile", "configured"],
                "append_fields": business_contract["declaration"],
                "submit_once": True, "native_request_input": "forbidden"}}
    return {
        **shared,
        "required_next_phase": "declare_complete_source_control_plan",
        "declaration": {
            **operation_draft_prefix_copy_binding(
                declare_source_control_plan_prefix,
                append_action=(
                    "copy_verbatim_then_append_one_complete_source_control_plan"
                ),
            ),
            "append_fields": business_contract["declaration"],
            "file_locator_flags": {} if record.operation == SOURCE_CONTROL_SET_PROVIDER_URI else {
                "project-relative": "--project-file <exact-relative-path>",
                "originals-relative": "--originals-file <exact-relative-path>",
                "exact-user-path-under-io-root": [
                    "--exact-file <exact-absolute-path>",
                    "--io-root <exact-approved-absolute-root>",
                ],
            },
            **({"optional_object_file_binding": {
                **operation_draft_prefix_copy_binding(object_bind_prefix),
                "append": ["--object-id <chosen-exact-GUID>"],
                "alternative_selector": "--object-path-segment <literal-name> (repeat)",
                "purpose": "copy_returned_Object_Handle_to_a_disclosed_object_file_scope",
            }} if {"object_files", "object_moves"} & set(business_contract["declaration"]["optional_fields"]) else {}),
            "move_pair_flag": (
                "--move <project|originals|exact> <source-path> "
                "<project|originals|exact> <destination-path>"
            ),
            "stable_scalar_flags": {
                "commit_message": "--commit-message <exact-user-message>",
                "usage_scope": "--usage-scope <all|used|unused>",
                "originals_folder": "--originals-folder <exact-relative-folder>",
                "recursive": "--recursive | --no-recursive",
                "include_usage_objects": (
                    "--include-usage-objects | --no-usage-objects"
                ),
                "usage_outputs": "--usage-output <disclosed-business-output> (repeatable)",
                "max_results": "--max-results <1..1000>",
            },
            "submit_once": True,
            "native_request_input": "forbidden",
        },
    }


def core_project_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    base = context.base
    binding = context.binding
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_core_plan_prefix = context.prefix("draft-declare-core-plan")
    field_discover_prefix = context.prefix("draft-discover-fields")
    forbidden_inputs = context.forbidden_inputs
    record = context.record
    role_object_binding = context.role_object_binding
    session = context.session
    roles = business_contract["binding"]["roles"]

    def core_role_binding() -> dict[str, Any]:
        if len(roles) == 1:
            return {
                **role_object_binding(roles[0]),
                "repeat_until": (
                    "every_object_for_this_business_role_is_bound"
                ),
            }
        return {
            "role_routes": {
                role: role_object_binding(role) for role in roles
            },
            "selection_rule": (
                "choose_the_business_role_then_copy_only_its_"
                "Gateway_owned_binding_route"
            ),
            "result": (
                "copy_each_returned_handle_into_the_same_named_"
                "declaration_field"
            ),
        }

    core_field_types = business_contract["declaration"]["field_types"]
    needs_field_discovery = any(
        value_type in {"bound_field_handle", "bound_field_handle_list"}
        for value_type in core_field_types.values()
    )
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "native_field_name",
            "native_enum_token",
            "complete_request",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if record.operation == "ak.wwise.core.audio.setConversionPlugin":
        shared["type_discovery"] = {
            **operation_draft_prefix_copy_binding([*base, "draft-discover-types", *binding]),
            "append": ["--role", "conversion", "--meaning", "<requested-codec-name>"],
            "result": "copy_one_returned_type_candidate.handle_into_plugin_type_handle",
        }
    if session is not None and adapter.is_complete(session):
        return {
            **shared,
            "required_next_phase": "check_complete_core_plan",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    declaration = {
        **operation_draft_prefix_copy_binding(
            declare_core_plan_prefix,
            append_action=(
                "copy_verbatim_then_append_one_complete_core_business_plan"
            ),
        ),
        "append_fields": business_contract["declaration"],
        "submit_once": True,
        "native_request_input": "forbidden",
    }
    field_discovery = {
        **operation_draft_prefix_copy_binding(field_discover_prefix),
        "append": [
            "--object-handle",
            "<bound-field-owner-handle>",
            "[--platform <exact-user-requested-platform>]",
        ],
        "append_repeated": [
            "--meaning",
            "<user-facing-field-meaning>",
        ],
        "meaning_count": (
            f"1..{MAX_METADATA_DISCOVERY_QUERIES}_distinct_meanings"
        ),
        "result": (
            "copy_exactly_one_meaning_results[].candidates[].handle_"
            "per_requested_meaning"
        ),
        "token_input": "forbidden",
    }
    if session is None and roles:
        return {
            **shared,
            "required_next_phase": "bind_remaining_core_roles",
            "object_binding": core_role_binding(),
            "declaration": declaration,
            **(
                {"field_discovery": field_discovery}
                if needs_field_discovery
                else {}
            ),
        }
    return {
        **shared,
        "required_next_phase": "declare_complete_core_plan",
        **(
            {
                "object_binding": core_role_binding()
            }
            if roles
            else {}
        ),
        "declaration": declaration,
        **(
            {"field_discovery": field_discovery}
            if needs_field_discovery
            else {}
        ),
    }


def compound_undo_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    authority = context.authority
    base = context.base
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_undo_plan_prefix = context.prefix("draft-declare-undo-plan")
    forbidden_inputs = context.forbidden_inputs
    record = context.record
    session = context.session
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": business_contract["responsibility_split"],
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "child_call_handle",
            "child_schema_digest",
            "child_native_request",
            "action_ordering_grammar",
            "begin_group_call",
            "end_group_call",
            "cancel_group_call",
            "revision_arithmetic",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is not None and adapter.is_complete(session):
        return {
            **shared,
            "required_next_phase": "check_complete_compound_undo_plan",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    start_child_prefix = [
        *base,
        "draft-start-undo-child",
        record.draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        str(record.revision),
    ]
    return {
        **shared,
        "required_next_phase": "declare_ordered_checked_child_business_drafts",
        "start_child": {
            **operation_draft_prefix_copy_binding(start_child_prefix),
            "append": ["--operation <eligible-child-operation>"],
            "eligible_operations": sorted(
                compound_business_child_operations(record.version)
            ),
            "result": (
                "complete_the_returned_child_business_draft_until_its_"
                "compound_handoff;_never_preview_the_child"
            ),
        },
        "declaration": {
            **operation_draft_prefix_copy_binding(
                declare_undo_plan_prefix,
                append_action=(
                    "copy_verbatim_then_append_display_name_and_each_checked_"
                    "child_draft_in_user_requested_order"
                ),
            ),
            "append": [
                "--display-name <user-facing-Wwise-Undo-step-name>",
                "--child-draft <checked-child-draft-id> <its-task-authority> [--child-draft ...]",
            ],
            "failure_cancellation": business_contract["declaration"]["failure_cancellation"],
            "order_rule": "repeat_child_draft_in_exact_user_requested_execution_order",
            "order_ownership": {
                "business_sequence": "caller_owned_stable_business_value",
                "native_phase_dependencies": (
                    "gateway_owned_begin_then_business_sequence_then_end_"
                    "with_cancel_on_failure"
                ),
                "dependency_edges_input": "forbidden",
            },
            "child_prerequisite": (
                "each_child_is_a_current_revision_draft-check-passed_closed_"
                "business_draft_for_this_project_and_version_with_a_supported_"
                "business_outcome_verifier; generic_typed_children_are_"
                "prohibited_until_their_separate_interface_depth_migration"
            ),
            "submit_once": True,
            "native_request_input": "forbidden",
        },
    }
