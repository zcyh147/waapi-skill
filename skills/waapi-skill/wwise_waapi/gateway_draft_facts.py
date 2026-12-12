"""Project current facts, compact atomic updates, checks and seals."""

from __future__ import annotations

import json
import math
from typing import Any, Mapping, Sequence

from .authoring_layout_business import LAYOUT_MUTATION_URIS
from .authoring_model_business import MODEL_OPERATIONS
from .canonical import canonical_sha256
from .gateway_draft_containers import (
    _operation_draft_node_batch_continuation,
    _operation_draft_resume_previous_container_payload,
)
from .gateway_errors import GatewayInputError
from .gateway_schema_binding import public_typed_contract
from .operation_composer import (
    composition_projection,
    operation_draft_construction_boundary,
    operation_draft_public_projection,
)
from .operation_drafts import OperationDraftRecord, OperationDraftState
from .operation_registry import operation_uses_business_declaration
from .typed_operations import draft_operation_request_contract


def _operation_draft_projection_handles(value: Any) -> set[str]:
    handles: set[str] = set()
    if isinstance(value, Mapping):
        handle = value.get("handle")
        if isinstance(handle, str):
            handles.add(handle)
        for nested in value.values():
            handles.update(_operation_draft_projection_handles(nested))
    elif isinstance(value, list):
        for nested in value:
            handles.update(_operation_draft_projection_handles(nested))
    return handles


def _operation_draft_projection_handles_in_order(value: Any) -> tuple[str, ...]:
    handles: list[str] = []
    seen: set[str] = set()

    def visit(item: Any) -> None:
        if isinstance(item, Mapping):
            handle = item.get("handle")
            if isinstance(handle, str) and handle not in seen:
                seen.add(handle)
                handles.append(handle)
            for nested in item.values():
                visit(nested)
        elif isinstance(item, list):
            for nested in item:
                visit(nested)

    visit(value)
    return tuple(handles)


def _operation_draft_facts_summary(current_facts: list[Any]) -> dict[str, Any]:
    return {
        "contract": "waapi-skill.operation-draft-facts-summary/v1",
        "target_count": len(current_facts),
        "handle_count": len(_operation_draft_projection_handles(current_facts)),
        "canonical_sha256": canonical_sha256(current_facts),
    }


