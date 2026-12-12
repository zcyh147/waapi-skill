"""Return a compact business receipt with the allowed continuation."""

from __future__ import annotations

from typing import Any, Mapping

from . import gateway_copy
from .audio_import_business_contracts import AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS
from .business_adapters import business_adapter
from .canonical import canonical_sha256
from .gateway_contracts import GATEWAY_RESULT_CONTRACT
from .gateway_copy import operation_draft_exact_copy_binding, operation_draft_prefix_copy_binding
from .gateway_draft_actions import _business_next_action_binding
from .gateway_errors import GatewayInputError
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS


def _add_field_browsing(value: Any) -> None:
    if isinstance(value, dict):
        prefix = value.get("fixed_argv_prefix", ())
        if "draft-discover-fields" in prefix or "draft-discover-fields" in str(value.get("fixed_argv_prefix_copy", "")):
            value["selection_modes"] = {
                "list": "replace --meaning with --list; optional --page-size 1..64 and returned --page",
                "exact_detail_and_handle": "replace --meaning with --selection copied from this Draft/scope list",
                "search": "--meaning is auxiliary lexical discovery",
                "selection_authority": "read-only until normal Field Handle validation; never a mutation authorization",
            }
        for child in tuple(value.values()):
            _add_field_browsing(child)
    elif isinstance(value, list):
        for child in value:
            _add_field_browsing(child)


def _compact_business_binding_continuation(value: Any) -> Any:
    """Remove repeated argv arrays while preserving every copy-ready route."""

    if isinstance(value, Mapping):
        return {
            str(key): _compact_business_binding_continuation(nested)
            for key, nested in value.items()
            if key not in {"fixed_argv_prefix", "fixed_full_argv"}
        }
    if isinstance(value, list):
        return [
            _compact_business_binding_continuation(nested)
            for nested in value
        ]
    return value


