"""Copy-ready disclosure commands and traversal decisions for typed request containers."""

from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence

from . import gateway_copy
from .gateway_copy import OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT
from .operation_composer import MAX_TYPED_ACTIONS_PER_APPLY
from .typed_requests import (
    TypedRequestContract,
    TypedRequestError,
    dynamic_array_item_choices,
    dynamic_fixed_container_members,
    dynamic_map_container_choices,
    parse_typed_schema_lineage_token,
)


def _container_schema_binding_argv(
    contract: TypedRequestContract,
    *,
    parent_schema_token: str | None,
) -> list[str]:
    """Bind a root container by digest or a nested container by exact lineage."""

    return (
        []
        if parent_schema_token is not None
        else ["--schema-digest", contract.schema_digest]
    )


def _dynamic_branch_disclosure_continuation(
    args: argparse.Namespace,
    *,
    contract: Any,
    child_handle: str,
    child_contract: Mapping[str, Any],
    lineage_token: str,
) -> dict[str, Any]:
    """Return the sole next disclosure for one newly issued object handle."""

    if args.member_key is not None or args.shape != "object":
        return {}
    branch_rows = child_contract.get("branch_choices")
    if not isinstance(branch_rows, list):
        branch_rows = []
    has_container_choice = any(
        isinstance(row, Mapping)
        and isinstance(row.get("choices"), list)
        and any(
            isinstance(choice, Mapping)
            and isinstance(choice.get("accepted_types"), list)
            and any(
                value_type in {"object", "array"}
                for value_type in choice["accepted_types"]
            )
            for choice in row["choices"]
        )
        for row in branch_rows
    )
    if child_contract.get("member_key_disclosure_required"):
        command = [
            args.command,
            args.api,
            *_container_schema_binding_argv(
                contract,
                parent_schema_token=args.parent_schema_token,
            ),
            *(
                ["--map-handle", args.map_handle, "--key", args.key]
                if args.command == "request-map-container"
                else ["--array-handle", args.array_handle, "--index", str(args.index)]
            ),
            "--shape",
            args.shape,
            *(
                ["--choice-handle", args.choice_handle]
                if args.choice_handle is not None
                else []
            ),
            "--member-key",
            "<exact-key>",
            *(
                ["--parent-schema-token", args.parent_schema_token]
                if args.parent_schema_token is not None
                else []
            ),
        ]
    elif has_container_choice:
        command = [
            "request-map-container",
            args.api,
            "--map-handle",
            child_handle,
            "--key",
            "<exact-key>",
            "--shape",
            "object",
            "--parent-schema-token",
            lineage_token,
            "--choice-handle",
            "<selected-choice-handle-from-child_contract>",
        ]
    else:
        return {}
    return {"branch_disclosure": command}


def _fixed_nested_container_disclosures(
    args: argparse.Namespace,
    *,
    contract: Any,
    child_handle: str,
    child_contract: Mapping[str, Any],
    lineage_token: str,
) -> list[dict[str, Any]]:
    """Return direct schema-owned child containers in canonical property order."""

    if args.member_key is not None or args.shape != "object":
        return []
    rows = child_contract.get("fixed_container_members")
    if not isinstance(rows, list):
        return []
    branch_rows = child_contract.get("branch_choices")
    branch_keys: set[Any] = set()
    if isinstance(branch_rows, list):
        branch_keys = {
            row.get("key")
            for row in branch_rows
            if isinstance(row, Mapping)
            and isinstance(row.get("key"), str)
            and isinstance(row.get("choices"), list)
            and row["choices"]
        }
    result: list[dict[str, Any]] = []
    for queue_index, row in enumerate(rows, start=1):
        if (
            not isinstance(row, Mapping)
            or not isinstance(row.get("key"), str)
            or row.get("shape") not in {"object", "array"}
        ):
            continue
        key = str(row["key"])
        shape = str(row["shape"])
        if key in branch_keys:
            continue
        result.append(
            {
                "key": key,
                "shape": shape,
                "required": row.get("required") is True,
                "condition": "current_business_request_contains_member",
                "queue_index": queue_index,
                "is_next_command": False,
                "argv": [
                    "request-map-container",
                    args.api,
                    "--map-handle",
                    child_handle,
                    "--key",
                    key,
                    "--shape",
                    shape,
                    "--parent-schema-token",
                    lineage_token,
                ],
            }
        )
    return result