def _operation_draft_compact_action_projection(
    *,
    actions: Sequence[Mapping[str, Any]],
    prior_record: OperationDraftRecord,
    record: OperationDraftRecord,
    current_facts: list[Any],
) -> dict[str, Any]:
    if (
        prior_record.composition is None
        or record.composition is None
        or prior_record.operation != record.operation
        or prior_record.version != record.version
    ):
        raise GatewayInputError(
            "Compact Draft action projection requires one bound Composer transition."
        )
    prior_facts = composition_projection(
        prior_record.operation,
        prior_record.version,
        prior_record.composition,
    )["current_facts"]
    prior_handles = _operation_draft_projection_handles(prior_facts)
    if not actions:
        raise GatewayInputError("Compact Draft action result lacks its action batch.")
    action = actions[-1]
    action_name = action.get("action")
    if not isinstance(action_name, str) or not action_name:
        raise GatewayInputError("Compact Draft action result lacks its action name.")
    affected_handles = sorted(
        {
            value
            for row in actions
            for key, value in row.items()
            if key.endswith("_handle") and isinstance(value, str)
        }
    )
    action_result: dict[str, Any] = {
        "contract": "waapi-skill.operation-draft-action-result/v1",
        "action": action_name,
        "created_handles": [
            handle
            for handle in _operation_draft_projection_handles_in_order(current_facts)
            if handle not in prior_handles
        ],
        "affected_handles": affected_handles,
    }
    fact_action = action.get("fact_action")
    field_handle = action.get("field_handle")
    value = action.get("value")
    key = action.get("key")
    dynamic_field = (
        field_handle
        if isinstance(field_handle, str) and field_handle.startswith("trm1-")
        else None
    )
    dynamic_value = (
        value
        if isinstance(value, str) and value.startswith("trm1-")
        else None
    )
    if fact_action in {"append", "set", "map-put", "choose-dynamic"} and (
        dynamic_field is not None or dynamic_value is not None
    ):
        continuation: dict[str, Any] = {
            "source": "most_recent_typed_container_handle_response",
            "response_was_complete_not_truncated": True,
            "current_handle": dynamic_field or dynamic_value,
            "completed_fact_action": fact_action,
            "next_rule": (
                "map_put_the_same_key_from_its_disclosed_choice"
                if fact_action == "choose-dynamic"
                else (
                    "continue_with_child_contract_facts_for_the_appended_value"
                    if fact_action == "append" and dynamic_value is not None
                    else (
                        "continue_with_the_next_business_present_child_contract_"
                        "fact_in_queue_index_order"
                    )
                )
            ),
            "stop_cancel_or_claim_truncation_before_current_root_is_complete": (
                "invalid"
            ),
        }
        if isinstance(key, str):
            continuation["current_key"] = key
        if fact_action == "map-put" and dynamic_value is not None:
            continuation["next_rule"] = (
                "resume_previous_container_response_after_deferred_fact_queue"
            )
            continuation["resume_previous_container_response"] = (
                _operation_draft_resume_previous_container_payload(
                    response_handle=dynamic_value,
                    completed_candidate="deferred_fact_queue",
                    operation=record.operation,
                    version=record.version,
                    actions=actions,
                )
            )
        action_result["construction_continuation"] = continuation
    if action.get("fact_action") == "choose" and isinstance(
        action.get("value"), str
    ):
        field_payloads = draft_operation_request_contract(
            record.operation, record.version
        ).gateway_field_payloads()
        selected_handle = action["value"]
        selected = next(
            (
                field
                for field in field_payloads
                if field.get("handle") == selected_handle
            ),
            None,
        )
        constants = (
            selected.get("branch_choice_constants")
            if isinstance(selected, Mapping)
            else None
        )
        if isinstance(constants, Mapping) and constants:
            required_followups: list[dict[str, Any]] = []
            for field in field_payloads:
                name = field.get("name")
                if (
                    field.get("parent_handle") != selected_handle
                    or not isinstance(name, str)
                    or name not in constants
                ):
                    continue
                value = constants[name]
                if isinstance(value, bool):
                    value_type, value_text = "boolean", "true" if value else "false"
                elif isinstance(value, int):
                    value_type, value_text = "integer", str(value)
                elif isinstance(value, float) and math.isfinite(value):
                    value_type, value_text = (
                        "number",
                        json.dumps(value, ensure_ascii=False, allow_nan=False),
                    )
                elif isinstance(value, str):
                    value_type, value_text = "string", value
                else:
                    raise GatewayInputError(
                        "Selected branch constant has an unsupported typed value."
                    )
                required_followups.append(
                    {
                        "reason": "selected_branch_constant",
                        "typed_fact_arguments": [
                            "--action",
                            "add_typed_fact",
                            "--fact-action",
                            "set",
                            "--field-handle",
                            field["handle"],
                            "--value-type",
                            value_type,
                            "--fact-value",
                            value_text,
                        ],
                    }
                )
            if required_followups:
                action_result["required_followup_facts"] = required_followups
    return {
        "current_facts_summary": _operation_draft_facts_summary(current_facts),
        "action_result": action_result,
    }


