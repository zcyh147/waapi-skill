"""Typed branch choices and ordered parent, child and root facts for request containers."""

from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence

from .operation_composer import MAX_TYPED_ACTIONS_PER_APPLY
from .typed_requests import TypedRequestContract, TypedRequestError, typed_schema_lineage_root_fact


def _bind_dynamic_branch_facts(
    child_contract: dict[str, Any],
    *,
    child_handle: str,
    draft_shape: bool,
) -> None:
    """Attach exact public facts for schema-owned child values and choices."""

    scalar_rows = child_contract.pop("fixed_scalar_members", None)
    if isinstance(scalar_rows, list):
        bound_scalar_rows: list[dict[str, Any]] = []
        for row in scalar_rows:
            if not isinstance(row, Mapping) or not isinstance(row.get("key"), str):
                continue
            accepted_types = row.get("accepted_types")
            if not isinstance(accepted_types, list) or not all(
                isinstance(value_type, str) for value_type in accepted_types
            ):
                continue
            argv_by_type: dict[str, list[str]] = {}
            for value_type in accepted_types:
                deferred = _deferred_dynamic_fact_payload(
                    [
                        "--map-put",
                        child_handle,
                        str(row["key"]),
                        value_type,
                        "<business-value>",
                    ],
                    draft_shape=draft_shape,
                )
                payload = deferred.get("deferred_fact")
                if isinstance(payload, Mapping) and isinstance(payload.get("argv"), list):
                    argv_by_type[value_type] = list(payload["argv"])
            if not argv_by_type:
                continue
            bound = dict(row)
            bound.update(
                {
                    "fact_argv_by_type": argv_by_type,
                    "execute_after": "deferred_parent_fact",
                    "is_next_command": False,
                    "consume_once": True,
                    "replay_allowed": False,
                }
            )
            bound_scalar_rows.append(bound)
        if bound_scalar_rows:
            child_contract["fixed_scalar_member_facts"] = bound_scalar_rows

    constant_rows = child_contract.get("constant_field_facts")
    if isinstance(constant_rows, list):
        for row in constant_rows:
            if not isinstance(row, dict):
                continue
            typed_fact = row.get("typed_fact")
            if not isinstance(typed_fact, Mapping):
                continue
            key = typed_fact.get("key")
            value_type = typed_fact.get("value_type")
            value = typed_fact.get("value")
            if not all(isinstance(item, str) for item in (key, value_type, value)):
                continue
            deferred = _deferred_dynamic_fact_payload(
                ["--map-put", child_handle, key, value_type, value],
                draft_shape=draft_shape,
            )
            if isinstance(deferred.get("deferred_fact"), dict):
                deferred["deferred_fact"].pop("must_precede", None)
                deferred["deferred_fact"].update(
                    {
                        "execute_after": "deferred_parent_fact",
                        "queue_phase": "child_contract",
                        "queue_order_ref": (
                            "/continuation/request_wide_order/deferred_fact_queue"
                        ),
                        "is_next_command": False,
                        "consume_once": True,
                        "replay_allowed": False,
                    }
                )
            row.update(deferred)

    rows = child_contract.get("branch_choices")
    if not isinstance(rows, list) or not rows:
        return
    child_contract["branch_fact_group_policy"] = {
        "actions": ["choose_dynamic_argv", "map_put_argv"],
        "group_size": 2,
        "split_across_apply_batches": "forbidden",
        "insufficient_remaining_slots": "start_group_in_next_batch",
        "greedy_batching": {
            "parent_fact_action_count": 1,
            "maximum_groups_with_parent_fact": 2,
            "maximum_groups_without_parent_fact": 3,
            "exact_group_count": (
                "with the parent fact use min(2,business-present queued groups); "
                "without it use min(3,remaining business-present queued groups)"
            ),
            "early_execute_with_a_business_present_group_unpacked": "invalid",
            "rule": (
                "start with the deferred parent fact, append exactly the next up "
                "to two business-present complete branch groups, execute, read the "
                "new revision, then pack exactly the next up to three remaining "
                "business-present complete groups per later batch"
            ),
        },
    }
    for queue_index, row in enumerate(rows, start=1):
        if not isinstance(row, dict) or not isinstance(row.get("key"), str):
            continue
        key = str(row["key"])
        row.update(
            {
                "queue_index": queue_index,
                "fact_sequence": (
                    "choose_one_then_map_put_same_key_before_next_branch"
                ),
                "next_branch_blocked_until_complete": True,
            }
        )
        if draft_shape:
            action_prefix = [
                "--action",
                "add_typed_fact",
            ]
            choose_argv = [
                *action_prefix,
                "--fact-action",
                "choose-dynamic",
                "--field-handle",
                child_handle,
                "--fact-value",
                "<selected-choice-handle>",
                "--key",
                key,
            ]
            map_put_argv = [
                *action_prefix,
                "--fact-action",
                "map-put",
                "--field-handle",
                child_handle,
                "--key",
                key,
                "--value-type",
                "<selected-accepted-type>",
                "--fact-value",
                "<selected-choice-enum-or-business-value>",
            ]
        else:
            choose_argv = [
                "--choose-dynamic",
                child_handle,
                key,
                "<selected-choice-handle>",
            ]
            map_put_argv = [
                "--map-put",
                child_handle,
                key,
                "<selected-accepted-type>",
                "<selected-choice-enum-or-business-value>",
            ]
        row["fact_construction"] = {
            "choose_dynamic_argv": choose_argv,
            "map_put_argv": map_put_argv,
            "selected_choice_source": "choices/<selected-by-business-value>",
            "execute_after": "deferred_parent_fact",
            "queue_phase": "child_contract",
            "queue_order_ref": (
                "/continuation/request_wide_order/deferred_fact_queue"
            ),
            "consume_each_fact_once": True,
            "replay_allowed": False,
        }
        choices = row.get("choices")
        if not isinstance(choices, list):
            continue
        for choice in choices:
            if not isinstance(choice, dict) or not isinstance(
                choice.get("handle"), str
            ):
                continue
            enum_values = choice.get("enum")
            choice["map_put_required"] = True
            choice["map_put_value_source"] = (
                "sole_enum"
                if isinstance(enum_values, list) and len(enum_values) == 1
                else "business_value"
            )


