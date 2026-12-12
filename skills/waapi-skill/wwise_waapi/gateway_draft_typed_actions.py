"""Choose typed fact batches, container followups and completion candidates."""

from __future__ import annotations

from typing import Any, Mapping

from . import gateway_copy
from .business_adapters import business_adapter
from .gateway_container_continuations import _root_dynamic_disclosure_commands
from .gateway_copy import (
    OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT,
    operation_draft_prefix_copy_binding,
)
from .gateway_errors import GatewayInputError, require_mapping
from .gateway_operation_schema import operation_composer_input_contract
from .operation_composer import MAX_TYPED_ACTIONS_PER_APPLY
from .operation_registry import operation_uses_business_declaration
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS
from .typed_operations import DRAFT_TYPED_OPERATIONS, draft_operation_request_contract
from .typed_requests import request_contract


def _typed_batch_disclosures(record, next_action_binding):
    typed_draft_contract = (
        request_contract(record.version, record.operation)
        if record.operation.startswith("ak.")
        else draft_operation_request_contract(
            record.operation,
            record.version,
        )
    )
    next_action_binding["typed_fact_batch_discipline"] = {
        "batch_size": "6 until fewer than 6 facts remain",
        "final_batch": (
            "include every remaining complete action; never split"
        ),
        "top_level_facts_before_dynamic_disclosure": True,
        "branch_choice_requires_selected_branch_facts": True,
        "schema_candidates_without_business_values": "skip",
    }
    next_action_binding["selected_branch_fact_completion"] = {
        "choose_only": "invalid",
        "same_batch_before_next_top_level_fact": True,
        "path_selector_exact_sequence": [
            "choose branch handle with the path choice handle",
            "set selected path choice kind handle to string path",
            "set selected path choice value handle to the exact business path",
        ],
        "exact_type_name_selector_exact_sequence": [
            "choose branch handle with the exact-type-name choice handle",
            "set selected choice kind handle to string exact-type-name",
            "set selected choice type handle to the exact business object type",
            "set selected choice name handle to the exact business object name",
        ],
        "copy_handles_from_operation_schema_exactly": True,
    }
    root_disclosures = _root_dynamic_disclosure_commands(
        typed_draft_contract
    )
    if root_disclosures["rows"]:
        next_action_binding["root_dynamic_disclosure_commands"] = (
            root_disclosures
        )
    next_action_binding["next_phase_decision"] = {
        "business_presence_source": "current_user_business_request",
        "evaluate_in_order": [
            {
                "candidate": "remaining_top_level_fact_batch",
                "condition": (
                    "unsubmitted_top_level_or_selected_branch_fact_is_present"
                ),
                "action": (
                    "use_fixed_argv_prefix_for_next_full_or_final_batch"
                ),
            },
            {
                "candidate": "dynamic_disclosure",
                "condition": (
                    "no_remaining_top_level_or_selected_branch_fact"
                ),
            },
        ],
        "first_true_candidate_is_the_only_next_phase": True,
    }
    next_action_binding["prompt_fact_completion_guard"] = {
        "schema_optional_is_not_evidence_of_prompt_absence": True,
        "account_for_every_prompt_present_scalar_array_item_and_map_entry": True,
        "copy_boolean_values_exactly": True,
        "infer_or_replace_prompt_values": "invalid",
    }
    return typed_draft_contract


