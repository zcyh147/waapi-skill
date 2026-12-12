"""Copy-ready build actions for the current business Draft."""

from __future__ import annotations

from typing import Any, Mapping

from .gateway_copy import operation_draft_prefix_copy_binding
from .gateway_draft_continuation import DraftContinuation
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS


def artifact_next_action(context: DraftContinuation) -> dict[str, Any]:
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_artifact_plan_prefix = context.prefix("draft-declare-artifact-plan")
    forbidden_inputs = context.forbidden_inputs
    record = context.record
    role_object_binding = context.role_object_binding
    session = context.session
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": (
                "select_the_operation_and_copy_exact_user_artifacts_plus_"
                "closed_business_values"
            ),
            "gateway": (
                "derive_source_authority_io_root_native_loader_fields_"
                "request_order_and_serialization"
            ),
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "source_authority",
            "native_loader_field",
            "luaScript",
            "luaString",
            "doFiles",
            "luaPaths",
            "requires",
            "request_fragment",
            "serialized_native_payload",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is not None and session.settings:
        return {
            **shared,
            "required_next_phase": "check_complete_business_declaration",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    binding_roles = business_contract["binding"]["roles"]
    bound_roles = (
        set()
        if session is None
        else {
            row.get("role")
            for row in session.handles.as_dict()["objects"]
            if isinstance(row, Mapping)
        }
    )
    missing_roles = [role for role in binding_roles if role not in bound_roles]
    if missing_roles:
        next_role = missing_roles[0]
        return {
            **shared,
            "required_next_phase": "bind_exact_artifact_business_role",
            "object_binding": role_object_binding(next_role),
        }
    declaration_shapes = {
        "audio.importTabDelimited": [
            "--table-file <exact-user-supplied-tsv-file>",
            "--location-handle <bound-import-location-handle>",
            "--language <exact-project-language>",
            "[--mode create|reimport|replace]",
            "[--add-to-source-control|--no-add-to-source-control]",
            "[--check-out-from-source-control|--no-check-out-from-source-control] (2023.1+)",
        ],
        "lua.executeCliFile": [
            "--script-file <exact-user-supplied-lua-file>",
            "[--argument <key> string|boolean|integer|number|json|null <value>]...",
            "[--watchdog-seconds <non-negative-integer>] (2024.1+)",
        ],
        "lua.executeCoreFile": [
            "--script-file <exact-user-supplied-lua-file>",
            "[--argument <key> string|boolean|integer|number|json|null <value>]...",
        ],
        "lua.executeCoreInline": [
            "--lua-source <exact-user-supplied-utf8-source>",
            "--io-root <exact-isolated-transaction-root>",
            "[--argument <key> string|boolean|integer|number|json|null <value>]...",
        ],
    }
    declaration_binding = {
        **operation_draft_prefix_copy_binding(
            declare_artifact_plan_prefix,
            append_action=(
                "copy_verbatim_then_append_one_complete_exact_artifact_plan"
            ),
        ),
        "append": declaration_shapes[record.operation],
        "submit_once": True,
        "native_request_input": "forbidden",
    }
    if record.operation.startswith("lua."):
        declaration_binding["argument_types"] = {
            "string": "exact_text_value",
            "boolean": "true_or_false",
            "integer": "strict_json_integer_not_a_native_width",
            "number": "finite_json_number",
            "json": "strict_json_object_or_array",
            "null": "literal_null",
        }
    if record.operation == "audio.importTabDelimited":
        declaration_binding["business_value_choices"] = {
            "mode": {
                "create": "Wwise createNew",
                "reimport": "Wwise useExisting",
                "replace": "Wwise replaceExisting",
            }
        }
    return {
        **shared,
        "required_next_phase": "declare_complete_exact_artifact_plan",
        "declaration": declaration_binding,
    }


def console_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_cli_console_plan_prefix = context.prefix("draft-declare-cli-console-plan")
    forbidden_inputs = context.forbidden_inputs
    session = context.session
    declaration = business_contract["declaration"]
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": (
                "select_the_project_build_operation_and_supply_only_closed_"
                "business_values_and_exact_user_artifacts"
            ),
            "gateway": (
                "derive_native_cli_options_version_deltas_platform_mappings_"
                "io_root_ordering_and_shell_serialization"
            ),
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "native_request",
            "waapi_args",
            "waapi_options",
            "native_cli_option",
            "custom_command",
            "shell_fragment",
            "request_fragment",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is not None and adapter.is_complete(session):
        return {
            **shared,
            "required_next_phase": "check_complete_cli_console_plan",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    return {
        **shared,
        "required_next_phase": "declare_complete_cli_console_plan",
        "declaration": {
            **operation_draft_prefix_copy_binding(
                declare_cli_console_plan_prefix,
                append_action=(
                    "copy_verbatim_then_append_one_complete_cli_console_plan"
                ),
            ),
            "required_fields": list(declaration["required_fields"]),
            "optional_fields": list(declaration["optional_fields"]),
            "input_forms": dict(declaration["input_forms"]),
            "submit_once": True,
            "native_request_input": "forbidden",
        },
    }


def soundbank_next_action(context: DraftContinuation) -> dict[str, Any]:
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_soundbank_plan_prefix = context.prefix("draft-declare-soundbank-plan")
    forbidden_inputs = context.forbidden_inputs
    object_bind_prefix = context.prefix("draft-bind-object")
    record = context.record
    session = context.session
    def soundbank_role_route(role: str) -> dict[str, Any]:
        role_prefix = [*object_bind_prefix, "--role", role]
        role_by_id = operation_draft_prefix_copy_binding(role_prefix)
        role_by_id["append"] = ["--object-id", "<exact-guid>"]
        role_by_path_segments = operation_draft_prefix_copy_binding(
            role_prefix
        )
        role_by_path_segments["append_repeated"] = [
            "--object-path-segment",
            "<one-exact-user-path-segment-without-separators>",
        ]
        role_by_path_segments["segment_order"] = "root_to_leaf"
        route: dict[str, Any] = {
            "fixed_role": role,
            "by_id": role_by_id,
            "by_path_segments": role_by_path_segments,
            "result": "copy_the_returned_bound_object.handle",
        }
        if role == "soundbank":
            role_exact_name = operation_draft_prefix_copy_binding(
                [*role_prefix, "--exact-type-name", "SoundBank"]
            )
            role_exact_name["append"] = ["<exact-object-name>"]
            route["by_exact_name"] = role_exact_name
        return route

    soundbank_object_binding = {
        "direct_query_before_binding": "forbidden",
        "route_by_user_fact": {
            "complete_object_path": "role_routes.<role>.by_path_segments",
            "exact_soundbank_name": (
                "role_routes.soundbank.by_exact_name"
            ),
            "selected_guid": "role_routes.<role>.by_id",
        },
        "role_routes": {
            role: soundbank_role_route(role)
            for role in business_contract["binding"]["roles"]
        },
        "selection_rule": (
            "choose_the_business_role_first_then_copy_its_disclosed_identity_route"
        ),
        "name_rule": (
            "an_unscoped_soundbank_name_uses_the_soundbank_exact_name_route"
        ),
        "result_validation_rule": (
            "compare_returned_name_type_path_to_the_user_target_before_using_"
            "the_handle"
        ),
    }
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *(
                item
                for item in forbidden_inputs
                if item != "object_type"
            ),
            "native_object_type_field",
            "native_soundbank_row",
            "identity_selector",
            "skip_languages",
            "write_to_disk",
            "request_fragment",
            "batch_layout",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is not None and session.settings:
        return {
            **shared,
            "required_next_phase": "check_complete_business_declaration",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    declaration_shapes = {
        "soundbank.setInclusions": [
            "--mode add|remove|replace",
            "--soundbank-handle <bound-soundbank-handle>",
            "[--inclusion <bound-object-handle> <one-or-more-unique-events|structures|media-filters>]...",
        ],
        "soundbank.generate": [
            "--soundbank <bound-soundbank-handle> nonlocalized|localized|mixed",
            "[--event <bound-soundbank-handle> <bound-event-handle>]...",
            "[--aux-bus <bound-soundbank-handle> <bound-aux-bus-handle>]...",
            "[--generation-inclusion <bound-soundbank-handle> <one-or-more-unique-events|structures|media-filters>]...",
            "[--soundbank-rebuild <bound-soundbank-handle> true|false]...",
            "--platform <project-platform-name> [--platform ...] | --all-platforms (explicit all configured platforms, at most 16; do not combine)",
            "[--language <localized-project-language>]...",
            "[--rebuild-soundbanks true|false]",
            "[--clear-audio-file-cache true|false]",
            "[--rebuild-init-bank true|false]",
            "--io-root <exact-caller-owned-authority-root-containing-project-cache-"
            "and-all-generated-output-not-the-final-output-directory>",
        ],
        "soundbank.convertExternalSources": [
            "--source <exact-wsources-file> <project-platform-name> <exact-output-root>",
            "[--source ...]...",
            "--io-root <exact-isolated-root>",
        ],
        "soundbank.processDefinitionFiles": [
            "--definition-file <exact-definition-file> [--definition-file ...]",
            "--io-root <exact-isolated-root>",
        ],
    }
    binding_roles = business_contract["binding"]["roles"]
    result = {
        **shared,
        "required_next_phase": (
            "bind_remaining_plan_objects_or_declare_complete_soundbank_plan"
            if binding_roles
            else "declare_complete_soundbank_plan"
        ),
    }
    if binding_roles:
        result["object_binding"] = {
            **soundbank_object_binding,
            "use_only_for": binding_roles,
            "repeat_until": "every_object_named_by_the_business_plan_is_bound",
        }
    result["declaration"] = {
        **operation_draft_prefix_copy_binding(
            declare_soundbank_plan_prefix,
            append_action=(
                "copy_verbatim_then_append_one_complete_soundbank_business_plan"
            ),
        ),
        "append": declaration_shapes[record.operation],
        "optional_field_policy": {
            "append_only_when": "explicitly_present_in_user_request",
            "unspecified": "omit",
            "infer_defaults": False,
        },
        "submit_once": True,
        "native_request_input": "forbidden",
    }
    return result