def _next_array_item_disclosure(
    args: argparse.Namespace,
    *,
    contract: TypedRequestContract,
    child_handle: str,
    lineage_token: str,
) -> dict[str, Any]:
    """Expose the sole nested-array continuation after its parent fact."""

    if args.shape != "array":
        return {}
    try:
        lineage = parse_typed_schema_lineage_token(
            contract,
            token=lineage_token,
            parent_handle=child_handle,
        )
    except TypedRequestError:
        # A legacy caller may mint a nested container without replaying its
        # parent lineage. Preserve that bounded response, but do not advertise
        # a descendant continuation that the Gateway cannot revalidate.
        return {}
    if lineage is None:
        return {}
    child_schema, child_section = lineage
    argv_by_shape: dict[str, list[str]] = {}
    for shape in ("object", "array"):
        if not dynamic_array_item_choices(
            contract,
            array_handle=child_handle,
            index=0,
            shape=shape,
            parent_schema=child_schema,
            parent_section=child_section,
        ):
            continue
        argv_by_shape[shape] = [
            "request-array-item",
            args.api,
            "--array-handle",
            child_handle,
            "--index",
            "<zero_based_business_present_index>",
            "--shape",
            shape,
            "--parent-schema-token",
            lineage_token,
        ]
    if not argv_by_shape:
        return {}
    return {
        "next_item_disclosure": {
            "condition": "for_each_business_present_item",
            "index_order": "ascending_zero_based_index",
            "after_current_node_fact_apply_success": True,
            "is_next_command": False,
            "business_cardinality_authority": {
                "source": "current_business_request",
                "schema_does_not_require_another_item": True,
                "do_not_disclose_absent_index": True,
            },
            "argv_by_shape": argv_by_shape,
        }
    }


def _next_array_sibling_disclosure(
    args: argparse.Namespace,
    *,
    contract: TypedRequestContract,
    parent_schema: Mapping[str, Any] | None,
    parent_section: str | None,
    current_business_value_pointer: str | None,
) -> dict[str, Any]:
    """Expose the exact conditional next complex sibling for one array item."""

    if args.command != "request-array-item":
        return {}
    if args.parent_schema_token is None and not any(
        field.handle == args.array_handle for field in contract.fields
    ):
        # A legacy caller may use a dynamic child handle without its lineage.
        # The current item remains bounded, but no sibling command can be
        # rederived safely from the root contract alone.
        return {}
    next_index = args.index + 1
    argv_by_shape: dict[str, list[str]] = {}
    for shape in ("object", "array"):
        if not dynamic_array_item_choices(
            contract,
            array_handle=args.array_handle,
            index=next_index,
            shape=shape,
            parent_schema=parent_schema,
            parent_section=parent_section,
        ):
            continue
        argv_by_shape[shape] = [
            "request-array-item",
            args.api,
            *_container_schema_binding_argv(
                contract,
                parent_schema_token=args.parent_schema_token,
            ),
            "--array-handle",
            args.array_handle,
            "--index",
            str(next_index),
            "--shape",
            shape,
            *(
                ["--parent-schema-token", args.parent_schema_token]
                if args.parent_schema_token is not None
                else []
            ),
        ]
    if not argv_by_shape:
        return {}
    if current_business_value_pointer is None:
        return {}
    nested_sibling = args.parent_schema_token is not None
    transition: dict[str, Any] = {
        "condition": "current_business_request_contains_next_complex_item",
        "business_value_pointer": (
            f"{current_business_value_pointer.rsplit('/', 1)[0]}/{next_index}"
        ),
        "index": next_index,
        **(
            {
                "first_when_current_business_object_is_leaf": True,
                "leaf_nested_container_disclosures": "forbidden",
                "otherwise_after": (
                    "current_node_fact_apply_success_then_all_business_present_"
                    "current_item_descendant_nodes_if_any"
                ),
                "after_current_node_facts": True,
                "when_absent": {
                    "next_action": (
                        "finish_current_node_then_use_nearest_ancestor_business_"
                        "sibling_exact_argv"
                    )
                },
            }
            if nested_sibling
            else {"after": "current_root_fact_apply_success"}
        ),
        "absent_or_scalar_next_item_forbidden": True,
        "is_next_command": False,
        "argv_by_shape": argv_by_shape,
    }
    return {"business_sibling_transition": transition}


