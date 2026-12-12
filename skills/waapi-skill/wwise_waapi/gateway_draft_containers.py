"""Continue nested typed objects, arrays and dynamic container disclosures."""

from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence

from . import gateway_copy
from .gateway_container_continuations import (
    _dynamic_disclosure_copy_commands,
    _next_map_sibling_disclosure,
)
from .typed_operations import draft_operation_request_contract
from .typed_requests import (
    MAX_TYPED_ARRAY_ITEMS,
    TypedRequestError,
    dynamic_array_item_choices,
    dynamic_array_item_handle,
    dynamic_container_disclosure,
    dynamic_map_container_choices,
    dynamic_map_entry_handle,
    typed_schema_lineage_business_pointer,
    typed_schema_lineage_token,
)


def _operation_draft_node_batch_continuation(
    actions: Sequence[Mapping[str, Any]],
    *,
    operation: str,
    version: str,
) -> dict[str, Any] | None:
    """Resume the disclosed child after one atomic parent-plus-node batch."""

    if len(actions) < 2:
        return None
    parent_fact = actions[0]
    response_handle = parent_fact.get("value")
    if (
        parent_fact.get("action") != "add_typed_fact"
        or parent_fact.get("fact_action") not in {"append", "map-put", "set"}
        or not isinstance(response_handle, str)
        or not response_handle.startswith("trm1-")
    ):
        return None
    reachable_handles = {response_handle}
    for row in actions[1:]:
        if (
            row.get("action") != "add_typed_fact"
            or row.get("field_handle") not in reachable_handles
        ):
            return None
        nested_handle = row.get("value")
        if (
            row.get("fact_action") in {"append", "map-put", "set"}
            and isinstance(nested_handle, str)
            and nested_handle.startswith("trm1-")
        ):
            reachable_handles.add(nested_handle)
    return {
        "source": "most_recent_typed_container_handle_response",
        "response_was_complete_not_truncated": True,
        "current_handle": response_handle,
        "completed_fact_action": "batch",
        "next_rule": (
            "resume_previous_container_response_after_current_node_fact_batch"
        ),
        "stop_cancel_or_claim_truncation_before_current_root_is_complete": (
            "invalid"
        ),
        "resume_previous_container_response": (
            _operation_draft_resume_previous_container_payload(
                response_handle=response_handle,
                completed_candidate="current_node_fact_batch",
                operation=operation,
                version=version,
                actions=actions,
            )
        ),
    }


