"""Copy-ready graph actions for the current business Draft."""

from __future__ import annotations

from typing import Any

from .business_declarations import SUPPORTED_BUSINESS_KINDS
from .documented_list_fields import discovery_contract as documented_list_discovery_contract
from .gateway_copy import operation_draft_exact_copy_binding, operation_draft_prefix_copy_binding
from .gateway_draft_batch import (
    OBJECT_SET_BATCH_FIELD_SELECTION_RULE,
    OBJECT_SET_BUSINESS_BATCH_MAX_ROWS,
)
from .gateway_draft_continuation import DraftContinuation
from .metadata_discovery import MAX_METADATA_DISCOVERY_QUERIES
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS


def graph_next_action(context: DraftContinuation) -> dict[str, Any]:
    base = context.base
    binding = context.binding
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    configure_prefix = context.prefix("draft-business-configure")
    field_discover_prefix = context.prefix("draft-discover-fields")
    forbidden_inputs = context.forbidden_inputs
    object_binding = context.object_binding
    record = context.record
    session = context.session
    if record.operation == "object.createPlugin":
        return plugin_next_action(context)
    if record.operation == "object.set":
        return graph_batch_next_action(context)
    type_discover_prefix = [*base, "draft-discover-types", *binding]
    declaration_prefix = [*base, "draft-declare-new", *binding]
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "object_binding": object_binding,
        "forbidden_inputs": [
            *forbidden_inputs,
            "native_object_type",
            "plugin_class_id",
            "recursive_request_fragment",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    type_discovery = {
        **operation_draft_prefix_copy_binding(type_discover_prefix),
        "append": [
            "--meaning",
            "<user-facing-object-kind>",
            "--role",
            "object",
        ],
        "use_when": "requested_kind_is_not_one_disclosed_stable_semantic_kind",
        "result": "copy_one_returned_type_candidate.handle",
        "native_type_input": "forbidden",
        "class_id_input": "forbidden",
    }
    declare = {
        **operation_draft_prefix_copy_binding(declaration_prefix),
        "append": [
            "--declaration-id",
            "<task-local-id>",
            "--parent-handle",
            "<bound-or-planned-parent-handle>",
            "--name",
            "<requested-object-name>",
            "--kind",
            "<stable-semantic-kind-or-selected-type-handle>",
            "[--field <stable-business-field> <business-value>]...",
        ],
        "task_local_id": "bounded_unique_not_business_data",
        "planned_child_result": "copy_returned_declaration.result_handle",
    }
    field_discovery = {
        **operation_draft_prefix_copy_binding(field_discover_prefix),
        "scope_decision": {
            "stable_semantic_kind": [
                "--semantic-kind",
                "<disclosed-stable-semantic-kind>",
            ],
            "discovered_type": [
                "--type-handle",
                "<selected-type-handle>",
            ],
        },
        "documented_lists": documented_list_discovery_contract(),
        "append_repeated": [
            "--meaning",
            "<user-facing-field-meaning>",
        ],
        "meaning_count": (
            f"1..{MAX_METADATA_DISCOVERY_QUERIES}_distinct_meanings"
        ),
        "use_only_when": "the_user_requested_custom_properties_or_references",
        "token_input": "forbidden",
    }
    configure = {
        **operation_draft_prefix_copy_binding(configure_prefix),
        "append": [
            "[--name-conflict fail|rename|merge|replace]",
            "[--replace-owner-handle <bound-existing-owner-handle>]",
            "[--platform <exact-user-platform>]",
            "[--add-to-source-control|--no-add-to-source-control]",
        ],
    }
    merge_configured = (
        record.operation == "object.create"
        and session.settings.get("name_conflict") == "merge"
    )
    existing_same_name_root_merge = {
        **operation_draft_prefix_copy_binding(
            configure_prefix,
            append_action="execute_verbatim_to_configure_the_proven_merge",
        ),
        "append": ["--name-conflict", "merge"],
        "use_only_when": (
            "the_exact_preflight_found_the_existing_same_name_root_and_the_"
            "user_requested_merge"
        ),
        "required_before_root_declaration": True,
        "then": (
            "declare_that_existing_root_name_once_under_its_bound_direct_"
            "parent_then_declare_only_the_requested_descendants"
        ),
    }
    return {
        **shared,
        "required_next_phase": (
            "declare_remaining_named_objects_or_check_complete_graph"
            if session.declarations
            else (
                "merge_configured_declare_existing_same_name_root_once_then_"
                "requested_descendants"
                if merge_configured
                else (
                    "if_exact_preflight_found_an_existing_same_name_root_"
                    "configure_merge_before_its_declaration; otherwise_"
                    "declare_named_object_or_discover_long_tail_kind"
                    if record.operation == "object.create"
                    else "declare_named_object_or_discover_long_tail_kind"
                )
            )
        ),
        "type_discovery": type_discovery,
        "field_discovery": field_discovery,
        "configure": configure,
        **(
            {
                "existing_same_name_root_merge_status": "satisfied",
            }
            if merge_configured
            else (
                {
                    "existing_same_name_root_merge": (
                        existing_same_name_root_merge
                    ),
                    "existing_same_name_root_merge_status": "required_when_"
                    "exact_preflight_found_the_existing_root",
                }
                if record.operation == "object.create"
                else {}
            )
        ),
        "declaration": declare,
        "completion_candidate": {
            "condition": "all_user_requested_named_objects_are_declared",
            **operation_draft_exact_copy_binding(check),
            "is_next_command_when_condition_true": bool(session.declarations),
        },
    }


def plugin_next_action(context: DraftContinuation) -> dict[str, Any]:
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_existing_prefix = context.prefix("draft-declare-existing")
    field_discover_prefix = context.prefix("draft-discover-fields")
    forbidden_inputs = context.forbidden_inputs
    object_binding = context.object_binding
    session = context.session
    type_discover_prefix = context.prefix("draft-discover-types")
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "object_binding": object_binding,
        "forbidden_inputs": [
            *forbidden_inputs,
            "plugin_class_id",
            "plugin_property_token",
            "native_plugin_topology",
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
    type_discovery = {
        **operation_draft_prefix_copy_binding(type_discover_prefix),
        "role_decision": {
            role: ["--meaning", "<user-facing-plugin-name>", "--role", role]
            for role in ("source", "effect", "sink", "metadata")
        },
        "result": "copy_one_returned_type_candidate.handle",
    }
    field_discovery = {
        **operation_draft_prefix_copy_binding(field_discover_prefix),
        "append": [
            "--type-handle",
            "<selected-plugin-type-handle>",
        ],
        "append_repeated": [
            "--meaning",
            "<user-facing-plugin-property-or-reference-meaning>",
        ],
        "meaning_count": (
            f"1..{MAX_METADATA_DISCOVERY_QUERIES}_distinct_meanings"
        ),
        "use_only_when": "the_user_requested_plugin_properties_or_references",
        "token_input": "forbidden",
    }
    declaration = {
        **operation_draft_prefix_copy_binding(declare_existing_prefix),
        "append": [
            "--declaration-id",
            "plugin",
            "--object-handle",
            "<bound-plugin-target-handle>",
            "--field",
            "plugin_role",
            "<source-or-effect-or-sink-or-metadata>",
            "--field",
            "plugin_name",
            "<requested-plugin-object-name>",
            "--field",
            "plugin_type_handle",
            "<selected-plugin-type-handle>",
            "[--field plugin_placement owner|shareset]",
            "[--field notes <exact-user-notes>]",
            "[--field platform <exact-user-platform>]",
            "[--field language <exact-source-language>]",
            "[--field-value <bound-field-handle> <business-value-or-bound-object-handle>]...",
        ],
    }
    return {
        **shared,
        "required_next_phase": (
            "declare_plugin_or_discover_requested_properties"
            if session.handles.as_dict()["types"]
            else "discover_plugin_type"
        ),
        "type_discovery": type_discovery,
        "field_discovery": field_discovery,
        "declaration": declaration,
    }


def graph_batch_next_action(context: DraftContinuation) -> dict[str, Any]:
    add_media_prefix = context.prefix("draft-add-media")
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    clear_object_list_prefix = context.prefix("draft-clear-object-list")
    configure_prefix = context.prefix("draft-business-configure")
    declare_existing_batch_prefix = context.prefix("draft-declare-existing-batch")
    declare_existing_prefix = context.prefix("draft-declare-existing")
    declare_field_change_prefix = context.prefix("draft-declare-field-change")
    declare_new_prefix = context.prefix("draft-declare-new")
    declare_rtpc_prefix = context.prefix("draft-declare-rtpc")
    field_discover_prefix = context.prefix("draft-discover-fields")
    forbidden_inputs = context.forbidden_inputs
    object_binding = context.object_binding
    record = context.record
    session = context.session
    type_discover_prefix = context.prefix("draft-discover-types")
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "object_binding": object_binding,
        "forbidden_inputs": [
            *forbidden_inputs,
            "property_token",
            "reference_token",
            "target_row",
            "batch_layout",
            "recursive_request_fragment",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    result = {
        **shared,
        "required_next_phase": (
            "declare_remaining_object_outcomes_or_check_complete_batch"
            if session.declarations
            else "declare_existing_or_new_object_outcome"
        ),
        "field_discovery": {
            **operation_draft_prefix_copy_binding(field_discover_prefix),
            "scope_decision": {
                "existing_object": [
                    "--object-handle",
                    "<bound-existing-target-handle>",
                ],
                "stable_new_kind": [
                    "--semantic-kind",
                    "<disclosed-stable-semantic-kind>",
                ],
                "discovered_new_type": [
                    "--type-handle",
                    "<selected-type-handle>",
                ],
            },
            "documented_lists": documented_list_discovery_contract(),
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
        },
        "type_discovery": {
            **operation_draft_prefix_copy_binding(type_discover_prefix),
            "append": [
                "--meaning",
                "<user-facing-long-tail-child-kind>",
                "--role",
                "object",
            ],
            "use_when": "new_kind_is_not_one_disclosed_stable_semantic_kind",
        },
        "stable_semantic_kinds": list(SUPPORTED_BUSINESS_KINDS),
        "stable_kind_display_aliases": {
            "Sound SFX": "sound-sfx",
            "Sound Voice": "sound-voice",
            "Random Container": "random-container",
            "Sequence Container": "sequence-container",
        },
        "declare_existing": {
            **operation_draft_prefix_copy_binding(declare_existing_prefix),
            "append": [
                "--declaration-id",
                "<task-local-id>",
                "--object-handle",
                "<bound-existing-target-handle>",
                "[--field <stable-business-field> <business-value>]...",
                "[--field-value <bound-field-handle> <business-value>]...",
            ],
        },
        "declare_existing_batch": {
            **operation_draft_prefix_copy_binding(
                declare_existing_batch_prefix
            ),
            "append_repeated": {
                "row_order": ["--row-order", "<task-local-id>"],
                "row": [
                    "--row",
                    "<same-task-local-id>",
                    "<bound-existing-target-handle>",
                ],
                "stable_field": [
                    "--field",
                    "<same-task-local-id>",
                    "<stable-business-field>",
                    "<business-value>",
                ],
                "dynamic_field": [
                    "--field-value",
                    "<same-task-local-id>",
                    "<selected-object-scoped-field-handle>",
                    "<business-value>",
                ],
            },
            "row_value_orders": [
                "task_local_id_then_bound_object_handle",
                "bound_object_handle_then_task_local_id",
            ],
            "gateway_disambiguation": (
                "the_exact_boh1_object_handle_contract_identifies_the_handle"
            ),
            "field_resolution": (
                "fixed_fields_are_strict;_dynamic_fields_require_selected_"
                "exact_object_scoped_handles_from_field_discovery"
            ),
            "field_selection_rule": OBJECT_SET_BATCH_FIELD_SELECTION_RULE,
            "maximum_rows": OBJECT_SET_BUSINESS_BATCH_MAX_ROWS,
            "gateway_owned_behavior": (
                "validate_selected_fields_for_each_exact_object_"
                "then_apply_one_atomic_draft_revision"
            ),
            "precondition": (
                "bind_every_requested_existing_target_before_starting_"
                "this_single_batch"
            ),
            "use_when": (
                "all_requested_existing_targets_are_bound_and_two_or_"
                "more_outcomes_remain"
            ),
        },
        "replace_owned_control_input": {
            **operation_draft_prefix_copy_binding(declare_field_change_prefix),
            "append": ["--object-handle", "<bound-existing-RTPC-handle>",
                "--field-handle", "<selected-object-ControlInput-Field-Handle>",
                "--new-control-input-kind", "<selected-Modulator-Type-Handle>",
                "--new-control-input-name", "<requested-name>",
                "[--new-control-input-notes <input-notes>]",
                "[--new-control-input-field-value <class-Field-Handle> <typed-value>]..."],
            "semantics": business_contract["reference_values"]["replace_owned_control_input"],
        },
        "declare_rtpc": {
            **operation_draft_prefix_copy_binding(declare_rtpc_prefix),
            "append": ["--declaration-id", "<task-local-id>", "--object-handle", "<bound-or-planned-owner-handle>",
                "--field-handle", "<selected-owner-property-handle>",
                "--control-input-handle", "<bound-control-input-handle>",
                "--point", "<x>", "<y>", "<Wwise-shape>", "[--point <x> <y> <Wwise-shape>]...",
                "[--mode add-only|add-or-update]", "[--notes <exact-user-notes>]"],
            "semantics": business_contract["rtpc_declaration"],
            "new_owned_input_alternative": {
                "replace_arguments": ["--control-input-handle", "<bound-control-input-handle>"],
                "with_arguments": ["--new-control-input-kind", "<selected-Modulator-Type-Handle>",
                    "--new-control-input-name", "<requested-name>", "[--new-control-input-notes <input-notes>]",
                    "[--new-control-input-field-value <class-Field-Handle> <typed-value>]..."],
                "mutually_exclusive": True,
            },
        },
        "declare_new": {
            **operation_draft_prefix_copy_binding(declare_new_prefix),
            "source_plugin_details": "operation-schema object.set",
            "anonymous_list_member": {
                **operation_draft_prefix_copy_binding(declare_new_prefix),
                "append": ["--declaration-id", "<task-local-id>", "--parent-handle", "<bound-or-planned-owner-handle>",
                    "--kind", "<selected-profile-Type-Handle>", "--field", "object_list", "<selected-owner-List-Field-Handle>",
                    "[--field-value <selected-class-Field-Handle> <business-value>]..."],
                "native_name": "Gateway_owned_empty_string",
                "semantics": business_contract["declaration"]["anonymous_list_member"],
                "local_plugin": {"parent": "new_slot_result_handle", "kind": "selected_effect_Type_Handle",
                    "name": "user_requested_plugin_name", "plugin_placement": "owner"},
                "new_shareset": {"parent": "bound_Effects_WorkUnit_or_source_proven_Folder_Handle", "kind": "selected_effect_Type_Handle",
                    "name": "user_requested_ShareSet_name", "plugin_placement": "shareset"},
            },
            "append": [
                "--declaration-id",
                "<task-local-id>",
                "--parent-handle",
                "<bound-or-planned-parent-handle>",
                "--name",
                "<requested-child-name>",
                "--kind",
                "<stable-semantic-kind-or-selected-type-handle>",
                "[--field <stable-business-field> <business-value>]...",
                "[--field-value <bound-field-handle> <business-value>]...",
            ],
        },
        "configure": {
            **operation_draft_prefix_copy_binding(configure_prefix),
            "append": [
                "[--name-conflict fail|rename|merge|replace]",
                "[--list-behavior append|replace-all]",
                "[--platform <exact-user-platform>]",
                "[--add-to-source-control|--no-add-to-source-control]",
            ],
        },
        "clear_object_list": {
            **operation_draft_prefix_copy_binding(
                clear_object_list_prefix
            ),
            "append": [
                "--declaration-id",
                "<task-local-existing-target-id>",
                "--object-handle",
                "<bound-existing-target-handle>",
                "--list-name",
                "<exact-user-owned-wwise-object-list-name>",
            ],
            "list_name_input": (
                "selected_List_Field_Handle_or_exact_source_proven_alias_for_this_owner"
            ),
            "effect": "replace_all_with_empty_list",
        },
        **(
            {
                "add_media": {
                    **operation_draft_prefix_copy_binding(add_media_prefix),
                    "append": [
                        "--declaration-id",
                        "<existing-task-local-declaration-id>",
                        "--media-file",
                        "<exact-user-media-path>",
                        "or",
                        "--inline-wav",
                        "<exact-user-inline-wav>",
                        "[--kind <stable-semantic-kind-or-selected-type-handle>]",
                        "[--language <exact-project-language>]",
                        "[--originals-subfolder <exact-relative-subfolder>]",
                        "[--add-to-source-control|--no-add-to-source-control]",
                    ],
                    "supported_versions": ["2023.1", "2024.1", "2025.1"],
                    "native_import_fragment_input": "forbidden",
                    "source_control_scope": "one_import_group_for_this_declaration; repeated_explicit_choices_must_agree",
                    "repeat_for_each_media_artifact": True,
                }
            }
            if record.version in {"2023.1", "2024.1", "2025.1"}
            else {}
        ),
        "completion_candidate": {
            "condition": "all_user_requested_object_outcomes_are_declared",
            **operation_draft_exact_copy_binding(check),
            "is_next_command_when_condition_true": bool(
                session.declarations
            ),
        },
    }
    batch_ready = (
        not session.declarations
        and len(session.handles.as_dict()["objects"])
        >= 3
    )
    if not session.declarations:
        result["existing_target_count_decision"] = {
            "three_or_more_requested": (
                "bind_every_requested_existing_target_before_any_field_"
                "discovery_or_declaration_then_use_declare_existing_batch"
            ),
            "one_or_two_requested": (
                "use_the_individual_discover_and_declare_routes"
            ),
        }
    if batch_ready:
        result["required_next_phase"] = (
            "bind_remaining_targets_or_declare_all_ready_existing_"
            "targets_as_one_batch"
        )
        result.pop("declare_existing", None)
    elif session.declarations:
        result.pop("declare_existing_batch", None)
    return result