def _next_map_sibling_disclosure(
    args: argparse.Namespace,
    *,
    contract: TypedRequestContract,
    parent_schema: Mapping[str, Any] | None,
    parent_section: str | None,
    current_business_value_pointer: str | None,
) -> dict[str, Any]:
    """Expose the next schema-ordered complex member after one map branch."""

    if (
        args.command != "request-map-container"
        or args.parent_schema_token is None
        or parent_schema is None
        or parent_section is None
        or current_business_value_pointer is None
    ):
        return {}
    members = dynamic_fixed_container_members(
        contract,
        parent_schema=parent_schema,
        parent_section=parent_section,
    )
    current_indexes = tuple(
        index
        for index, row in enumerate(members)
        if row.get("key") == args.key and row.get("shape") == args.shape
    )
    if len(current_indexes) != 1:
        return {}
    for row in members[current_indexes[0] + 1 :]:
        key = row.get("key")
        shape = row.get("shape")
        if not isinstance(key, str) or shape not in {"object", "array"}:
            continue
        if not dynamic_map_container_choices(
            contract,
            map_handle=args.map_handle,
            key=key,
            shape=shape,
            parent_schema=parent_schema,
            parent_section=parent_section,
        ):
            continue
        argv_by_shape = {
            shape: [
                "request-map-container",
                args.api,
                "--map-handle",
                args.map_handle,
                "--key",
                key,
                "--shape",
                shape,
                "--parent-schema-token",
                args.parent_schema_token,
            ]
        }
        return {
            "business_sibling_transition": {
                "condition": "current_business_request_contains_next_complex_member",
                "business_value_pointer": (
                    f"{current_business_value_pointer.rsplit('/', 1)[0]}/"
                    f"{key.replace('~', '~0').replace('/', '~1')}"
                ),
                "key": key,
                "after": "current_branch_descendant_disclosures",
                "after_current_node_facts": True,
                "absent_member_forbidden": True,
                "is_next_command": False,
                "argv_by_shape": argv_by_shape,
            }
        }
    return {}


def _root_dynamic_disclosure_commands(
    contract: TypedRequestContract,
) -> dict[str, Any]:
    """Return exact copy-ready commands for every complex root array."""

    rows: list[dict[str, Any]] = []
    for field in contract.fields:
        if field.parent_handle is not None or field.shape != "array":
            continue
        argv_by_shape: dict[str, list[str]] = {}
        for shape in ("object", "array"):
            if not dynamic_array_item_choices(
                contract,
                array_handle=field.handle,
                index=0,
                shape=shape,
            ):
                continue
            argv_by_shape[shape] = [
                "request-array-item",
                contract.uri,
                "--schema-digest",
                contract.schema_digest,
                "--array-handle",
                field.handle,
                "--index",
                "0",
                "--shape",
                shape,
            ]
        if not argv_by_shape:
            continue
        rows.append(
            {
                "name": field.name,
                "field_handle": field.handle,
                "business_value_pointer": (
                    f"/{field.section}/" + "/".join(field.path)
                ),
                "argv_by_shape": argv_by_shape,
            }
        )
    projected = _dynamic_disclosure_copy_commands({
        "selection": "first unsubmitted business-present root in schema order",
        "activation_gate": {
            "source": "/draft/next_action_binding/next_phase_decision",
            "required_selected_candidate": "dynamic_disclosure",
            "while_remaining_top_level_fact_batch_is_selected": (
                "do_not_execute_any_row"
            ),
        },
        "rows": rows,
        "copy_selected_argv_exactly": True,
        "copy_selected_command_exactly": True,
        "reconstruct_schema_digest_or_handle": "invalid",
    })
    for row in projected["rows"]:
        copy_by_shape = row.get("copy_command_by_shape")
        if isinstance(copy_by_shape, Mapping) and len(copy_by_shape) == 1:
            selected_shape = next(iter(copy_by_shape))
            row["copy_instruction"] = {
                "contract": OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT,
                "source_field": f"copy_command_by_shape.{selected_shape}",
                "action": "execute_verbatim_as_one_shell_tool_call",
                "forbidden_transformations": [
                    "reconstruct",
                    "shorten",
                    "normalize",
                    "substitute_path_segments",
                    "select_another_field",
                ],
            }
    return projected