def _compact_object_set_update_continuation(
    value: Mapping[str, Any],
    *,
    command: str,
    draft_id: str,
    task_authority: str,
) -> dict[str, Any]:
    """Keep only phase-relevant object.set follow-ups Agent-visible.

    The complete capability catalog remains available through one exact
    ``draft-inspect`` continuation. Repeating every long-tail action and copy
    policy after each binding or field discovery can exceed an Agent shell view
    even though the JSON result itself is complete.
    """

    object_binding = value.get("object_binding")
    compact_object_binding = (
        {
            key: object_binding[key]
            for key in (
                "by_id",
                "by_path_segments",
                "event_action_by_event_path_segments",
                "selection_rule",
                "result_validation_rule",
                "result",
            )
            if key in object_binding
        }
        if isinstance(object_binding, Mapping)
        else None
    )
    if command == "draft-declare-existing" and compact_object_binding:
        complete_object_binding = compact_object_binding
        by_id = compact_object_binding.get("by_id")
        by_path = compact_object_binding.get("by_path_segments")
        by_event = compact_object_binding.get(
            "event_action_by_event_path_segments"
        )
        if all(
            isinstance(route, Mapping)
            for route in (by_id, by_path, by_event)
        ):
            compact_object_binding = {
                key: by_id[key]
                for key in (
                    "fixed_argv_prefix_copy",
                    "fixed_argv_prefix_copy_instruction",
                )
                if key in by_id
            }
            compact_object_binding.update(
                {
                    "choose_exactly_one_selector_form": True,
                    "selector_forms": {
                        "by_id": by_id.get("append"),
                        "by_path_segments": {
                            "append_repeated": by_path.get(
                                "append_repeated"
                            ),
                            "segment_order": by_path.get("segment_order"),
                        },
                        "event_action_by_event_path_segments": {
                            "append_repeated": by_event.get(
                                "append_repeated"
                            ),
                            "segment_order": by_event.get("segment_order"),
                            "gateway_owned_resolution": by_event.get(
                                "gateway_owned_resolution"
                            ),
                        },
                    },
                    "selection_rule": complete_object_binding.get(
                        "selection_rule"
                    ),
                    "result": complete_object_binding.get("result"),
                }
            )
    inspect_argv = [
        "python",
        gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
        "gateway.py",
        "draft-inspect",
        draft_id,
        "--task-authority",
        task_authority,
    ]
    compact: dict[str, Any] = {
        key: value[key]
        for key in (
            "contract",
            "required_next_phase",
        )
        if key in value
    }
    if command == "draft-bind-object" and "existing_target_count_decision" in value:
        compact["existing_target_count_decision"] = value[
            "existing_target_count_decision"
        ]
    if (
        command in {"draft-bind-object", "draft-declare-existing"}
        and compact_object_binding
    ):
        compact["object_binding"] = compact_object_binding
    common_actions = {
        "draft-bind-object": [
            "field_discovery",
            "declare_existing",
            "declare_existing_batch",
            "declare_new",
            "declare_rtpc",
        ],
        "draft-discover-fields": [
            "field_discovery",
            "declare_existing",
            "declare_existing_batch",
            "declare_rtpc",
        ],
        "draft-declare-existing": [
            "completion_candidate",
        ],
        "draft-declare-existing-batch": [
            "completion_candidate",
        ],
    }.get(command, [])
    for key in common_actions:
        if key in value:
            action = value[key]
            if key == "field_discovery" and command == "draft-bind-object":
                # Scope selectors are already disclosed beside this route.
                # Retain the copy-ready List discovery choice here; its full
                # provenance/selection guidance remains in draft-inspect.
                action = {
                    **action,
                    "documented_lists": {
                        "append": action["documented_lists"]["append"],
                        "details_via": "more_actions",
                    },
                }
            elif key == "field_discovery" and command == "draft-discover-fields":
                # The selected handles and metadata are the useful result now.
                # Further discovery keeps its complete copy-ready routes in the
                # already disclosed exact draft-inspect continuation.
                action = {
                    "available_via": "more_actions",
                    "use_when": "additional_fields_or_other_scopes_are_needed",
                }
            elif key == "declare_rtpc":
                action = {
                    "available_via": "more_actions",
                    "use_when": "an_rtpc_outcome_is_requested",
                }
            elif key == "declare_existing" and isinstance(action, Mapping):
                action = {
                    **action,
                    "cardinality": "exactly_one_declaration_per_command",
                    "repeat_rule": (
                        "after_each_success_copy_the_next_response_revision_and_"
                        "submit_the_next_declaration_separately"
                    ),
                }
            elif key == "declare_existing_batch" and isinstance(action, Mapping):
                action = {
                    name: action[name]
                    for name in (
                        "fixed_argv_prefix_copy",
                        "fixed_argv_prefix_copy_instruction",
                        "append_repeated",
                        "row_value_orders",
                        "gateway_disambiguation",
                        "precondition",
                        "field_selection_rule",
                    )
                    if name in action
                    # Binding replies already state this requirement in the
                    # target-count decision; draft-inspect retains it in full.
                    and not (name == "precondition" and command == "draft-bind-object"
                             and "existing_target_count_decision" in value)
                }
            compact[key] = action
    compact["more_actions"] = {
        "use_only_when_common_followups_cannot_express_the_user_intent": True,
        **_compact_business_binding_continuation(
            operation_draft_exact_copy_binding(inspect_argv)
        ),
    }
    for key in (
        "shell_tool_timeout_ms",
        "then_read_next_response",
        "precompute_or_increment_revision",
    ):
        if key in value:
            compact[key] = value[key]
    return compact