def _operation_draft_root_array_next_item_disclosure(
    *,
    operation: str,
    version: str,
    actions: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Carry the exact next direct-root array command across child receipts."""

    if not actions:
        return None
    parent_fact = actions[0]
    candidate_handles = {
        value
        for value in (parent_fact.get("field_handle"), parent_fact.get("value"))
        if isinstance(value, str) and value.startswith("trm1-")
    }
    if not candidate_handles:
        return None
    contract = draft_operation_request_contract(operation, version)
    for field in contract.fields:
        if field.parent_handle is not None or field.shape != "array":
            continue
        for index in range(MAX_TYPED_ARRAY_ITEMS):
            matched = False
            for shape in ("object", "array"):
                choices = dynamic_array_item_choices(
                    contract,
                    array_handle=field.handle,
                    index=index,
                    shape=shape,
                )
                if len(choices) != 1:
                    continue
                current_handle = dynamic_array_item_handle(
                    contract,
                    array_handle=field.handle,
                    index=index,
                    shape=shape,
                )
                if current_handle in candidate_handles:
                    matched = True
                    break
            if not matched:
                continue
            next_index = index + 1
            if next_index >= MAX_TYPED_ARRAY_ITEMS:
                return None
            copy_command_by_shape: dict[str, str] = {}
            for shape in ("object", "array"):
                choices = dynamic_array_item_choices(
                    contract,
                    array_handle=field.handle,
                    index=next_index,
                    shape=shape,
                )
                if len(choices) != 1:
                    continue
                copy_command_by_shape[shape] = gateway_copy.operation_draft_copy_command(
                    [
                        "python",
                        gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
                        "gateway.py",
                        "request-array-item",
                        operation,
                        "--schema-digest",
                        contract.schema_digest,
                        "--array-handle",
                        field.handle,
                        "--index",
                        str(next_index),
                        "--shape",
                        shape,
                    ]
                )
            if not copy_command_by_shape:
                return None
            return {
                "condition": "current_business_request_contains_next_complex_item",
                "business_cardinality_authority": "current_business_request",
                "index": next_index,
                "copy_command_by_shape": copy_command_by_shape,
            }
    return None


def _operation_draft_current_item_business_sibling(
    *,
    operation: str,
    version: str,
    actions: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Reissue the exact schema sibling after one connected branch subtree."""

    if not actions:
        return None
    parent_fact = actions[0]
    candidate_handles = {
        value
        for value in (parent_fact.get("field_handle"), parent_fact.get("value"))
        if isinstance(value, str) and value.startswith("trm1-")
    }
    if not candidate_handles:
        return None
    contract = draft_operation_request_contract(operation, version)
    for field in contract.fields:
        if field.parent_handle is not None or field.shape != "array":
            continue
        for index in range(MAX_TYPED_ARRAY_ITEMS):
            for item_shape in ("object", "array"):
                choices = dynamic_array_item_choices(
                    contract,
                    array_handle=field.handle,
                    index=index,
                    shape=item_shape,
                )
                if len(choices) != 1:
                    continue
                item_handle = dynamic_array_item_handle(
                    contract,
                    array_handle=field.handle,
                    index=index,
                    shape=item_shape,
                )
                if item_handle not in candidate_handles:
                    continue
                item_disclosure = dynamic_container_disclosure(
                    contract,
                    parent_handle=field.handle,
                    key=str(index),
                    shape=item_shape,
                    child_handle=item_handle,
                )
                item_schema = item_disclosure.get("schema_lineage")
                if not isinstance(item_schema, Mapping):
                    return None
                item_lineage_token = typed_schema_lineage_token(
                    contract,
                    child_handle=item_handle,
                    parent_token=None,
                    parent_handle=field.handle,
                    key=str(index),
                    shape=item_shape,
                    choice_handle=None,
                )
                for branch in actions[1:]:
                    branch_key = branch.get("key")
                    branch_choice = branch.get("value")
                    if (
                        branch.get("action") != "add_typed_fact"
                        or branch.get("fact_action") != "choose-dynamic"
                        or branch.get("field_handle") != item_handle
                        or not isinstance(branch_key, str)
                        or not isinstance(branch_choice, str)
                    ):
                        continue
                    children = tuple(
                        row
                        for row in actions[1:]
                        if row.get("action") == "add_typed_fact"
                        and row.get("fact_action") == "map-put"
                        and row.get("field_handle") == item_handle
                        and row.get("key") == branch_key
                        and row.get("value_type") in {"object", "array"}
                        and isinstance(row.get("value"), str)
                    )
                    if len(children) != 1:
                        return None
                    child = children[0]
                    child_shape = str(child["value_type"])
                    child_handle = str(child["value"])
                    choice_rows = dynamic_map_container_choices(
                        contract,
                        map_handle=item_handle,
                        key=branch_key,
                        shape=child_shape,
                        parent_schema=item_schema,
                        parent_section=field.section,
                    )
                    if not any(
                        choice_handle == branch_choice
                        for choice_handle, _choice_index, _variant in choice_rows
                    ):
                        return None
                    expected_child_handle = dynamic_map_entry_handle(
                        contract,
                        map_handle=item_handle,
                        key=branch_key,
                        shape=child_shape,
                        choice_handle=branch_choice,
                        parent_schema=item_schema,
                        parent_section=field.section,
                    )
                    if child_handle != expected_child_handle:
                        return None
                    child_lineage_token = typed_schema_lineage_token(
                        contract,
                        child_handle=child_handle,
                        parent_token=item_lineage_token,
                        parent_handle=item_handle,
                        key=branch_key,
                        shape=child_shape,
                        choice_handle=branch_choice,
                    )
                    try:
                        business_pointer = typed_schema_lineage_business_pointer(
                            contract,
                            child_handle=child_handle,
                            token=child_lineage_token,
                        )
                    except TypedRequestError:
                        return None
                    sibling = _next_map_sibling_disclosure(
                        argparse.Namespace(
                            command="request-map-container",
                            parent_schema_token=item_lineage_token,
                            key=branch_key,
                            shape=child_shape,
                            map_handle=item_handle,
                            api=operation,
                        ),
                        contract=contract,
                        parent_schema=item_schema,
                        parent_section=field.section,
                        current_business_value_pointer=business_pointer,
                    )
                    projected = _dynamic_disclosure_copy_commands(sibling)
                    transition = projected.get("business_sibling_transition")
                    return dict(transition) if isinstance(transition, Mapping) else None
                return None
    return None


def _operation_draft_resume_previous_container_payload(
    *,
    response_handle: str,
    completed_candidate: str,
    operation: str,
    version: str,
    actions: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "contract": "waapi-skill.typed-container-handle/v1",
        "response_handle": response_handle,
        "completed_candidate": completed_candidate,
        "decision_pointer": "/continuation/next_command_decision/evaluate_in_order",
        "selection": "first_remaining_business_present_candidate_in_order",
        "continue_in_same_turn": True,
        "after_exhausted": "resume_ancestor_response_stack",
        "ancestor_resume_gate": (
            "current_response_and_all_descendant_business_candidates_exhausted"
        ),
        "ancestor_next_item_source": "next_item_disclosure.copy_command_by_shape",
        "retype_schema_digest": "invalid",
    }
    business_sibling = _operation_draft_current_item_business_sibling(
        operation=operation,
        version=version,
        actions=actions,
    )
    if business_sibling is not None:
        payload["decision_pointer"] = "/business_sibling_transition"
        payload["selection"] = "business_present_sibling_before_ancestor_item"
        payload["business_sibling_transition"] = business_sibling
    disclosure = _operation_draft_root_array_next_item_disclosure(
        operation=operation,
        version=version,
        actions=actions,
    )
    if disclosure is not None:
        payload["ancestor_next_item_source"] = (
            "ancestor_next_item_disclosure.copy_command_by_shape"
        )
        payload["ancestor_next_item_disclosure"] = disclosure
    return payload