def _dynamic_disclosure_copy_commands(value: Any) -> Any:
    """Add host-native copy commands only to concrete container disclosures."""

    if isinstance(value, list):
        return [_dynamic_disclosure_copy_commands(item) for item in value]
    if not isinstance(value, Mapping):
        return value
    projected = {
        key: _dynamic_disclosure_copy_commands(item)
        for key, item in value.items()
    }

    def concrete_disclosure_argv(candidate: Any) -> list[str] | None:
        if (
            not isinstance(candidate, list)
            or not candidate
            or candidate[0] not in {"request-map-container", "request-array-item"}
            or any(not isinstance(token, str) or "<" in token for token in candidate)
        ):
            return None
        return candidate

    argv_by_shape = value.get("argv_by_shape")
    if isinstance(argv_by_shape, Mapping):
        copy_by_shape: dict[str, str] = {}
        for shape, candidate in argv_by_shape.items():
            argv = concrete_disclosure_argv(candidate)
            if not isinstance(shape, str) or argv is None:
                continue
            copy_by_shape[shape] = gateway_copy.operation_draft_copy_command(
                ["python", gateway_copy.GATEWAY_RUNNER_PATH.as_posix(), "gateway.py", *argv]
            )
        if copy_by_shape:
            projected["copy_command_by_shape"] = copy_by_shape

    argv = concrete_disclosure_argv(value.get("argv"))
    if argv is not None:
        projected["copy_command"] = gateway_copy.operation_draft_copy_command(
            ["python", gateway_copy.GATEWAY_RUNNER_PATH.as_posix(), "gateway.py", *argv]
        )
    return projected


def _next_nested_disclosure_selector(
    rows: Sequence[Mapping[str, Any]],
    *,
    next_sibling_disclosure: Mapping[str, Any],
) -> dict[str, Any]:
    """Tell the caller how to select the next exact business-present child."""

    if not rows:
        return {}
    return {
        "next_business_present_nested_disclosure": {
            "candidate_pointer": "/continuation/nested_container_disclosures",
            "selection": "first_business_present_member_by_queue_index",
            "repeat_for_descendants": True,
            "when_none": (
                "follow_business_sibling_transition_then_drain_deferred_fact_queue"
                if next_sibling_disclosure.get(
                    "business_sibling_transition", {}
                ).get("is_next_command") is True
                else (
                    "drain_deferred_fact_queue_then_follow_"
                    "business_sibling_transition"
                )
            ),
            "is_next_command": False,
            "becomes_next_command_only_after_exact_business_pointer_match": True,
            "absent_business_pointer": "forbidden",
        }
    }