def _compact_followups(record, draft, next_action_binding, *, task_authority, typed_draft_contract):
    action_result = draft.get("action_result")
    construction_continuation = (
        action_result.get("construction_continuation")
        if isinstance(action_result, Mapping)
        else None
    )
    resume_previous = (
        construction_continuation.get(
            "resume_previous_container_response"
        )
        if isinstance(construction_continuation, Mapping)
        else None
    )
    if isinstance(resume_previous, Mapping):
        for stale_key in (
            "typed_fact_batch_discipline",
            "selected_branch_fact_completion",
            "root_dynamic_disclosure_commands",
            "next_phase_decision",
        ):
            next_action_binding.pop(stale_key, None)
        next_action_binding["resume_previous_container_response"] = dict(
            resume_previous
        )
    if (
        draft.get("schema_required_fields_status") == "complete"
    ):
        completion_argv = [
            "python",
            gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
            "gateway.py",
            "draft-check",
            record.draft_id,
            "--task-authority",
            task_authority or "<task-authority-from-draft-start>",
            "--expected-revision",
            str(record.revision),
        ]
        completion_candidate = {
            "condition": (
                "all_current_business_request_facts_and_disclosures_submitted"
            ),
            "business_completion_check": {
                "source": "current_user_business_request",
                "schema_required_fields_complete_is_insufficient": True,
                "all_user_present_optional_map_and_constant_facts_required": True,
                "exact_values_and_object_types_required": True,
            },
            "is_next_command_when_condition_true": True,
            "fixed_argv_prefix": completion_argv,
            "copy_exactly": True,
            "copy_instruction": {
                "contract": (
                    OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT
                ),
                "source_field": "copy_command",
                "action": "execute_verbatim_as_one_shell_tool_call",
                "forbidden_transformations": [
                    "reconstruct",
                    "shorten",
                    "normalize",
                    "substitute_path_segments",
                    "select_another_field",
                ],
            },
            "copy_command": gateway_copy.operation_draft_copy_command(
                completion_argv
            ),
            "allowed_suffix_source": (
                "request_schema_terminal_arguments_only"
            ),
            "draft_apply_action_check": "invalid",
            "when_condition_false": (
                "continue_with_one_atomic_typed_action_batch_or_dynamic_disclosure"
            ),
        }
        if typed_draft_contract is not None:
            terminal_arguments = typed_draft_contract.as_gateway_payload().get(
                "result_filter"
            )
            if isinstance(terminal_arguments, Mapping):
                completion_candidate[
                    "request_schema_terminal_arguments"
                ] = {
                    "source_pointer": "/request-schema/result_filter",
                    "append_before_execute": True,
                    "contract": dict(terminal_arguments),
                }
        next_action_binding["completion_candidate"] = completion_candidate
    followups = (
        action_result.get("required_followup_facts")
        if isinstance(action_result, Mapping)
        else None
    )
    prefix = next_action_binding.get("fixed_argv_prefix")
    if isinstance(followups, list) and isinstance(prefix, list):
        for followup in followups:
            arguments = (
                followup.get("typed_fact_arguments")
                if isinstance(followup, dict)
                else None
            )
            if not isinstance(arguments, list):
                continue
            followup.update(
                {
                    "is_next_command": True,
                    "literal_copy_policy": {
                        "copy_fixed_full_argv_exactly": True,
                        "business_value_substitution": "invalid",
                    },
                    "fixed_full_argv": [*prefix, *arguments],
                }
            )


