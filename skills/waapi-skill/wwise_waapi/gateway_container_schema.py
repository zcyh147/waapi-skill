"""Versioned map and array disclosures bound to the parent schema lineage."""

from __future__ import annotations

import argparse
from typing import Any

from .gateway_container_continuations import (
    _container_schema_binding_argv,
    _dynamic_branch_disclosure_continuation,
    _dynamic_disclosure_copy_commands,
    _dynamic_next_command_decision,
    _fixed_nested_container_disclosures,
    _next_array_item_disclosure,
    _next_array_sibling_disclosure,
    _next_map_sibling_disclosure,
    _next_nested_disclosure_selector,
)
from .gateway_container_facts import (
    _bind_container_value_pointers,
    _bind_dynamic_branch_facts,
    _bind_dynamic_scalar_array_facts,
    _compact_fixed_scalar_member_facts,
    _deferred_dynamic_fact_payload,
    _root_fact_queue_anchor,
    _selected_parent_branch_fact_payload,
)
from .gateway_errors import GatewayInputError
from .operation_composer import MAX_TYPED_ACTIONS_PER_APPLY, operation_draft_construction_boundary
from .typed_requests import (
    TypedRequestContract,
    TypedRequestError,
    dynamic_array_item_choices,
    dynamic_array_item_handle,
    dynamic_container_disclosure,
    dynamic_map_container_choices,
    dynamic_map_entry_handle,
    parse_typed_schema_lineage_token,
    typed_schema_lineage_business_pointer,
    typed_schema_lineage_root_business_pointer,
    typed_schema_lineage_token,
)