def _dynamic_next_command_decision(
    *,
    draft_shape: bool,
    outermost_disclosed_root_pointer: str | None,
    branch_continuation: Mapping[str, Any],
    nested_container_disclosures: Sequence[Mapping[str, Any]],
    next_item_disclosure: Mapping[str, Any],
    next_sibling_disclosure: Mapping[str, Any],
    deferred_fact: Mapping[str, Any],
    selected_parent_branch_fact: Mapping[str, Any],
) -> dict[str, Any]:
    """Return one ordered, machine-readable decision for the next action."""

    candidates: list[dict[str, Any]] = []
    current_object_pointers = {
        str(row["business_value_pointer"]).rsplit("/", 1)[0]
        for row in nested_container_disclosures
        if isinstance(row.get("business_value_pointer"), str)
        and "/" in str(row["business_value_pointer"])
    }
    current_object_pointer = (
        next(iter(current_object_pointers))
        if len(current_object_pointers) == 1
        else None
    )
    if branch_continuation:
        candidates.append(
            {
                "candidate": "branch_disclosure",
                "condition": "current_business_value_requires_disclosed_branch",
                "command_pointer": "/continuation/branch_disclosure",
            }
        )
    sibling = next_sibling_disclosure.get("business_sibling_transition", {})
    nested_sibling = (
        isinstance(sibling, Mapping) and sibling.get("is_next_command") is True
    )
    sibling_candidate = (
        {
            "candidate": "business_sibling_transition",
            "condition": (
                "explicit_leaf_or_no_business_nested_member_and_sibling_present"
            ),
            "business_value_pointer": sibling.get("business_value_pointer"),
            "command_pointer": (
                "/continuation/business_sibling_transition/argv_by_shape/"
                "<exact-business-shape>"
            ),
            "explicit_leaf_rule": {
                "user_says_no_properties_references_children": (
                    "copy_exact_command_now"
                ),
                "nested_disclosures": "forbidden",
            },
        }
        if isinstance(sibling, Mapping) and sibling
        else None
    )
    deferred_candidate = (
        {
            "candidate": "deferred_fact_queue",
            "condition": "current_disclosed_node_has_unapplied_business_facts",
            "action": (
                "apply_pending_ancestor_facts_then_selected_parent_branch_fact_"
                "then_current_node_parent_fact_then_business_present_child_"
                "contract_facts_in_schema_order"
                if selected_parent_branch_fact
                and outermost_disclosed_root_pointer is not None
                else "apply_selected_parent_branch_fact_then_current_node_parent_"
                "fact_then_business_present_child_contract_facts_in_schema_order"
                if selected_parent_branch_fact
                else "apply_current_node_parent_fact_then_business_present_"
                "child_contract_facts_in_schema_order"
            ),
            "start_at": "current_disclosed_node_response",
            "batch_facts": (
                "current_disclosed_node_only_up_to_"
                f"{MAX_TYPED_ACTIONS_PER_APPLY}_facts_in_queue_order"
            ),
            "stop_before": "first_descendant_or_sibling_parent_fact",
            "after_success": "re_evaluate_remaining_candidates_from_this_response",
            "first_fact_only": "valid_only_when_current_node_has_no_other_business_facts",
            "first_command_pointer": (
                "/continuation/root_fact_queue_anchor/first_fact_argv"
                if selected_parent_branch_fact
                and outermost_disclosed_root_pointer is not None
                else "/continuation/selected_parent_branch_fact/argv"
                if selected_parent_branch_fact
                else "/continuation/deferred_fact/argv"
            ),
        }
        if deferred_fact
        else None
    )
    if draft_shape and deferred_candidate is not None:
        candidates.append(deferred_candidate)
    if not draft_shape and nested_sibling and sibling_candidate is not None:
        candidates.append(sibling_candidate)
    if nested_container_disclosures:
        candidates.append(
            {
                "candidate": "nested_container_disclosures",
                "condition": (
                    "first_business_present_member_by_queue_index_on_exact_current_object"
                ),
                "business_value_pointers": [
                    str(row["business_value_pointer"])
                    for row in nested_container_disclosures
                    if isinstance(row.get("business_value_pointer"), str)
                ],
                "command_pointer": (
                    "/continuation/nested_container_disclosures/<selected>/argv"
                ),
            }
        )
    if next_item_disclosure:
        candidates.append(
            {
                "candidate": "next_item_disclosure",
                "condition": "next_business_present_item_by_ascending_index",
                "command_pointer": (
                    "/continuation/next_item_disclosure/argv_by_shape/"
                    "<exact-business-shape>"
                ),
            }
        )

    if not draft_shape and deferred_candidate is not None:
        candidates.append(deferred_candidate)
    if sibling_candidate is not None and (draft_shape or not nested_sibling):
        candidates.append(sibling_candidate)

    return {
        "next_command_decision": {
            "business_presence_source": "current_user_business_request",
            **(
                {"current_business_object_pointer": current_object_pointer}
                if current_object_pointer is not None
                else {}
            ),
            "schema_members_are_not_business_facts": True,
            "candidate_without_its_exact_business_pointer": "forbidden",
            "conditional_candidates_do_not_block_when_absent": True,
            **(
                {
                    "preview_construction_boundary": {
                        "complete": False,
                        "confirmation_before_preview": "invalid",
                        "final_response_before_preview": "invalid",
                        "ask_user_to_continue_before_preview": "invalid",
                        "same_turn_requirement": (
                            "continue_until_preview_or_structured_gateway_error"
                        ),
                    }
                }
                if draft_shape
                else {}
            ),
            **(
                {
                    "deferred_fact_root_barrier": {
                        "outermost_disclosed_root_pointer": (
                            outermost_disclosed_root_pointer
                        ),
                        "start_at_response_with_current_value_pointer": (
                            outermost_disclosed_root_pointer
                        ),
                        "descendant_facts_before_root_parent_and_child_facts": (
                            "forbidden"
                        ),
                    }
                }
                if outermost_disclosed_root_pointer is not None
                else {}
            ),
            "evaluate_in_order": candidates,
            "first_true_candidate_is_the_only_next_action": True,
            **(
                {
                    "draft_check_or_cancel_with_remaining_candidate_or_deferred_fact": (
                        "invalid"
                    )
                }
                if draft_shape
                else {
                    "terminal_command_with_remaining_candidate_or_deferred_fact": (
                        "invalid"
                    )
                }
            ),
        }
    }
