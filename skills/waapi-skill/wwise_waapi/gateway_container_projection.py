"""Compact terminal projection and completion marker for typed container disclosures."""

from __future__ import annotations

from typing import Any, Mapping

from .gateway_container_continuations import _dynamic_disclosure_copy_commands
from .gateway_errors import GatewayInputError


def _typed_container_response_end() -> dict[str, Any]:
    """Return the final visible completeness sentinel for typed containers."""

    return {
        "contract": "waapi-skill.gateway-response-end/v1",
        "marker": "WAAPI_TYPED_CONTAINER_RESPONSE_END",
        "complete": True,
        "truncated": False,
        "agent_action": "continue_same_turn",
    }


def gateway_stdout_payload(value: Any) -> Any:
    """Return the compact public projection for one terminal stdout document."""

    if (
        not isinstance(value, Mapping)
        or value.get("contract") != "waapi-skill.typed-container-handle/v1"
    ):
        return value
    compact_recursive_object = value.get("uri") == "object.create"
    compact_recursive_audit_fields = (
        {"schema_digest", "parent_handle", "key", "shape"}
        if compact_recursive_object
        else set()
    )
    projected = {
        key: item
        for key, item in value.items()
        if key
        not in (
            {
                "business_value_scope",
                "schema_lineage_authority",
                "construction_state",
                "session_context",
                "child_contract",
                "continuation",
                "response_integrity",
            }
            | compact_recursive_audit_fields
        )
    }
    projected["response_integrity"] = {
        "complete": True,
        "truncated": False,
    }
    raw_child_contract = value.get("child_contract")
    projected_child_contract: dict[str, Any] | None = None
    if isinstance(raw_child_contract, Mapping):
        projected_child_contract = {
            key: item
            for key, item in raw_child_contract.items()
            if key not in {"fact_literal_policy", "fixed_container_members"}
            and item not in (None, False, [], {})
        }
        scalar_table = projected_child_contract.get(
            "fixed_scalar_member_fact_table"
        )
        if compact_recursive_object and isinstance(scalar_table, Mapping):
            columns = scalar_table.get("columns")
            rows = scalar_table.get("rows")
            kept_columns = (
                "key",
                "required",
                "accepted_types",
            )
            if (
                isinstance(columns, list)
                and all(name in columns for name in kept_columns)
                and isinstance(rows, list)
                and all(isinstance(row, list) for row in rows)
                and isinstance(value.get("handle"), str)
            ):
                kept_indexes = [columns.index(name) for name in kept_columns]
                if all(
                    all(index < len(row) for index in kept_indexes)
                    for row in rows
                ):
                    business_pointer_index = columns.index(
                        "business_value_pointer"
                    )
                    business_pointers = [
                        row[business_pointer_index] for row in rows
                    ]
                    business_object_pointers = {
                        pointer.rsplit("/", 1)[0]
                        for pointer in business_pointers
                        if isinstance(pointer, str) and "/" in pointer
                    }
                    if len(business_object_pointers) != 1:
                        raise GatewayInputError(
                            "Recursive object scalar rows do not share one "
                            "business object pointer."
                        )
                    compact_scalar_table: dict[str, Any] = {
                        "columns": list(kept_columns),
                        "business_object_pointer": next(
                            iter(business_object_pointers)
                        ),
                        "exact_type_tokens": {
                            "Actor Mixer": "ActorMixer",
                            "Random Container": "RandomSequenceContainer",
                            "随机容器": "RandomSequenceContainer",
                            "Blend Container": "BlendContainer",
                            "混合容器": "BlendContainer",
                            "Sound": "Sound",
                            "forbidden": ["RandomContainer"],
                        },
                    }
                    compact_scalar_table["row_policy"] = (
                        "all_present_rows_in_order_skip_absent_optional"
                    )
                    compact_scalar_table.update(
                        {
                            "rows": [
                                [row[index] for index in kept_indexes]
                                for row in rows
                            ],
                            "fact_command_assembly": {
                                "fixed_argv_prefix": [
                                    "--action",
                                    "add_typed_fact",
                                    "--fact-action",
                                    "map-put",
                                    "--field-handle",
                                    value["handle"],
                                ],
                                "append_for_each_business_present_row": [
                                    "--value-type",
                                    "<selected-accepted-type>",
                                    "--fact-value",
                                    "<business-value>",
                                    "--key",
                                    "<row-key>",
                                ],
                            },
                        }
                    )
                    projected_child_contract[
                        "fixed_scalar_member_fact_table"
                    ] = compact_scalar_table
    raw_continuation = value.get("continuation")
    if not isinstance(raw_continuation, Mapping):
        projected["response_end"] = _typed_container_response_end()
        return projected
    raw_decision = raw_continuation.get("next_command_decision")
    raw_root_anchor = raw_continuation.get("root_fact_queue_anchor")
    raw_deferred_fact = raw_continuation.get("deferred_fact")
    include_root_anchor = isinstance(raw_root_anchor, Mapping) and (
        raw_continuation.get("subcommand") != "draft-apply"
        or not isinstance(raw_deferred_fact, Mapping)
        or raw_root_anchor.get("first_fact_argv") == raw_deferred_fact.get("argv")
    )
    continuation: dict[str, Any] = {}
    candidate_keys: list[str] = []
    if include_root_anchor:
        candidate_keys.append("root_fact_queue_anchor")
    if isinstance(raw_decision, Mapping):
        if compact_recursive_object:
            boundary = raw_decision.get("preview_construction_boundary")
            decision = {
                **(
                    {
                        "construction_boundary": {
                            key: boundary[key]
                            for key in (
                                "complete",
                                "required_terminal",
                                "same_turn_requirement",
                            )
                            if key in boundary
                        }
                    }
                    if isinstance(boundary, Mapping)
                    else {}
                ),
                **{
                    key: raw_decision[key]
                    for key in (
                        "evaluate_in_order",
                        "first_true_candidate_is_the_only_next_action",
                        "draft_check_or_cancel_with_remaining_candidate_or_deferred_fact",
                    )
                    if key in raw_decision
                },
            }
        else:
            decision = {
                key: raw_decision[key]
                for key in (
                    "preview_construction_boundary",
                    "evaluate_in_order",
                    "first_true_candidate_is_the_only_next_action",
                    "draft_check_or_cancel_with_remaining_candidate_or_deferred_fact",
                )
                if key in raw_decision
            }
        evaluate = decision.get("evaluate_in_order")
        if isinstance(evaluate, list):
            if compact_recursive_object:
                command_key_by_candidate = {
                    "branch_disclosure": "branch_disclosure",
                    "deferred_fact_queue": "deferred_fact",
                    "nested_container_disclosures": (
                        "nested_container_disclosures"
                    ),
                    "next_item_disclosure": "next_item_disclosure",
                    "business_sibling_transition": (
                        "business_sibling_transition"
                    ),
                }
                compact_evaluate: list[dict[str, Any]] = []
                for row in evaluate:
                    if not isinstance(row, Mapping):
                        continue
                    candidate = row.get("candidate")
                    if not isinstance(candidate, str) or candidate not in (
                        command_key_by_candidate
                    ):
                        continue
                    compact_row: dict[str, Any] = {
                        "candidate": candidate,
                        "command_key": command_key_by_candidate[candidate],
                    }
                    if "after_success" in row:
                        compact_row["after_success"] = (
                            "re_evaluate_same_response"
                        )
                    compact_evaluate.append(compact_row)
                decision["evaluate_in_order"] = compact_evaluate
            else:
                decision["evaluate_in_order"] = list(evaluate)
            candidate_key_by_name = {
                "branch_disclosure": "branch_disclosure",
                "nested_container_disclosures": "nested_container_disclosures",
                "next_item_disclosure": "next_item_disclosure",
                "business_sibling_transition": "business_sibling_transition",
                "deferred_fact_queue": "deferred_fact",
            }
            for row in decision["evaluate_in_order"]:
                if not isinstance(row, Mapping):
                    continue
                name = row.get("candidate")
                if not isinstance(name, str) or name not in candidate_key_by_name:
                    continue
                if row.get("first_command_pointer") == (
                    "/continuation/root_fact_queue_anchor/first_fact_argv"
                ):
                    candidate_keys.append("root_fact_queue_anchor")
                candidate_keys.append(candidate_key_by_name[name])
        continuation["next_command_decision"] = decision
    for key in candidate_keys:
        if key in raw_continuation and key not in continuation:
            item = raw_continuation[key]
            if (
                key == "deferred_fact"
                and raw_continuation.get("subcommand") == "draft-apply"
                and not include_root_anchor
                and isinstance(item, Mapping)
            ):
                item = {
                    **item,
                    "complete_command_assembly": {
                        "fixed_argv_prefix_source": (
                            "latest_draft_response.next_action_binding."
                            "fixed_argv_prefix"
                        ),
                        "append_this_fact_argv_exactly": True,
                    },
                }
            if compact_recursive_object and key == "deferred_fact" and isinstance(
                item, Mapping
            ):
                item = {
                    candidate: item[candidate]
                    for candidate in (
                        "argv",
                        "complete_command_assembly",
                        "must_precede",
                        "consume_once",
                    )
                    if candidate in item
                }
            if (
                compact_recursive_object
                and key == "business_sibling_transition"
                and isinstance(item, Mapping)
            ):
                compact_candidates = (
                    ("copy_command_by_shape",)
                    if "copy_command_by_shape" in item
                    else ("argv_by_shape",)
                )
                item = {
                    candidate: item[candidate]
                    for candidate in compact_candidates
                    if candidate in item
                }
                if isinstance(
                    raw_continuation[key].get("when_absent"), Mapping
                ):
                    item["when_absent"] = "nearest_ancestor_business_sibling"
            if (
                compact_recursive_object
                and key == "nested_container_disclosures"
                and isinstance(item, list)
                and item
                and all(isinstance(row, Mapping) for row in item)
            ):
                argv_rows = [row.get("argv") for row in item]
                if (
                    all(
                        isinstance(argv, list)
                        and len(argv) >= 10
                        and all(isinstance(token, str) for token in argv)
                        for argv in argv_rows
                    )
                    and all(argv[:4] == argv_rows[0][:4] for argv in argv_rows)
                    and all(argv[-2:] == argv_rows[0][-2:] for argv in argv_rows)
                    and all(
                        argv[4:-2]
                        == [
                            "--key",
                            row.get("key"),
                            "--shape",
                            row.get("shape"),
                        ]
                        for row, argv in zip(item, argv_rows, strict=True)
                    )
                ):
                    nested_object_pointers = {
                        str(row.get("business_value_pointer")).rsplit("/", 1)[0]
                        for row in item
                        if isinstance(row.get("business_value_pointer"), str)
                        and "/" in str(row.get("business_value_pointer"))
                    }
                    if len(nested_object_pointers) != 1:
                        raise GatewayInputError(
                            "Recursive object container rows do not share one "
                            "business object pointer."
                        )
                    item = {
                        "business_object_pointer": next(
                            iter(nested_object_pointers)
                        ),
                        "selection": (
                            "first_row_with_present_business_value_pointer_"
                            "in_queue_order"
                        ),
                        "absent_business_values": (
                            "skip_without_gateway_command"
                        ),
                        "allowed_members": [row.get("key") for row in item],
                        "shape": "array",
                        "argv_template": [
                            *argv_rows[0][:4],
                            "--key",
                            "<selected-business-member>",
                            "--shape",
                            "array",
                            *argv_rows[0][-2:],
                        ],
                        "replace_only": ["<selected-business-member>"],
                    }
            continuation[key] = item
    for key, item in raw_continuation.items():
        if key in {
            "draft_fact_execution",
            "nested_container_order",
            "next_business_present_nested_disclosure",
            "next_command_decision",
            "request_wide_order",
        } or key in continuation or (
            key == "root_fact_queue_anchor" and not include_root_anchor
        ):
            continue
        continuation[key] = item
    # Recursive-object compaction intentionally rewrites several verbose
    # continuation rows.  Re-derive the exact model-facing command only after
    # that rewrite so a concrete public argv can never lose its copy authority.
    projected["continuation"] = _dynamic_disclosure_copy_commands(continuation)
    if projected_child_contract is not None:
        projected["child_contract"] = projected_child_contract
    projected["response_end"] = _typed_container_response_end()
    return projected