def _bind_dynamic_scalar_array_facts(
    child_contract: dict[str, Any],
    *,
    child_handle: str,
    draft_shape: bool,
) -> None:
    """Attach exact append facts for business-present scalar array items."""

    item_contract = child_contract.pop("scalar_array_item_contract", None)
    if not isinstance(item_contract, Mapping):
        return
    accepted_types = item_contract.get("accepted_types")
    if not isinstance(accepted_types, list) or not all(
        isinstance(value_type, str) for value_type in accepted_types
    ):
        return
    argv_by_type: dict[str, list[str]] = {}
    for value_type in accepted_types:
        deferred = _deferred_dynamic_fact_payload(
            ["--append", child_handle, value_type, "<business-value>"],
            draft_shape=draft_shape,
        ).get("deferred_fact")
        if isinstance(deferred, Mapping) and isinstance(deferred.get("argv"), list):
            argv_by_type[value_type] = list(deferred["argv"])
    if not argv_by_type:
        return
    scalar_array_item_facts = {
        **dict(item_contract),
        "fact_argv_by_type": argv_by_type,
    }
    enum_values = item_contract.get("enum")
    if (
        len(accepted_types) == 1
        and isinstance(enum_values, list)
        and 0 < len(enum_values) <= MAX_TYPED_ACTIONS_PER_APPLY
        and all(isinstance(value, str) for value in enum_values)
        and len(set(enum_values)) == len(enum_values)
    ):
        template = argv_by_type[accepted_types[0]]
        scalar_array_item_facts.update(
            {
                "fact_argv_by_enum_value": {
                    value: [
                        value if token == "<business-value>" else token
                        for token in template
                    ]
                    for value in enum_values
                },
                "enum_fact_selection": (
                    "copy_exact_argv_for_each_business_item_in_order"
                ),
            }
        )
    scalar_array_item_facts.update(
        {
            "repeat_for_each_business_item_in_order": True,
            "execute_after": "deferred_parent_fact",
            "queue_phase": "child_contract",
            "queue_order_ref": (
                "/continuation/request_wide_order/deferred_fact_queue"
            ),
            "consume_each_item_once": True,
            "replay_allowed": False,
        }
    )
    child_contract["scalar_array_item_facts"] = scalar_array_item_facts


