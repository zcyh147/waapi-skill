"""Named operation disclosure and reusable Composer continuations."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from . import gateway_copy
from .design_preview import design_start
from .gateway_config import resolve_operation_schema_version
from .gateway_contracts import GATEWAY_RESULT_CONTRACT
from .gateway_copy import OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT
from .gateway_errors import GatewayInputError, require_mapping
from .metadata_discovery import metadata_candidate_limit_contract
from .operation_composer import MAX_TYPED_ACTIONS_PER_APPLY, operation_composer_contract
from .operation_registry import (
    BUSINESS_DECLARATION_INPUT_MODE,
    COMPOSER_INPUT_MODE,
    INLINE_TYPED_INPUT_MODE,
    OperationContractError,
    describe_operation,
    operation_business_contract,
    operation_input_mode,
)
from .typed_operations import DRAFT_TYPED_OPERATIONS, inline_operation_contract
from .typed_requests import typed_container_command_contract


_LEGACY_OPERATION_PROJECTION_FIELDS = frozenset(
    {
        "request_contract",
        "required_arguments",
        "optional_arguments",
        "additional_properties",
        "argument_contract",
        "constraints",
        "identity_contract",
        "parent_child_contract",
        "file_read_policy",
        "preview_owns",
    }
)


def composer_operation_projection(
    spec: Any,
    *,
    version: str | None,
) -> dict[str, Any]:
    """Return normal discovery without a copyable Legacy request shape.

    Descriptive constraints remain useful model-facing routing facts.  Only
    the machine request document and its duplicated field schema are removed;
    the typed operation/Composer contract below owns executable construction.
    """

    projection = spec.as_dict(version=version)
    for field in _LEGACY_OPERATION_PROJECTION_FIELDS:
        projection.pop(field, None)
    modes = (
        {operation_input_mode(spec.name, version)}
        if version is not None and version in spec.supported_versions
        else {
            operation_input_mode(spec.name, supported_version)
            for supported_version in spec.supported_versions
        }
    )
    if modes != {BUSINESS_DECLARATION_INPUT_MODE}:
        for field in ("constraints", "identity_contract", "parent_child_contract"):
            value = spec.as_dict(version=version).get(field)
            if value is not None:
                projection[field] = value
    if spec.name in {
        "debug.restartWaapiServers",
        "debug.testAssert",
        "debug.testCrash",
    }:
        projection.pop("constraints", None)
    return projection


def operation_composer_input_contract(
    operation: str,
    version: str,
    *,
    inventory: bool = False,
) -> dict[str, Any]:
    """Project the single normal Composer entry and its typed lifecycle."""

    contract = operation_composer_contract(operation, version)
    if inventory:
        fragments = contract.get("registry_fragments")
        if fragments is not None:
            fragments = require_mapping(
                fragments,
                "operation Composer registry fragments",
            )
            source_schema_digest = fragments["source_schema_digest"]
        else:
            source_schema_digest = contract.get("typed_request_schema_digest")
            if not isinstance(source_schema_digest, str) or not source_schema_digest:
                raise GatewayInputError(
                    "operation Composer typed request schema digest must be a non-empty string"
                )
        return {
            "contract": contract["contract"],
            "operation": operation,
            "version": version,
            "action_contract": contract["action_contract"],
            "actions": list(contract["actions"]),
            "limits": dict(contract["limits"]),
            "registry_source_schema_digest": source_schema_digest,
            "inspect_with": f"operation-schema {operation}",
        }
    start_preconditions = contract.get("start_preconditions")
    fragments = contract.get("registry_fragments")
    if isinstance(start_preconditions, Mapping):
        exact_preconditions = dict(start_preconditions)
        if exact_preconditions.get("dynamic_metadata_before_draft_start") is True:
            exact_preconditions["next_step_decision"] = (
                "metadata discover when required; otherwise draft-start"
            )
            contract = {**contract, "start_preconditions": exact_preconditions}
    if isinstance(start_preconditions, Mapping) and isinstance(fragments, Mapping):
        default_container = next(
            (
                fragments.get(key)
                for key in (
                    "default_container_target_contract",
                    "default_container_parent_contract",
                )
                if isinstance(fragments.get(key), Mapping)
            ),
            None,
        )
        metadata_scope = (
            default_container.get("dynamic_actor_mixer_metadata_scope")
            if isinstance(default_container, Mapping)
            else None
        )
        actor_mixer_type = (
            metadata_scope.get("actor_mixer_object_type")
            if isinstance(metadata_scope, Mapping)
            else None
        )
        if isinstance(actor_mixer_type, str) and actor_mixer_type:
            exact_preconditions = dict(contract["start_preconditions"])
            exact_preconditions["reviewed_default_container_metadata_argv"] = {
                "applies_when": (
                    "all requested targets use the Registry-resolved default "
                    "Actor-Mixer container scope"
                ),
                "gateway_argv_template": [
                    "metadata",
                    "discover",
                    "--object-type",
                    actor_mixer_type,
                    "--query",
                    "<requested-field-name>",
                    "--limit",
                    "<derived-from-query-count>",
                ],
                "replace_only": ["<requested-field-name>"],
                "query_policy": {
                    "include_only_requested_dynamic_property_or_reference_tokens": True,
                    "known_target_fields_are_not_queries": [
                        "name",
                        "notes",
                        "platform",
                        "list_mode",
                        "on_name_conflict",
                    ],
                },
                "limit_by_query_count": metadata_candidate_limit_contract(),
            }
            contract = {**contract, "start_preconditions": exact_preconditions}
    generic_typed_action_argv = {
        "add_typed_fact": [
            "--fact-action", "ACTION", "--field-handle", "HANDLE",
            "[--value-type TYPE]", "[--fact-value VALUE]", "[--key KEY]",
        ],
        "correct_typed_fact": [
            "--fact-handle", "HANDLE", "--fact-action", "ACTION",
            "--field-handle", "HANDLE", "[--value-type TYPE]",
            "[--fact-value VALUE]", "[--key KEY]",
        ],
        "remove_typed_fact": ["--fact-handle", "HANDLE"],
    }
    fact_action_argv = {
        "set": [
            "--fact-action", "set", "--field-handle", "HANDLE",
            "--value-type", "TYPE", "--fact-value", "VALUE",
        ],
        "append": [
            "--fact-action", "append", "--field-handle", "HANDLE",
            "--value-type", "TYPE", "--fact-value", "VALUE",
        ],
        "present": [
            "--fact-action", "present", "--field-handle", "HANDLE",
        ],
        "choose": [
            "--fact-action", "choose", "--field-handle", "HANDLE",
            "--fact-value", "CHOICE_HANDLE",
        ],
        "choose-dynamic": [
            "--fact-action", "choose-dynamic", "--field-handle", "HANDLE",
            "--key", "KEY", "--fact-value", "CHOICE_HANDLE",
        ],
        "map-put": [
            "--fact-action", "map-put", "--field-handle", "HANDLE",
            "--key", "KEY", "--value-type", "TYPE",
            "--fact-value", "VALUE",
        ],
    }
    action_argv_by_operation = {
        "object.set": {
            "set_request_option": ["--option", "NAME", "TYPE", "VALUE"],
            "clear_request_option": ["--option", "NAME"],
            "add_target": [
                "--target", "SELECTOR_KIND", "SELECTOR_VALUES...",
                "[--name VALUE]", "[--notes VALUE]", "[--platform VALUE]",
                "[--list-mode VALUE]", "[--on-name-conflict VALUE]",
                "[--property NAME TYPE VALUE]...",
                "[--reference NAME SELECTOR_KIND SELECTOR_VALUES...]...",
            ],
            "set_target_field": [
                "--target-handle", "HANDLE", "--field", "NAME", "TYPE", "VALUE"
            ],
            "clear_target_field": ["--target-handle", "HANDLE", "--field", "NAME"],
            "set_property": [
                "--target-handle", "HANDLE", "--property", "NAME", "TYPE", "VALUE"
            ],
            "remove_property": ["--target-handle", "HANDLE", "--property", "NAME"],
            "set_reference": [
                "--owner-handle", "HANDLE", "--reference", "NAME",
                "SELECTOR_KIND", "SELECTOR_VALUES...",
            ],
            "remove_reference": ["--owner-handle", "HANDLE", "--reference", "NAME"],
            "add_child": [
                "--parent-handle", "HANDLE", "--type", "TYPE", "--name", "NAME"
            ],
            "set_node_field": [
                "--node-handle", "HANDLE", "--field", "NAME", "TYPE", "VALUE"
            ],
            "clear_node_field": ["--node-handle", "HANDLE", "--field", "NAME"],
            "set_node_property": [
                "--node-handle", "HANDLE", "--property", "NAME", "TYPE", "VALUE"
            ],
            "remove_node_property": ["--node-handle", "HANDLE", "--property", "NAME"],
            "remove_node": ["--node-handle", "HANDLE"],
            "add_list": ["--target-handle", "HANDLE", "--list", "NAME"],
            "remove_list": ["--list-handle", "HANDLE"],
            "add_list_member": [
                "--list-handle", "HANDLE", "--type", "TYPE", "--name", "NAME"
            ],
            "remove_target": ["--target-handle", "HANDLE"],
            "add_import_file": [
                "--owner-handle", "HANDLE", "(--audio-file PATH | --audio-file-base64 DATA)",
                "[--originals-subfolder VALUE]", "[--language VALUE]", "[--object-type VALUE]",
            ],
            "set_import_file_field": [
                "--file-handle", "HANDLE", "--field", "NAME", "TYPE", "VALUE"
            ],
            "clear_import_file_field": ["--file-handle", "HANDLE", "--field", "NAME"],
            "remove_import_file": ["--file-handle", "HANDLE"],
            "set_import_option": [
                "--owner-handle", "HANDLE", "--option", "NAME", "TYPE", "VALUE"
            ],
            "clear_import_option": ["--owner-handle", "HANDLE", "--option", "NAME"],
            "remove_import": ["--owner-handle", "HANDLE"],
        },
        **{
            operation_name: generic_typed_action_argv
            for operation_name in DRAFT_TYPED_OPERATIONS
        },
    }
    operation_argv = action_argv_by_operation[operation]
    if not set(contract["actions"]).issubset(operation_argv):
        raise RuntimeError("Operation Composer CLI vocabulary is incomplete")
    action_argv = {
        action_name: operation_argv[action_name]
        for action_name in contract["actions"]
    }
    selector_kinds = [
        "id-string VALUE",
        "id-integer VALUE",
        "path VALUE",
        "exact-type-name TYPE NAME",
        "direct-child TYPE PARENT_SELECTOR...",
        "scoped-name TYPE NAME PARENT_SELECTOR...",
    ]
    apply_contract = {
        "subcommand": "draft-apply",
        "action_flag": "--action",
        "gateway_argv": [
            "draft-apply",
            "<draft_id>",
            "--task-authority",
            "<task_authority>",
            "--expected-revision",
            "<revision>",
            "--compact",
            "--facts",
            "--action",
            "<action-name>",
            "<typed-fact-arguments>",
        ],
        "action_argv": action_argv,
        **(
            {"fact_action_argv": fact_action_argv}
            if "add_typed_fact" in action_argv
            else {}
        ),
        "scalar_types": ["string", "number", "integer", "boolean"],
        **(
            {
                "scalar_type_discipline": {
                    "cli_type_source": "scalar_types",
                    "metadata_type_tokens_as_cli_types": "invalid",
                    "metadata_examples": {"Real64": "number", "int16": "integer"},
                }
            }
            if operation in {"audio.import", "object.set"}
            else {}
        ),
        **(
            {"selector_kinds": selector_kinds}
            if any(
                "SELECTOR" in token
                for tokens in action_argv.values()
                for token in tokens
            )
            else {}
        ),
        "bind_from_prior_response": [
            "draft_id",
            "task_authority",
            "revision",
        ],
        "revision_discipline": {
            "mode": "one_ordered_atomic_batch_then_read",
            "action_count": {
                "minimum": 1,
                "maximum": MAX_TYPED_ACTIONS_PER_APPLY,
            },
            "batch_fill": {
                "mode": "greedy_schema_order",
                "rule": (
                    "append the next complete handle-independent action while it "
                    "fits; execute a shorter batch only when the next action "
                    "depends on a returned handle or no action remains"
                ),
                "split_one_complete_action": "forbidden",
            },
            "repeat_complete_action_group": [
                "--action",
                "<action-name>",
                "<typed-fact-arguments>",
            ],
            "revision_delta": "action_count",
            "failure": "unchanged",
            "expected_revision_source": "/draft/revision",
            "next_action_template_source": (
                "/draft/next_action_binding/fixed_argv_prefix"
            ),
            "precompute_or_increment_revision": False,
        },
    }
    public_contract = {
        key: value
        for key, value in contract.items()
        if key != "start_preconditions"
    }
    has_start_preconditions = "start_preconditions" in contract
    lock_draft_start = has_start_preconditions and operation in {
        "audio.import",
        "object.set",
    }
    start: dict[str, Any] = {}
    if has_start_preconditions:
        start["preconditions"] = dict(contract["start_preconditions"])
    subcommand_key = (
        "subcommand_after_preconditions" if lock_draft_start else "subcommand"
    )
    gateway_argv_key = (
        "gateway_argv_after_preconditions" if lock_draft_start else "gateway_argv"
    )
    start[subcommand_key] = "draft-start"
    start[gateway_argv_key] = ["draft-start", operation]
    if not has_start_preconditions:
        start["copy_instruction"] = {
            "contract": OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT,
            "source_field": "gateway_argv",
            "action": "append_to_packaged_gateway_prefix_and_execute_verbatim",
            "forbidden_transformations": [
                "reconstruct",
                "shorten",
                "normalize",
                "substitute_path_segments",
                "select_another_field",
            ],
        }
        start["precondition_discipline"] = {
            "metadata_discover_allowed_only_when": (
                "preconditions is present and selects metadata"
            ),
            "when_preconditions_absent": "execute_gateway_argv_now",
            "infer_metadata_from_operation_constraints": False,
        }
    return {
        "start": start,
        **public_contract,
        "dynamic_container_commands": {
            "map_value": "request-map-container",
            "array_item": "request-array-item",
            "schema_digest": contract.get("typed_request_schema_digest"),
            **typed_container_command_contract(
                operation,
                str(contract.get("typed_request_schema_digest")),
            ),
            "draft_binding": False,
            "scalar_map_entry_action": (
                "use draft-apply add_typed_fact with fact-action map-put directly; "
                "request-map-container is only for an object or array value"
            ),
            "sequence": (
                "root argv is only for top-level handles; returned children use the "
                "matching nested argv unchanged; then append/map-put that child; "
                "disclosure never consumes or changes the Draft revision; never "
                "mix schema digest with parent lineage; add --member-key only when "
                "branch_disclosure returns it"
            ),
        },
        "apply": apply_contract,
        "check": {
            "subcommand": "draft-check",
            "gateway_argv": [
                "draft-check",
                "<draft_id>",
                "--task-authority",
                "<task_authority>",
                "--expected-revision",
                "<revision>",
            ],
        },
        "seal": {
            "subcommand": "preview-from-draft",
            "gateway_argv": [
                "preview-from-draft",
                "<draft_id>",
                "--task-authority",
                "<task_authority>",
                "--expected-revision",
                "<revision>",
                "--apply",
            ],
        },
        "cancel": {
            "subcommand": "draft-cancel",
            "gateway_argv": [
                "draft-cancel",
                "<draft_id>",
                "--task-authority",
                "<task_authority>",
                "--expected-revision",
                "<revision>",
            ],
        },
        "check_subcommand": "draft-check",
        "seal_subcommand": "preview-from-draft",
        "cancel_subcommand": "draft-cancel",
        "complete_request_authored_by_gateway": True,
    }


def describe_operation_schema(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    if args.operation == "waapi.call":
        raise OperationContractError(
            "INTERNAL_CANONICAL_OPERATION",
            "waapi.call is an internal canonical transaction representation; "
            "use request-schema with the exact reflected WAAPI URI.",
            details={
                "operation": "waapi.call",
                "next_command": "request-schema <exact-waapi-uri>",
            },
        )
    spec = describe_operation(args.operation)
    request_version = resolve_operation_schema_version(args, env=env)
    input_mode = (
        operation_input_mode(spec.name, request_version)
        if request_version in spec.supported_versions
        else None
    )
    normal_composer = input_mode == COMPOSER_INPUT_MODE
    normal_business = input_mode == BUSINESS_DECLARATION_INPUT_MODE
    normal_inline = input_mode == INLINE_TYPED_INPUT_MODE
    unsupported_version = (
        request_version is not None
        and request_version not in spec.supported_versions
    )
    if unsupported_version:
        operation_projection = spec.as_compact_dict()
        operation_projection.pop("required_arguments", None)
        operation_projection.pop("optional_arguments", None)
        operation_projection["availability"] = {
            "status": "unsupported_version",
            "requested_version": request_version,
            "supported_versions": list(spec.supported_versions),
        }
    else:
        operation_projection = (
            composer_operation_projection(spec, version=request_version)
            if normal_composer or normal_business or normal_inline
            else spec.as_dict(version=request_version)
        )
    payload = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": "ok" if spec.implemented else "unsupported_boundary",
        "command": args.command,
        "offline": True,
    }
    if request_version is not None:
        payload["version"] = request_version
    if normal_composer and request_version is not None:
        payload["composer"] = operation_composer_input_contract(
            spec.name,
            request_version,
        )
        if args.design:
            composer = payload["composer"]
            composer.pop("seal", None)
            composer["start"] = design_start(composer["start"])
    if normal_business and request_version is not None:
        business_contract = operation_business_contract(
            spec.name,
            request_version
        )
        if spec.name == "object.set":
            # Both declarations use the identical owned-input contract.
            # Disclose it once and use an exact response-local JSON Pointer
            # for the replacement form, preserving the complete rules.
            business_contract["reference_values"]["replace_owned_control_input"]["new_input"] = {
                "$ref": "#/business_adapter/rtpc_declaration/new_control_input"
            }
        start = dict(business_contract["start"])
        if args.design:
            start = design_start(start)
            if "commands" in business_contract:
                business_contract["commands"] = [
                    step for step in business_contract["commands"] if step != "preview-from-draft"
                ]
        gateway_argv = start.pop("gateway_argv", None)
        if gateway_argv is not None:
            start.pop("copy_instruction", None)
            start["next_command"] = gateway_copy.transaction_next_command(
                "draft-start",
                gateway_argv,
                state_dir=args.state_dir,
            )
        business_contract["start"] = start
        payload["business_adapter"] = business_contract
    payload["operation"] = operation_projection
    if normal_inline and request_version is not None:
        operation_projection["input_mode"] = INLINE_TYPED_INPUT_MODE
        payload["typed_operation"] = inline_operation_contract(
            spec.name,
            request_version,
            design=args.design,
        )
    return payload