def _import_batch_receipt(draft, next_action_binding, *, record, prior_record, state_dir, task_authority):
    declarations = draft.get("declarations")
    if not isinstance(declarations, list) or not declarations:
        raise GatewayInputError(
            "Audio import batch receipt is unavailable."
        )
    check_argv = [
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
    append_import_chunk = next_action_binding.get(
        "declare_import_batch"
    )
    if not isinstance(append_import_chunk, Mapping):
        raise GatewayInputError(
            "Audio import chunk continuation is unavailable."
        )
    compact_append = _compact_business_binding_continuation(
        append_import_chunk
    )
    if not isinstance(compact_append, Mapping):  # pragma: no cover
        raise GatewayInputError(
            "Audio import chunk continuation is malformed."
        )
    append_import_chunk = {
        key: compact_append[key]
        for key in (
            "fixed_argv_prefix_copy",
            "fixed_argv_prefix_copy_instruction",
            "row_order",
            "rows_per_command",
            "row_completeness",
            "row_requirements",
            "dependency_closure",
        )
    }
    raw_object_binding = next_action_binding.get("object_binding")
    by_path_binding = (
        raw_object_binding.get("by_path_segments")
        if isinstance(raw_object_binding, Mapping)
        else None
    )
    if not isinstance(by_path_binding, Mapping):
        raise GatewayInputError(
            "Audio import path binding continuation is unavailable."
        )
    compact_path_binding = _compact_business_binding_continuation(
        by_path_binding
    )
    if not isinstance(compact_path_binding, Mapping):  # pragma: no cover
        raise GatewayInputError(
            "Audio import path binding continuation is malformed."
        )
    bind_additional_object = {
        key: compact_path_binding[key]
        for key in (
            "fixed_argv_prefix_copy",
            "fixed_argv_prefix_copy_instruction",
            "append_repeated",
        )
    }
    next_action_binding = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "required_next_phase": (
            "bind_all_remaining_user_requested_dependencies_before_append_"
            "next_import_chunk_or_use_draft_next_command_when_complete"
        ),
        "bind_additional_object_by_path_segments": bind_additional_object,
        "append_import_chunk": append_import_chunk,
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
    }
    draft = {
        key: draft[key]
        for key in (
            "contract",
            "draft_id",
            "lifecycle_state",
            "revision",
            "binding",
        )
        if key in draft
    }
    declaration_ids = [
        row.get("declaration_id")
        for row in declarations
        if isinstance(row, Mapping)
    ]
    if (
        len(declaration_ids) != len(declarations)
        or not all(isinstance(value, str) for value in declaration_ids)
    ):
        raise GatewayInputError(
            "Audio import batch receipt has invalid declaration identities."
        )
    switch_assignment_count = sum(
        1
        for row in declarations
        if isinstance(row, Mapping)
        and isinstance(row.get("fields"), Mapping)
        and "switch_value" in row["fields"]
    )
    prior_declaration_count = 0
    if prior_record is not None and prior_record.composition is not None:
        prior_session = prior_record.composition.get(
            "business_session"
        )
        if isinstance(prior_session, Mapping):
            prior_declarations = prior_session.get("declarations")
            if isinstance(prior_declarations, list):
                prior_declaration_count = len(prior_declarations)
    chunk_declaration_count = len(declarations) - prior_declaration_count
    if not 1 <= chunk_declaration_count <= AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS:
        raise GatewayInputError(
            "Audio import chunk receipt has an invalid declaration count."
        )
    draft["batch_receipt"] = {
        "contract": (
            "waapi-skill.business-declaration-batch-receipt/v1"
        ),
        "chunk_declaration_count": chunk_declaration_count,
        "cumulative_declaration_count": len(declarations),
        "switch_assignment_count": switch_assignment_count,
    }
    draft["response_integrity"] = {
        "complete": True,
        "truncated": False,
        "projection": "business_declaration_batch_receipt_and_check",
        "compact_projection_is_not_truncation": True,
    }
    draft["next_command"] = gateway_copy.transaction_next_command(
        "draft-check",
        check_argv[3:],
        state_dir=state_dir,
    )
    return draft, next_action_binding