def draft_facts(command, record, *, compact_actions, prior_record):
    read_only_draft = (
        record.operation not in LAYOUT_MUTATION_URIS | MODEL_OPERATIONS
        and record.operation.startswith("ak.")
        and public_typed_contract(record.version, record.operation).effect == "read"
    )

    if record.composer_digest is not None and record.composition is not None:
        projection = composition_projection(
            record.operation,
            record.version,
            record.composition,
        )
        if record.state is not OperationDraftState.EDITABLE:
            projection["allowed_actions"] = []
            if record.state in {
                OperationDraftState.CANCELLED,
                OperationDraftState.EXPIRED,
            }:
                projection["missing_fields"] = []
                projection["missing_fields_status"] = "lifecycle_terminal"
        if record.check is None:
            projection["check"] = None
        else:
            projection["check"] = {
                "status": "passed",
                "checked_at": record.check["checked_at"],
                "source_revision": record.check["source_revision"],
                "request_digest": record.check["request_digest"],
            }
            if record.state is OperationDraftState.EDITABLE:
                projection["allowed_actions"] = [
                    action
                    for action in projection["allowed_actions"]
                    if action != "check"
                ]
                projection["allowed_actions"].extend(
                    ["check", "preview-from-draft"]
                )
            if command == "draft-check" and not operation_uses_business_declaration(
                record.operation,
                record.version,
            ):
                current_facts = projection.pop("current_facts")
                if not isinstance(current_facts, list):
                    raise GatewayInputError(
                        "Checked Draft projection requires bounded current facts."
                    )
                projection["current_facts_summary"] = (
                    _operation_draft_facts_summary(current_facts)
                )
                projection["response_integrity"] = {
                    "complete": True,
                    "truncated": False,
                    "projection": "checked_draft_receipt",
                    "compact_projection_is_not_truncation": True,
                    "draft_inspect_required_before_preview": False,
                }
                projection["construction_state"] = {
                    "draft_complete": True,
                    "preview_created": False,
                    "required_next_phase": "preview-from-draft",
                    "execute_returned_next_command_exactly": True,
                    "construction_boundary": (
                        operation_draft_construction_boundary(
                            read_only=read_only_draft
                        )
                    ),
                }
        if record.seal is None:
            projection["seal"] = None
        else:
            projection["seal"] = {
                "status": (
                    "sealed"
                    if record.state is OperationDraftState.SEALED
                    else "reserved"
                ),
                "source_revision": record.seal["source_revision"],
                "transaction_id": record.seal["transaction_id"],
                "artifact_hash": record.seal["artifact_hash"],
            }
        if compact_actions is not None:
            if command != "draft-apply" or prior_record is None:
                raise GatewayInputError(
                    "Compact Draft action projection is valid only for draft-apply."
                )
            current_facts = projection.pop("current_facts")
            if not isinstance(current_facts, list):
                raise GatewayInputError(
                    "Compact Draft action projection requires bounded current facts."
                )
            projection.update(
                _operation_draft_compact_action_projection(
                    actions=compact_actions,
                    prior_record=prior_record,
                    record=record,
                    current_facts=current_facts,
                )
            )
            if len(compact_actions) > 1:
                action_result = projection.get("action_result")
                if not isinstance(action_result, dict):
                    raise GatewayInputError(
                        "Compact Draft batch projection lacks its action result."
                    )
                action_result["last_action"] = action_result.pop("action")
                action_result["action"] = "batch"
                action_result["action_count"] = len(compact_actions)
                action_result["applied_atomically"] = True
                batch_continuation = _operation_draft_node_batch_continuation(
                    compact_actions,
                    operation=record.operation,
                    version=record.version,
                )
                if batch_continuation is None:
                    action_result.pop("construction_continuation", None)
                else:
                    action_result["construction_continuation"] = batch_continuation
            projection["schema_required_fields_status"] = projection.pop(
                "missing_fields_status"
            )
            projection["response_integrity"] = {
                "complete": True,
                "truncated": False,
                "projection": "action_delta_and_draft_receipt",
                "compact_projection_is_not_truncation": True,
                "construction_boundary": (
                    operation_draft_construction_boundary(
                        read_only=read_only_draft
                    )
                ),
            }
            projection = {
                key: projection[key]
                for key in (
                    "schema_required_fields_status",
                    "current_facts_summary",
                    "action_result",
                    "response_integrity",
                )
            }
    else:
        projection = {
            "current_facts": [],
            "missing_fields": [],
            "missing_fields_status": "no_operation_adapter",
            "allowed_actions": (
                ["inspect", "cancel"]
                if record.state is OperationDraftState.EDITABLE
                else []
            ),
        }
    projection = operation_draft_public_projection(projection)
    return projection
