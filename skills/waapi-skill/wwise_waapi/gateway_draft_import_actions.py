"""Copy-ready import actions for the current business Draft."""

from __future__ import annotations

from typing import Any

from .audio_import_business_contracts import AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS
from .gateway_copy import operation_draft_exact_copy_binding, operation_draft_prefix_copy_binding
from .gateway_draft_continuation import DraftContinuation
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS


def audio_import_next_action(context: DraftContinuation) -> dict[str, Any]:
    business_contract = context.business_contract
    configure_prefix = context.prefix("draft-business-configure")
    declare_import_batch_prefix = context.prefix("draft-declare-import-batch")
    field_discover_prefix = context.prefix("draft-discover-fields")
    forbidden_inputs = context.forbidden_inputs
    object_binding = context.object_binding
    dependency_closure = {
        "scope": "all_remaining_user_requested_rows_not_only_the_next_chunk",
        "bind_before_append": [
            "existing_row_target_or_new_row_parent",
            "output_bus_or_custom_reference",
            "event_parent_for_every_row_requesting_an_event",
        ],
        "never_bind": [
            "switch_group",
            "switch_value",
            "preservation_only_object",
        ],
        "literal_transport": {
            "switch_value": (
                "copy_the_exact_user_value_into_--switch-value; "
                "never_call_draft-bind-object_for_it"
            ),
        },
        "event_row": (
            "include_--event_in_that_rows_same_chunk; omission_is_not_deferred"
        ),
        "append_gate": (
            "every_handle_needed_by_the_next_chunk_is_already_bound"
        ),
    }
    audio_object_binding = {
        **object_binding,
        "use_only_for": [
            "existing_import_row_target",
            "new_import_row_parent",
            "output_bus_reference",
            "new_event_parent",
            "custom_reference_value",
        ],
        "forbidden_for": [
            "switch_group",
            "switch_value",
            "preservation_only_object",
        ],
    }
    return {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "required_next_phase": (
            "bind_all_prompt_visible_handle_dependencies_before_any_import_"
            "chunk_then_append_bounded_complete_rows"
        ),
        "object_binding": audio_object_binding,
        "field_discovery": {
            "object_scope": {
                **operation_draft_prefix_copy_binding(field_discover_prefix),
                "append": [
                    "--object-handle",
                    "<bound-object-handle>",
                    "--meaning",
                    "<user-facing-field-meaning>",
                ],
            },
            "new_object_scope": {
                **operation_draft_prefix_copy_binding(field_discover_prefix),
                "append": [
                    "--semantic-kind",
                    "<declared-semantic-kind>",
                    "--meaning",
                    "<user-facing-field-meaning>",
                ],
            },
            "use_only_for": "custom_property_or_reference_field_values",
        },
        "target_form_mode": {
            "all_new_rows": "Gateway derives create",
            "one_or_more_existing_rows": "Gateway derives reimport",
            "explicit_replace_request": (
                "use explicit_batch_overrides --mode replace"
            ),
            "use_existing_is_not_a_batch_override": True,
        },
        "explicit_batch_overrides": {
            **operation_draft_prefix_copy_binding(configure_prefix),
            "append": [
                "[--mode replace] only_for_explicit_replace_existing",
                "[--add-to-source-control|--no-add-to-source-control]",
                "[--check-out-from-source-control|--no-check-out-from-source-control]",
                "[--default <stable-field> <business-value>]...",
                "[--default-field-value <bound-field-handle> <business-value>]...",
            ],
            "use_only_when": (
                "the_user_explicitly_requests_replace_existing_media_source_"
                "control_behavior_or_one_global_default"
            ),
        },
        "declare_import_batch": {
            **operation_draft_prefix_copy_binding(
                declare_import_batch_prefix
            ),
            "derived_batch_facts": {
                "declaration_count": "Gateway_counts_the_closed_row_set",
                "switch_assignment_count": (
                    "Gateway_counts_rows_with_switch_assignment"
                ),
                "caller_supplied_counts": "forbidden",
            },
            "row_order": {
                "grouped": [
                    "--row-order",
                    "<declaration-id-1>",
                    "[<declaration-id-2>...]",
                ],
                "repeated": [
                    "--row-order",
                    "<one-declaration-id>",
                    "repeat_the_option_for_each_remaining_row",
                ],
                "rule": (
                    "both_forms_are_equivalent; preserve_exact_import_order; "
                    "supply_one_to_six_ids"
                ),
            },
            "row_forms": {
                "new": [
                    "--new-row",
                    "<id>",
                    "<bound-parent-handle-or-earlier-parent-id>",
                    "<name>",
                    "<semantic-kind>",
                ],
                "existing": [
                    "--existing-row",
                    "<id>",
                    "<bound-existing-object-handle>",
                ],
            },
            "row_fields": {
                "stable": [
                    "--field",
                    "<id>",
                    "<stable-field-except-switch_value>",
                    "<business-value>",
                ],
                "custom": [
                    "--field-value",
                    "<id>",
                    "<bound-field-handle>",
                    "<business-value>",
                ],
                "switch_assignment": [
                    "--switch-value",
                    "<id>",
                    "<exact-user-requested-switch-value>",
                ],
                "event": [
                    "--event",
                    "<id>",
                    "<bound-event-parent-handle>",
                    "<event-name>",
                    "<Play|Stop|Pause|Resume|Break|Seek>",
                ],
            },
            "switch_assignment_ownership": {
                "attach_to": (
                    "the_exact_declaration_assigned_as_the_Switch_Container_child"
                ),
                "container_with_media_children": (
                    "put_switch_value_on_the_container_row_only_not_its_"
                    "descendant_Sound_rows"
                ),
                "sound_row_exception": (
                    "only_when_the_user_explicitly_assigns_that_Sound_directly"
                ),
            },
            "media_source": {
                "directory": [
                    "--media-directory",
                    "<one-absolute-source-directory>",
                ],
                "file": [
                    "--media-file",
                    "<id>",
                    "<one-file-name-without-separators>",
                ],
                "rule": (
                    "when two or more requested media files share a directory, "
                    "copy that directory once and submit one leaf file name per row; "
                    "later chunks may omit the directory only while every prior "
                    "media row in this Draft has that same sole directory"
                ),
            },
            "rows_per_command": {
                "minimum": 1,
                "maximum": AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS,
            },
            "row_completeness": (
                "each_row_must_include_every_known_requested_field_"
                "switch_assignment_and_event_in_the_same_command; partial_"
                "rows_are_forbidden; media_bearing_rows_include_their_media; "
                "structure_only_rows_omit_media_and_language"
            ),
            "row_requirements": business_contract["row_requirements"],
            "dependency_closure": dependency_closure,
            "repeat_with_next_response_revision": True,
            "check_only_after": (
                "every_user_requested_row_has_been_appended"
            ),
        },
        "forbidden_inputs": forbidden_inputs,
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }


def declaration_next_action(context: DraftContinuation) -> dict[str, Any]:
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    configure_prefix = context.prefix("draft-business-configure")
    declare_existing_prefix = context.prefix("draft-declare-existing")
    declare_new_prefix = context.prefix("draft-declare-new")
    field_discover_prefix = context.prefix("draft-discover-fields")
    forbidden_inputs = context.forbidden_inputs
    object_binding = context.object_binding
    remove_prefix = context.prefix("draft-remove-declaration")
    revise_prefix = context.prefix("draft-revise-declaration")
    session = context.session
    return {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "required_next_phase": (
            "bind_only_handle_typed_business_objects_then_configure_and_declare"
            if session is None
            else "complete_business_declarations_then_check"
        ),
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "object_binding": object_binding,
        "field_discovery": {
            "object_scope": {
                **operation_draft_prefix_copy_binding(field_discover_prefix),
                "append": [
                    "--object-handle",
                    "<bound-object-handle>",
                    "--meaning",
                    "<user-facing-field-meaning>",
                ],
            },
            "new_object_scope": {
                **operation_draft_prefix_copy_binding(field_discover_prefix),
                "append": [
                    "--semantic-kind",
                    "<declared-semantic-kind>",
                    "--meaning",
                    "<user-facing-field-meaning>",
                ],
            },
            "result": "choose_one_returned_candidate_handle_and_business_value",
            "use_only_for": "custom_property_or_reference_field_values",
        },
        "binding_decision": {
            "bound_object_handle_fields": [
                "output_bus",
                "event_parent",
                "dialogue_event_parent",
                "custom_reference_value",
            ],
            "literal_never_bind": [
                "audio_source_notes",
                "inline_wav",
                "language",
                "loop",
                "max_instances",
                "media_file",
                "notes",
                "originals_subfolder",
                "ignore_parent_instance_limit",
                "switch_value",
                "volume_db",
            ],
            "rule": "bind_only_when_the_disclosed_value_type_requires_a_handle",
        },
        "configure": {
            **operation_draft_prefix_copy_binding(configure_prefix),
            "append": [
                "[--mode replace] only_for_explicit_replacement; "
                "create_and_reimport_derive_from_target_form",
                "[--add-to-source-control|--no-add-to-source-control]",
                "[--check-out-from-source-control|--no-check-out-from-source-control]",
            ],
        },
        "explicit_global_defaults": {
            **operation_draft_prefix_copy_binding(configure_prefix),
            "append": [
                "[--default <stable-field> <business-value>]...",
                "[--default-field-value <bound-field-handle> <business-value>]...",
            ],
            "use_only_when": (
                "user_explicitly_requests_a_Wwise_global_batch_default"
            ),
            "scope": "every_declaration_in_the_batch_after_expansion",
            "reference_default_rule": (
                "copy_one_bound_object_handle_never_a_path_or_name"
            ),
            "default_use_rule": (
                "use_only_when_the_user_explicitly_requests_one_value_for_every_"
                "declaration_and_the_field_is_valid_for_every_target_kind; otherwise_"
                "put_the_field_on_each_applicable_declaration"
            ),
        },
        "declare_new": {
            **operation_draft_prefix_copy_binding(declare_new_prefix),
            "append": [
                "--declaration-id",
                "<task-local-id>",
                "--parent-handle",
                "<bound-or-planned-object-handle>",
                "--name",
                "<child-name>",
                "--kind",
                "<semantic-kind>",
                "--switch-value <exact-user-requested-switch-value> "
                "required_when_user_requests_this_declaration_be_assigned_to_a_"
                "switch_value; omission_is_incomplete",
                "[--field <stable-field-except-switch_value> <business-value>]...",
                "[--field-value <bound-field-handle> <business-value>]...",
            ],
            "task_local_id": "bounded_unique_not_business_data",
            "known_user_fields": "complete_on_first_submission",
            "conditional_required_user_fields": {
                "switch_assignment": {
                    "argument": "--switch-value",
                    "value": "exact_user_requested_switch_value",
                    "required_when": (
                        "user_requests_this_declaration_be_assigned_to_a_switch_value"
                    ),
                    "omission": "incomplete_declaration",
                }
            },
        },
        "declare_existing": {
            **operation_draft_prefix_copy_binding(declare_existing_prefix),
            "append": [
                "--declaration-id",
                "<task-local-id>",
                "--object-handle",
                "<bound-object-handle>",
                "--switch-value <exact-user-requested-switch-value> "
                "required_when_user_requests_this_declaration_be_assigned_to_a_"
                "switch_value; omission_is_incomplete",
                "[--field <stable-field-except-switch_value> <business-value>]...",
                "[--field-value <bound-field-handle> <business-value>]...",
            ],
            "task_local_id": "bounded_unique_not_business_data",
            "known_user_fields": "complete_on_first_submission",
            "conditional_required_user_fields": {
                "switch_assignment": {
                    "argument": "--switch-value",
                    "value": "exact_user_requested_switch_value",
                    "required_when": (
                        "user_requests_this_declaration_be_assigned_to_a_switch_value"
                    ),
                    "omission": "incomplete_declaration",
                }
            },
        },
        "revise": {
            **operation_draft_prefix_copy_binding(revise_prefix),
            "append": [
                "--declaration-id",
                "<existing-task-local-id>",
                "[--switch-value <corrected-exact-user-requested-switch-value>]",
                "[--field <stable-field-except-switch_value> <corrected-business-value>]...",
                "[--field-value <bound-field-handle> <corrected-business-value>]...",
            ],
            "use_only_for": "correction_or_late_discovered_fact",
        },
        "remove": {
            **operation_draft_prefix_copy_binding(remove_prefix),
        },
        "completion_candidate": {
            "condition": "all_user_requested_business_declarations_are_complete",
            **operation_draft_exact_copy_binding(check),
            "is_next_command_when_condition_true": bool(
                session is not None and session.declarations
            ),
        },
        "forbidden_inputs": forbidden_inputs,
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
