"""Share revision-bound command prefixes and exact role selector rules."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .business_adapters import BusinessAdapter
from .business_declaration_state import BusinessDeclarationSession
from .gateway_copy import operation_draft_prefix_copy_binding
from .operation_drafts import OperationDraftRecord


@dataclass(frozen=True, slots=True)
class DraftContinuation:
    """Copy-ready arguments and handles scoped to one editable Draft revision."""

    record: OperationDraftRecord
    session: BusinessDeclarationSession | None
    adapter: BusinessAdapter
    base: list[str]
    authority: str
    binding: list[str]
    object_binding: dict[str, Any]
    forbidden_inputs: list[str]
    business_contract: Mapping[str, Any]

    def prefix(self, command: str) -> list[str]:
        return [*self.base, command, *self.binding]

    def role_object_binding(self, next_role: str) -> dict[str, Any]:
        object_binding = self.object_binding
        record = self.record
        object_bind_prefix = self.prefix("draft-bind-object")
        role_bind_prefix = [*object_bind_prefix, "--role", next_role]
        role_by_id = operation_draft_prefix_copy_binding(role_bind_prefix)
        role_by_id["append"] = ["--object-id", "<exact-guid>"]
        role_by_path_segments = operation_draft_prefix_copy_binding(
            role_bind_prefix
        )
        role_by_path_segments["append_repeated"] = [
            "--object-path-segment",
            "<one-exact-user-path-segment-without-separators>",
        ]
        role_by_path_segments["segment_order"] = "root_to_leaf"
        role_by_path_segments["scoped_child_of_complete_parent"] = {
            "append_child": [
                "--scoped-child-name",
                "<exact-direct-child-name>",
            ],
            "append_parent_repeated": [
                "--parent-path-segment",
                "<one-exact-parent-path-segment-without-separators>",
            ],
            "parent_segment_order": "root_to_leaf",
            "gateway_owned_resolution": (
                "join_parent_segments_and_child_then_require_one_exact_row"
            ),
            "direct_query_before_binding": "forbidden",
        }
        result = {
            **object_binding,
            "by_id": role_by_id,
            "by_path_segments": role_by_path_segments,
            "selection_rule": (
                "user_supplied_complete_path_requires_by_path_segments; "
                "complete_parent_path_plus_exact_direct_child_name_requires_"
                "by_path_segments.scoped_child_of_complete_parent_without_a_"
                "query; "
                "truly_unscoped_name_requires_query_then_by_id; "
                "user_selected_guid_uses_by_id"
            ),
            "name_rule": (
                "a_name_scoped_to_one_user_supplied_complete_parent_path_is_a_"
                "closed_child_identity; only_a_truly_unscoped_name_requires_a_"
                "query"
            ),
            "next_role": next_role,
            "use_only_for": [next_role],
            "role_assignment": (
                "copy this Gateway-owned role prefix exactly, then copy "
                "the returned handle into the same named declaration field"
            ),
        }
        if record.operation in {"switchContainer.addAssignment", "switchContainer.removeAssignment"}:
            result.update({
                "selection_rule": (
                    "complete_path_or_scoped_child_uses_by_path_segments;_"
                    "unscoped_name_requires_query_then_by_id;_selected_GUID_uses_by_id"
                ),
                "name_rule": "scoped_child_is_exact_identity;_query_only_unscoped_names",
                "path_rule": "copy_literal_nonempty_segments_root_to_leaf;_Gateway_inserts_separators;_no_type_prefixes",
                "result_validation_rule": (
                    "match_returned_name_and_path_to_user_target;_for_user_stated_type_use_resolved_business_kind_"
                    "not_reflected_type_and_stop_if_ambiguous;_hierarchy_labels_are_not_types;_rebind_or_stop_on_mismatch"
                ),
                "role_assignment": "copy_role_prefix_exactly;_use_returned_handle_in_same_named_declaration_field",
            })
        return result