def disclose_typed_container(
    args: argparse.Namespace,
    *,
    contract: TypedRequestContract,
) -> dict[str, Any]:
    """Disclose the next map or array node after public request-route validation."""
    draft_shape = contract.as_gateway_payload()["input_shape"] == "draft"
    if args.schema_digest is None and args.parent_schema_token is None:
        raise GatewayInputError(
            "A root typed container requires its exact schema digest"
        )
    if (
        args.schema_digest is not None
        and args.schema_digest != contract.schema_digest
    ):
        raise GatewayInputError("Typed request schema digest is stale")
    parent_handle = (
        args.map_handle
        if args.command == "request-map-container"
        else args.array_handle
    )
    parent_lineage = parse_typed_schema_lineage_token(
        contract,
        parent_handle=parent_handle,
        token=args.parent_schema_token,
    )
    parent_schema = parent_lineage[0] if parent_lineage is not None else None
    parent_section = parent_lineage[1] if parent_lineage is not None else None
    if args.command == "request-map-container":
        map_choices = dynamic_map_container_choices(
            contract,
            map_handle=args.map_handle,
            key=args.key,
            shape=args.shape,
            parent_schema=parent_schema,
            parent_section=parent_section,
        )
        if len(map_choices) > 1 and args.choice_handle is None:
            return {
                "contract": "waapi-skill.typed-map-container-choices/v1",
                "ok": True,
                "status": "choice_required",
                "command": args.command,
                "version": contract.version,
                "uri": contract.uri,
                "schema_digest": contract.schema_digest,
                "map_handle": args.map_handle,
                "key": args.key,
                "shape": args.shape,
                "choices": [
                    {
                        "handle": choice_handle,
                        "accepted_type": str(variant.get("type")),
                        "required_keys": list(variant.get("required", ())),
                    }
                    for choice_handle, _variant_index, variant in map_choices
                ],
                "continuation": {
                    "subcommand": "request-map-container",
                    "choice_flag": "--choice-handle <choice_handle>",
                    "choice_argv": [
                        "request-map-container",
                        args.api,
                        *_container_schema_binding_argv(
                            contract,
                            parent_schema_token=args.parent_schema_token,
                        ),
                        "--map-handle",
                        args.map_handle,
                        "--key",
                        args.key,
                        "--shape",
                        args.shape,
                        *(
                            ["--parent-schema-token", args.parent_schema_token]
                            if args.parent_schema_token is not None
                            else []
                        ),
                        "--choice-handle",
                        "<choice_handle_from_this_response>",
                    ],
                },
            }
        child_handle = dynamic_map_entry_handle(
            contract,
            map_handle=args.map_handle,
            key=args.key,
            shape=args.shape,
            choice_handle=args.choice_handle,
            parent_schema=parent_schema,
            parent_section=parent_section,
        )
        key: str | int = args.key
        fact = ["--map-put", args.map_handle, args.key, args.shape, child_handle]
    else:
        array_choices = (
            dynamic_array_item_choices(
                contract,
                array_handle=args.array_handle,
                index=args.index,
                shape=args.shape,
                parent_schema=parent_schema,
                parent_section=parent_section,
            )
            if args.array_handle in contract.fields_by_handle
            or parent_schema is not None
            else ()
        )
        if len(array_choices) > 1 and args.choice_handle is None:
            return {
                "contract": "waapi-skill.typed-array-item-choices/v1",
                "ok": True,
                "status": "choice_required",
                "command": args.command,
                "version": contract.version,
                "uri": contract.uri,
                "schema_digest": contract.schema_digest,
                "array_handle": args.array_handle,
                "index": args.index,
                "shape": args.shape,
                "choices": [
                    {
                        "handle": choice_handle,
                        "accepted_type": str(variant.get("type")),
                        "required_keys": list(variant.get("required", ())),
                    }
                    for choice_handle, _variant_index, variant in array_choices
                ],
                "continuation": {
                    "subcommand": "request-array-item",
                    "choice_flag": "--choice-handle <choice_handle>",
                    "choice_argv": [
                        "request-array-item",
                        args.api,
                        *_container_schema_binding_argv(
                            contract,
                            parent_schema_token=args.parent_schema_token,
                        ),
                        "--array-handle",
                        args.array_handle,
                        "--index",
                        str(args.index),
                        "--shape",
                        args.shape,
                        *(
                            ["--parent-schema-token", args.parent_schema_token]
                            if args.parent_schema_token is not None
                            else []
                        ),
                        "--choice-handle",
                        "<choice_handle_from_this_response>",
                    ],
                },
            }
        child_handle = dynamic_array_item_handle(
            contract,
            array_handle=args.array_handle,
            index=args.index,
            shape=args.shape,
            choice_handle=args.choice_handle,
            parent_schema=parent_schema,
            parent_section=parent_section,
        )
        key = args.index
        fact = ["--append", args.array_handle, args.shape, child_handle]
    child_contract = dynamic_container_disclosure(
        contract,
        parent_handle=parent_handle,
        key=str(key),
        shape=args.shape,
        child_handle=child_handle,
        member_key=args.member_key,
        parent_schema=parent_schema,
        parent_section=parent_section,
        choice_handle=getattr(args, "choice_handle", None),
    )
    child_contract.pop("schema_lineage")
    _bind_dynamic_branch_facts(
        child_contract,
        child_handle=child_handle,
        draft_shape=draft_shape,
    )
    _bind_dynamic_scalar_array_facts(
        child_contract,
        child_handle=child_handle,
        draft_shape=draft_shape,
    )
    child_contract["fact_literal_policy"] = {
        "copy_handles_and_choice_handles_exactly": True,
        "placeholder_or_added_punctuation": "invalid",
        "business_value_placeholders_must_be_replaced": True,
    }
    lineage_token = typed_schema_lineage_token(
        contract,
        child_handle=child_handle,
        parent_token=args.parent_schema_token,
        parent_handle=parent_handle,
        key=str(key),
        shape=args.shape,
        choice_handle=getattr(args, "choice_handle", None),
    )
    try:
        current_business_value_pointer = typed_schema_lineage_business_pointer(
            contract,
            child_handle=child_handle,
            token=lineage_token,
        )
        outermost_disclosed_root_pointer = (
            typed_schema_lineage_root_business_pointer(
                contract,
                child_handle=child_handle,
                token=lineage_token,
            )
        )
    except TypedRequestError:
        # Legacy unlineaged dynamic parents remain usable for their bounded
        # current response, but cannot claim a canonical business pointer.
        current_business_value_pointer = None
        outermost_disclosed_root_pointer = None
    nested_container_disclosures = _fixed_nested_container_disclosures(
        args,
        contract=contract,
        child_handle=child_handle,
        child_contract=child_contract,
        lineage_token=lineage_token,
    )
    if current_business_value_pointer is not None:
        _bind_container_value_pointers(
            child_contract, nested_container_disclosures, current_business_value_pointer
        )
    _compact_fixed_scalar_member_facts(child_contract)
    branch_continuation = _dynamic_branch_disclosure_continuation(
        args,
        contract=contract,
        child_handle=child_handle,
        child_contract=child_contract,
        lineage_token=lineage_token,
    )
    if branch_continuation:
        # A branch response owns the sole next container command. Direct
        # schema siblings are disclosed by the selected branch response,
        # after the Gateway has revalidated that exact parent lineage.
        nested_container_disclosures = []
    next_item_disclosure = _next_array_item_disclosure(
        args,
        contract=contract,
        child_handle=child_handle,
        lineage_token=lineage_token,
    )
    next_sibling_disclosure = _next_array_sibling_disclosure(
        args,
        contract=contract,
        parent_schema=parent_schema,
        parent_section=parent_section,
        current_business_value_pointer=current_business_value_pointer,
    )
    if not next_sibling_disclosure:
        next_sibling_disclosure = _next_map_sibling_disclosure(
            args,
            contract=contract,
            parent_schema=parent_schema,
            parent_section=parent_section,
            current_business_value_pointer=current_business_value_pointer,
        )
    deferred_fact = _deferred_dynamic_fact_payload(
        fact,
        draft_shape=draft_shape,
    )
    selected_parent_branch_fact = _selected_parent_branch_fact_payload(
        args,
        parent_handle=parent_handle,
        draft_shape=draft_shape,
    )
    if "deferred_fact" in deferred_fact:
        blocked_by: list[str] = []
        if branch_continuation:
            blocked_by.append("branch_disclosure")
        if blocked_by:
            deferred_fact["deferred_fact"]["blocked_by"] = blocked_by
    response = {
        "contract": "waapi-skill.typed-container-handle/v1",
        "ok": True,
        "status": "ok",
        "command": args.command,
        "version": contract.version,
        "uri": contract.uri,
        "schema_digest": contract.schema_digest,
        "parent_handle": parent_handle,
        "key": key,
        "shape": args.shape,
        "handle": child_handle,
        **(
            {
                "business_value_scope": {
                    "current_value_pointer": current_business_value_pointer,
                    "outermost_disclosed_root_pointer": (
                        outermost_disclosed_root_pointer
                    ),
                    "current_value_only": True,
                    "unrelated_prompt_objects_do_not_satisfy_member_conditions": True,
                }
            }
            if current_business_value_pointer is not None
            else {}
        ),
        "schema_lineage_token": lineage_token,
        "schema_lineage_authority": {
            "returned_token_scope": (
                "direct_descendants_of_this_handle_only"
            ),
            "returned_token_handle": child_handle,
            "not_valid_for": "sibling_items_in_parent_array",
            **(
                {
                    "sibling_item_parent": {
                        "array_handle": parent_handle,
                        "parent_schema_token": args.parent_schema_token,
                        "copy_parent_schema_token_exactly": True,
                        "index_source": (
                            "next_business_present_sibling_index"
                        ),
                        "disclosure_condition": (
                            "current_business_request_contains_that_index"
                        ),
                        "allowed_after": (
                            "current_node_fact_apply_success_then_all_"
                            "business_present_current_item_descendant_nodes_if_any"
                            if args.parent_schema_token is not None
                            else "current_root_fact_apply_success"
                        ),
                        "absent_index_forbidden": True,
                        "is_next_command": False,
                    }
                }
                if args.command == "request-array-item"
                and args.parent_schema_token is not None
                else {}
            ),
        },
        "continuation": {
            **next_sibling_disclosure,
            # Copy-ready nested commands are the current response's
            # actionable continuation. Keep the complete schema-ordered
            # list before repeated queue and request-wide guidance so
            # every exact candidate remains visible in a bounded
            # shell-tool prefix.
            **(
                {
                    "nested_container_disclosures": (
                        nested_container_disclosures
                    ),
                    "nested_container_order": (
                        "branch_then_current_node_facts_then_schema_members_"
                        "then_descendants"
                        if branch_continuation
                        else "current_node_facts_then_schema_members_then_descendants"
                    ),
                }
                if nested_container_disclosures
                else {}
            ),
            **_root_fact_queue_anchor(
                contract=contract,
                child_handle=child_handle,
                lineage_token=lineage_token,
                outermost_disclosed_root_pointer=(
                    outermost_disclosed_root_pointer
                ),
                draft_shape=draft_shape,
            ),
            **selected_parent_branch_fact,
            **_dynamic_next_command_decision(
                draft_shape=draft_shape,
                outermost_disclosed_root_pointer=(
                    outermost_disclosed_root_pointer
                ),
                branch_continuation=branch_continuation,
                nested_container_disclosures=nested_container_disclosures,
                next_item_disclosure=next_item_disclosure,
                next_sibling_disclosure=next_sibling_disclosure,
                deferred_fact=deferred_fact,
                selected_parent_branch_fact=selected_parent_branch_fact,
            ),
            "request_wide_order": {
                "phase": "node_local_disclosure_then_facts",
                "root_boundary": (
                    "finish_current_root_nodes_before_next_root"
                ),
                "traversal": "response_tree_preorder",
                "nested_member_order": "schema_property_order",
                "child_fact_order": "child_contract_schema_order",
                "deferred_fact_queue": {
                    "traversal": "response_tree_preorder",
                    "node_steps": [
                        *(
                            ["selected_parent_branch_fact"]
                            if selected_parent_branch_fact
                            else []
                        ),
                        "deferred_parent_fact",
                        "child_contract_facts",
                        "then_descendant_response_nodes",
                    ],
                    "forbidden": [
                        "descendant_fact_before_current_node_parent_or_child_facts",
                        "next_outer_sibling_disclosure_before_current_root_facts",
                        "one_fact_apply_batch_spanning_disclosed_nodes",
                    ],
                },
                "this_handle_is_not_a_complete_request": True,
            },
            "subcommand": "draft-apply" if draft_shape else "typed-call",
            **(
                {
                    "draft_fact_execution": {
                        "prefix_source": (
                            "latest_draft_response.next_action_binding."
                            "fixed_argv_prefix"
                        ),
                        "complete_command_formula": [
                            "copy_every_prefix_argv_from_prefix_source",
                            (
                                "append_current_node_deferred_parent_fact_"
                                "when_present"
                            ),
                            (
                                "append_every_business_present_child_contract_"
                                "fact_in_schema_order"
                            ),
                            "execute_once_as_one_shell_tool_call",
                        ],
                        "runner_only_or_prefix_only_command": "invalid",
                        "batch_scope": "current_disclosed_node_only",
                        "complete_action_groups_in_queue_order": True,
                        "maximum_actions": MAX_TYPED_ACTIONS_PER_APPLY,
                        "count_each_literal_action_flag": True,
                        "seventh_action": (
                            "stop_before_it_execute_first_six_then_read_response"
                        ),
                        "copy_returned_handles_exactly": True,
                    }
                }
                if draft_shape
                else {}
            ),
            **next_item_disclosure,
            **deferred_fact,
            **branch_continuation,
            **_next_nested_disclosure_selector(
                nested_container_disclosures,
                next_sibling_disclosure=next_sibling_disclosure,
            ),
        },
        # Keep the control-flow contract before the potentially large
        # schema table. Fresh agents must see the exact next-action
        # decision even when a shell tool renders only an output prefix.
        "child_contract": child_contract,
    }
    if draft_shape:
        read_only_draft = (
            args.api.startswith("ak.")
            and contract.effect == "read"
        )
        response["construction_state"] = {
            "complete": False,
            "disclosure_replay_allowed": False,
            "next_phase": (
                "apply_current_node_facts_then_continue_dynamic_disclosures"
            ),
            "completion_boundary": (
                "draft-check" if read_only_draft else "draft-check_then_preview"
            ),
            "construction_boundary": (
                operation_draft_construction_boundary(
                    read_only=read_only_draft
                )
            ),
        }
    response["continuation"] = _dynamic_disclosure_copy_commands(
        response["continuation"]
    )
    return response