def _compact_fixed_scalar_member_facts(child_contract: dict[str, Any]) -> None:
    """Table repeated scalar fact policy without losing any public fact argv."""

    rows = child_contract.get("fixed_scalar_member_facts")
    if not isinstance(rows, list) or len(rows) < 3:
        return
    columns = [
        "key",
        "required",
        "accepted_types",
        "business_value_pointer",
        "fact_argv_by_type",
        "description",
    ]
    table_rows: list[list[Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            return
        table_rows.append(
            [
                row.get("key"),
                row.get("required") is True,
                row.get("accepted_types", []),
                row.get("business_value_pointer"),
                row.get("fact_argv_by_type", {}),
                row.get("description"),
            ]
        )
    child_contract.pop("fixed_scalar_member_facts")
    child_contract["fixed_scalar_member_fact_table"] = {
        "columns": columns,
        "rows": table_rows,
        "shared_policy": {
            "condition": "current_business_request_contains_member",
            "execute_after": "deferred_parent_fact",
            "queue_phase": "child_contract",
            "queue_order_ref": (
                "/continuation/request_wide_order/deferred_fact_queue"
            ),
            "must_precede": "all_descendant_response_facts",
            "is_next_command": False,
            "consume_once": True,
            "replay_allowed": False,
        },
    }


def _deferred_dynamic_fact_payload(
    fact: Sequence[str],
    *,
    draft_shape: bool,
) -> dict[str, Any]:
    """Describe one returned-handle fact without presenting it as the next command."""

    if draft_shape:
        argv = [
            "--action", "add_typed_fact",
            "--fact-action", fact[0].removeprefix("--"),
            "--field-handle", str(fact[1]),
            "--value-type", str(fact[-2]),
            "--fact-value", str(fact[-1]),
            *(["--key", str(fact[2])] if fact[0] == "--map-put" else []),
        ]
    else:
        argv = list(fact)
    return {
        "deferred_fact": {
            "argv": argv,
            "execute_after": "current_container_disclosure",
            "queue_phase": "parent_response",
            "queue_order_ref": (
                "/continuation/request_wide_order/deferred_fact_queue"
            ),
            "must_precede": {
                "all_facts_with_field_handle": str(fact[-1]),
                "reason": "attach_returned_handle_to_its_parent_first",
            },
            "is_next_command": False,
            "consume_once": True,
            "replay_allowed": False,
        }
    }


def _selected_parent_branch_fact_payload(
    args: argparse.Namespace,
    *,
    parent_handle: str,
    draft_shape: bool,
) -> dict[str, Any]:
    """Preserve the exact selected branch fact on its disclosed child response."""

    choice_handle = getattr(args, "choice_handle", None)
    if (
        args.command != "request-map-container"
        or not isinstance(choice_handle, str)
    ):
        return {}
    if draft_shape:
        argv = [
            "--action", "add_typed_fact",
            "--fact-action", "choose-dynamic",
            "--field-handle", parent_handle,
            "--fact-value", choice_handle,
            "--key", args.key,
        ]
    else:
        argv = ["--choose-dynamic", parent_handle, args.key, choice_handle]
    return {
        "selected_parent_branch_fact": {
            "argv": argv,
            "execute_after": (
                "all_pending_ancestor_facts_in_response_tree_preorder"
            ),
            "must_precede": "deferred_fact",
            "queue_phase": "selected_parent_branch",
            "queue_order_ref": (
                "/continuation/request_wide_order/deferred_fact_queue"
            ),
            "is_next_command": False,
            "consume_once": True,
            "replay_allowed": False,
        }
    }


def _root_fact_queue_anchor(
    *,
    contract: TypedRequestContract,
    child_handle: str,
    lineage_token: str,
    outermost_disclosed_root_pointer: str | None,
    draft_shape: bool,
) -> dict[str, Any]:
    """Repeat the exact first fact on every descendant response.

    The response-local child tables remain authoritative for later facts.  The
    anchor removes the only cross-response inference: which ancestor fact must
    begin the first batch for this disclosed root.
    """

    if outermost_disclosed_root_pointer is None:
        return {}
    try:
        action, parent_handle, key, shape, root_child_handle = (
            typed_schema_lineage_root_fact(
                contract,
                child_handle=child_handle,
                token=lineage_token,
            )
        )
    except TypedRequestError:
        return {}
    fact = (
        ["--append", parent_handle, shape, root_child_handle]
        if action == "append"
        else ["--map-put", parent_handle, key, shape, root_child_handle]
    )
    payload = _deferred_dynamic_fact_payload(
        fact,
        draft_shape=draft_shape,
    ).get("deferred_fact")
    if not isinstance(payload, Mapping) or not isinstance(payload.get("argv"), list):
        return {}
    return {
        "root_fact_queue_anchor": {
            "outermost_disclosed_root_pointer": outermost_disclosed_root_pointer,
            "first_fact_argv": list(payload["argv"]),
            "first_batch_must_start_with_first_fact": True,
            "batch_limit": MAX_TYPED_ACTIONS_PER_APPLY,
        }
    }


def _bind_container_value_pointers(
    child_contract: dict[str, Any],
    nested_disclosures: list[dict[str, Any]],
    pointer: str,
) -> None:
    """Scope child facts and disclosures to the value selected by the lineage token."""

    def member_pointer(key: str) -> str:
        escaped = key.replace("~", "~0").replace("/", "~1")
        return f"{pointer}/{escaped}"

    array_facts = child_contract.get("scalar_array_item_facts")
    if isinstance(array_facts, dict):
        array_facts["business_values_pointer"] = pointer
    for group in ("fixed_scalar_member_facts", "branch_choices"):
        rows = child_contract.get(group)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("key"), str):
                row["business_value_pointer"] = member_pointer(row["key"])
                row["condition"] = "current_business_request_contains_member"
    for row in nested_disclosures:
        row["business_value_pointer"] = member_pointer(str(row["key"]))