def editable_typed_draft(command, record, draft, *, compact_actions, task_authority):
    generic_typed_draft = record.operation.startswith("ak.") or (
        record.operation in DRAFT_TYPED_OPERATIONS
        and record.operation != "waapi.undoGroup"
    )
    next_action_binding: dict[str, Any] = {
        "contract": "waapi-skill.operation-draft-next-action/v1",
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
    }
    if (
        command == "draft-start"
        and compact_actions is None
        and record.check is None
        and not generic_typed_draft
    ):
        composer_input = operation_composer_input_contract(
            record.operation,
            record.version,
        )
        apply_contract = require_mapping(
            composer_input.get("apply"),
            "operation Composer apply contract",
        )
        action_argv = require_mapping(
            apply_contract.get("action_argv"),
            "operation Composer action argv",
        )
        allowed_actions = draft.get("allowed_actions")
        if not isinstance(allowed_actions, list):
            raise GatewayInputError(
                "Editable operation Draft lacks its allowed actions."
            )
        allowed_action_argv = {
            action: list(action_argv[action])
            for action in allowed_actions
            if isinstance(action, str) and action in action_argv
        }
        if allowed_action_argv:
            next_action_binding["allowed_action_argv"] = allowed_action_argv
            next_action_binding["action_argv_discipline"] = {
                "source": "allowed_action_argv[action-name]",
                "copy_placeholder_positions_exactly": True,
                "insert_type_only_where_template_contains_TYPE": True,
            }
        if (
            operation_uses_business_declaration(
                record.operation,
                record.version,
            )
            and business_adapter(
                record.operation
            ).requires_wwise_path_discipline
        ):
            next_action_binding["wwise_path_discipline"] = {
                "parent_source": "exact_user_supplied_business_path",
                "append_descendant": (
                    "one_literal_backslash_before_each_child_name"
                ),
                "remove_or_normalize_existing_separators": "invalid",
            }
    typed_draft_contract = None
    if generic_typed_draft:
        typed_draft_contract = _typed_batch_disclosures(record, next_action_binding)
    if compact_actions is None:
        next_action_binding.update(
            {
                "draft_id": record.draft_id,
                "expected_revision": record.revision,
                "one_atomic_action_batch_only": True,
                "minimum_actions": 1,
                "maximum_actions": MAX_TYPED_ACTIONS_PER_APPLY,
                "then_read_next_response": True,
                "precompute_or_increment_revision": False,
            }
        )
        if (
            record.revision == 1
            and record.check is None
            and generic_typed_draft
        ):
            next_action_binding.update(
                {
                    "required_next_phase": "typed_fact_batch",
                    "fact_order_source": (
                        "/operation-schema/composer/construction_order"
                        if not record.operation.startswith("ak.")
                        else "/request-schema/construction_order"
                    ),
                    "first_batch_rule": (
                        "submit the next 6 schema-ordered facts when "
                        "available; otherwise submit every remaining fact "
                        "before disclosure"
                    ),
                    "branch_choice_rule": (
                        "after choose, add required selected-branch "
                        "constant and prompt-value facts before the next "
                        "top-level fact"
                    ),
                    "dynamic_disclosure_before_first_fact": "invalid",
                }
            )
    if record.check is not None:
        next_action_binding.update(
            {
                "fixed_full_argv_template": [
                    "python",
                    gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
                    "gateway.py",
                    "preview-from-draft",
                    record.draft_id,
                    "--task-authority",
                    task_authority or "<task-authority-from-draft-start>",
                    "--expected-revision",
                    str(record.revision),
                    "--apply",
                ],
                "replace_only": (
                    []
                    if task_authority is not None
                    else ["<task-authority-from-draft-start>"]
                ),
            }
        )
    else:
        draft_apply_prefix = [
            "python",
            gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
            "gateway.py",
            "draft-apply",
            record.draft_id,
            "--task-authority",
            task_authority or "<task-authority-from-draft-start>",
            "--expected-revision",
            str(record.revision),
            "--compact",
            "--facts",
        ]
        if compact_actions is None:
            next_action_binding.update(
                operation_draft_prefix_copy_binding(draft_apply_prefix)
            )
        else:
            next_action_binding["fixed_argv_prefix"] = draft_apply_prefix
        next_action_binding.update(
            {
                "append_every_next_complete_handle_ready_typed_action_until_limit_or_new_handle_dependency": [
                    "--action",
                    "<action-name>",
                    "<typed-fact-arguments>",
                ],
                "replace_only": [
                    "<action-name>",
                    "<typed-fact-arguments>",
                ],
            }
        )
        if task_authority is None:
            next_action_binding["replace_only"].insert(
                0, "<task-authority-from-draft-start>"
            )
    if compact_actions is None:
        next_action_binding["copy_all_other_values_exactly"] = True
    elif record.check is None:
        _compact_followups(
            record, draft, next_action_binding, task_authority=task_authority,
            typed_draft_contract=typed_draft_contract,
        )
    if compact_actions is not None and "completion_candidate" in next_action_binding:
        # A long generic composition can repeat several exact root
        # disclosure commands after every atomic fact batch.  Put the
        # terminal decision first so a caller that has finished every
        # business-present fact sees the complete draft-check command in
        # the bounded stdout prefix instead of mistaking the receipt for a
        # truncated continuation.
        contract_name = next_action_binding.pop("contract")
        completion_candidate = next_action_binding.pop(
            "completion_candidate"
        )
        next_action_binding = {
            "contract": contract_name,
            "completion_candidate": completion_candidate,
            **next_action_binding,
        }
    checked_compound_child = (
        command == "draft-check"
        and record.check is not None
        and record.composition is not None
        and record.composition.get("compound_parent") is not None
    )
    if (
        not (command == "draft-check" and record.check is not None)
        or checked_compound_child
    ):
        priority_keys = (
            "contract",
            "required_next_phase",
            "fixed_argv_prefix_copy",
            "fixed_argv_prefix_copy_instruction",
            "next_phase_decision",
        )
        next_action_binding = {
            **{
                key: next_action_binding[key]
                for key in priority_keys
                if key in next_action_binding
            },
            **{
                key: value
                for key, value in next_action_binding.items()
                if key not in priority_keys
            },
        }
        draft["next_action_binding"] = next_action_binding
    if command in {
        "draft-start",
        "draft-start-undo-child",
        "draft-apply",
    }:
        agent_control = {
            "terminal": False,
            "required_outcome_before_reply": (
                "preview_or_structured_refusal"
            ),
            "next": "follow_next_action_binding",
            "reply_or_claim_preview_now": "invalid",
        }
        draft = {
            **{
                key: draft[key]
                for key in (
                    "contract",
                    "draft_id",
                    "lifecycle_state",
                    "revision",
                    "binding",
                )
            },
            "agent_control": agent_control,
            **(
                {"next_action_binding": draft["next_action_binding"]}
                if "next_action_binding" in draft
                else {}
            ),
            **{
                key: value
                for key, value in draft.items()
                if key
                not in {
                    "contract",
                    "draft_id",
                    "lifecycle_state",
                    "revision",
                    "binding",
                    "next_action_binding",
                }
            },
        }
    return draft