def _import_declaration_receipt(draft, *, record, task_authority):
    declarations = draft.get("declarations")
    if not isinstance(declarations, list) or not declarations:
        raise GatewayInputError(
            "Audio import declaration receipt is unavailable."
        )
    check_argv = [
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
    next_action_binding = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "required_next_phase": "check_complete_business_declaration",
        "check": {
            **operation_draft_prefix_copy_binding(check_argv),
            "append": [],
        },
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    draft = {
        key: draft[key]
        for key in (
            "contract",
            "draft_id",
            "lifecycle_state",
            "revision",
            "binding",
            "business_revision",
        )
        if key in draft
    }
    draft["declaration_receipt"] = declarations[-1]
    draft["declarations_summary"] = {
        "count": len(declarations),
        "canonical_sha256": canonical_sha256(declarations),
    }
    draft["response_integrity"] = {
        "complete": True,
        "truncated": False,
        "projection": "business_declaration_receipt_and_continuation",
        "compact_projection_is_not_truncation": True,
    }
    return draft, next_action_binding


def business_draft_receipt(command, record, draft, *, task_authority, prior_record, state_dir, offline):
    checked_business_preview = (
        command == "draft-check"
        and record.check is not None
        and record.composition.get("compound_parent") is None
    )
    next_action_binding = {} if checked_business_preview else _business_next_action_binding(
        record,
        task_authority=task_authority,
        state_dir=state_dir,
    )
    _add_field_browsing(next_action_binding)
    adapter = business_adapter(record.operation)
    audio_import_declaration_receipt = (
        record.operation == "audio.import"
        and command
        in {
            "draft-declare-import-batch",
            "draft-declare-new",
            "draft-declare-existing",
        }
    )
    compact_business_update = (
        record.check is None
        and not audio_import_declaration_receipt
        and (
            command
            in {
                "draft-bind-object",
                "draft-discover-fields",
                "draft-discover-types",
            }
            or adapter.accepts_update_command(command)
            or command == "draft-declare-existing-batch"
        )
    )
    if compact_business_update:
        declared_object: dict[str, str] | None = None
        if command in {"draft-declare-new", "draft-declare-existing", "draft-declare-rtpc"}:
            declarations = draft.get("declarations")
            if isinstance(declarations, list) and declarations:
                latest = declarations[-1]
                if (
                    isinstance(latest, Mapping)
                    and isinstance(latest.get("declaration_id"), str)
                    and isinstance(latest.get("result_handle"), str)
                ):
                    declared_object = {
                        "declaration_id": latest["declaration_id"],
                        "result_handle": latest["result_handle"],
                    }
        next_action_binding = {
            key: value
            for key, value in next_action_binding.items()
            if key
            not in {
                "business_contract",
                "responsibility_split",
                "forbidden_inputs",
            }
        }
        next_action_binding = _compact_business_binding_continuation(
            next_action_binding
        )
        if (
            command in {
                "draft-bind-object",
                "draft-discover-fields",
                "draft-declare-existing",
                "draft-declare-existing-batch",
            }
            and record.operation == "object.set"
        ):
            next_action_binding = _compact_object_set_update_continuation(
                next_action_binding,
                command=command,
                draft_id=record.draft_id,
                task_authority=(
                    task_authority or "<task-authority-from-draft-start>"
                ),
            )
        draft = {
            key: draft[key]
            for key in (
                "contract",
                "draft_id",
                "lifecycle_state",
                "revision",
                "binding",
                "business_revision",
            )
            if key in draft
        }
        if declared_object is not None:
            draft["declared_object"] = declared_object
        draft["response_integrity"] = {
            "complete": True,
            "truncated": False,
            "projection": (
                "bound_object_and_copy_ready_continuation"
                if command == "draft-bind-object"
                else "business_update_and_copy_ready_continuation"
            ),
            "compact_projection_is_not_truncation": True,
        }
    if (
        record.operation == "audio.import"
        and record.check is None
        and command == "draft-declare-import-batch"
    ):
        draft, next_action_binding = _import_batch_receipt(
            draft, next_action_binding, record=record, prior_record=prior_record,
            state_dir=state_dir, task_authority=task_authority,
        )
    elif (
        record.operation == "audio.import"
        and record.check is None
        and command in {"draft-declare-new", "draft-declare-existing"}
    ):
        draft, next_action_binding = _import_declaration_receipt(
            draft, record=record, task_authority=task_authority,
        )
    if checked_business_preview:
        draft["construction_state"] = {
            "draft_complete": True,
            "preview_created": False,
            "required_next_phase": "preview-from-draft",
            "sole_continuation_source": "/next_command",
        }
    else:
        draft["next_action_binding"] = next_action_binding
        draft["agent_control"] = {
            "terminal": False,
            "required_outcome_before_reply": "preview_or_structured_refusal",
            "next": "follow_next_action_binding",
            "reply_or_claim_preview_now": "invalid",
        }
    return {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": record.state.value,
        "command": command,
        "offline": offline,
        "draft": draft,
    }
