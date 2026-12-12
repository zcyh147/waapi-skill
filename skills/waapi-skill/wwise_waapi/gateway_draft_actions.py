"""Select the next action from the checked state, business adapter and bound roles."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import gateway_copy
from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .gateway_copy import operation_draft_prefix_copy_binding
from .gateway_draft_build_actions import (
    artifact_next_action,
    console_next_action,
    soundbank_next_action,
)
from .gateway_draft_continuation import DraftContinuation
from .gateway_draft_core_actions import (
    compound_undo_next_action,
    core_project_next_action,
    project_setting_next_action,
    source_control_next_action,
)
from .gateway_draft_fields_actions import field_change_next_action
from .gateway_draft_graph_actions import graph_next_action
from .gateway_draft_host_actions import (
    authoring_resource_next_action,
    authoring_ui_next_action,
    debug_next_action,
    host_control_next_action,
)
from .gateway_draft_import_actions import audio_import_next_action, declaration_next_action
from .gateway_draft_object_actions import (
    assignment_next_action,
    initial_binding_next_action,
    lifecycle_next_action,
    object_change_next_action,
)
from .gateway_draft_preview_command import checked_business_action
from .gateway_draft_runtime_actions import runtime_control_next_action, soundengine_next_action
from .operation_drafts import OperationDraftRecord
from .operation_registry import operation_business_contract


def _business_next_action_binding(
    record: OperationDraftRecord,
    *,
    task_authority: str | None,
    state_dir: str | Path | None,
) -> dict[str, Any]:
    authority = task_authority or "<task-authority-from-draft-start>"
    base = [
        "python",
        gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
        "gateway.py",
    ]
    binding = [
        record.draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        str(record.revision),
    ]
    raw_session = (
        record.composition.get("business_session")
        if record.composition is not None
        else None
    )
    session = (
        None
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    adapter = business_adapter(record.operation)
    if record.check is not None:
        return checked_business_action(
            record, authority=authority, base=base, state_dir=state_dir,
        )
    object_bind_prefix = [*base, "draft-bind-object", *binding]
    by_id = operation_draft_prefix_copy_binding(object_bind_prefix)
    by_id["append"] = ["--object-id", "<exact-guid>"]
    by_verified_creation = operation_draft_prefix_copy_binding(object_bind_prefix)
    by_verified_creation["append"] = ["--verified-created-from", "<creation-transaction-id>"]
    by_verified_creation["requires"] = "sealed_independent_root_identity_and_fresh_exact_GUID_name_type_path_match"
    by_verified_creation["selected_created_node"] = {"append": ["--created-result-handle", "<returned-created-result-handle>"],
        "requires": "same_transaction_verified_ordinary_created_node; copy_its_configuration_binding",
        "default_without_selection": "created_root_only"}
    by_path_segments = operation_draft_prefix_copy_binding(object_bind_prefix)
    by_path_segments["append_repeated"] = [
        "--object-path-segment",
        "<one-exact-user-path-segment-without-separators>",
    ]
    by_path_segments["segment_order"] = "root_to_leaf"
    object_binding = {
        "by_id": by_id,
        "by_verified_creation": by_verified_creation,
        "by_path_segments": by_path_segments,
        "selection_rule": (
            "user_supplied_complete_path_requires_by_path_segments; "
            "user_supplied_name_without_a_path_requires_query_then_by_id; "
            "user_selected_guid_uses_by_id"
        ),
        "path_rule": (
            "copy_each_nonempty_literal_business_name_root_to_leaf; gateway_"
            "inserts_every_wwise_separator; type_prefixes_are_forbidden"
        ),
        "new_target_parent_rule": (
            "when_the_user_supplies_a_complete_new_object_path_bind_every_segment_"
            "except_the_final_new_object_name; pass_that_final_segment_once_as_the_"
            "later_declaration_name; never_skip_the_immediate_parent_or_substitute_"
            "an_ancestor; a_missing_immediate_parent_is_a_structured_stop"
        ),
        "name_rule": "unscoped_name_is_not_a_mutation_identity",
        "result": "copy_the_returned_bound_object.handle",
        "result_validation_rule": (
            "before_declaration_compare_returned_name_and_path_to_the_user_"
            "target; when_business_kind_resolution_status_is_resolved_and_the_"
            "user_supplied_a_business_type_compare_business_kind_not_the_"
            "version_specific_reflected_type; when_status_is_ambiguous_stop_only_"
            "when_the_user_supplied_a_business_type; continue_when_the_user_did_"
            "not_state_a_business_type_and_the_returned_name_and_path_match; "
            "hierarchy_label_is_not_an_object_type; bind_again_or_stop_if_they_"
            "differ"
        ),
        "use_only_for": [
            "existing_target",
            "new_target_parent",
            "output_bus",
            "event_parent",
            "custom_reference_value",
        ],
    }
    if record.operation == "object.setProperty":
        context_binding = operation_draft_prefix_copy_binding(
            [*base, "draft-bind-switch-child-context", *binding]
        )
        context_binding["append"] = ["--owner-handle", "<bound-switch-owner-handle>",
                                     "--child-handle", "<bound-direct-child-handle>"]
        context_binding["result"] = "copy_the_returned_bound_context.handle_as_object_handle"
        object_binding["switch_child_context"] = context_binding
    if record.operation == "object.set":
        event_action_by_event_path_segments = (
            operation_draft_prefix_copy_binding(object_bind_prefix)
        )
        event_action_by_event_path_segments["append_repeated"] = [
            "--event-action-of-path-segment",
            "<one-exact-event-path-segment-without-separators>",
        ]
        event_action_by_event_path_segments["segment_order"] = "root_to_leaf"
        event_action_by_event_path_segments["gateway_owned_resolution"] = (
            "the_single_direct_Action_child_of_the_exact_Event"
        )
        object_binding["event_action_by_event_path_segments"] = (
            event_action_by_event_path_segments
        )
        object_binding["selection_rule"] = (
            "user_supplied_complete_path_requires_by_path_segments; "
            "the_Action_owned_by_a_named_Event_requires_"
            "event_action_by_event_path_segments; "
            "user_supplied_name_without_a_path_requires_query_then_by_id; "
            "user_selected_guid_uses_by_id"
        )
    if record.operation == "object.create":
        object_binding["existing_same_name_root_merge_rule"] = (
            "after_exact_preflight_proves_the_existing_same_name_root_and_the_"
            "user_requests_merge; bind_that_root_direct_parent_not_the_existing_"
            "root; declare_the_existing_root_name_once; configure_name_conflict_"
            "merge; never_use_the_existing_root_as_its_own_new_parent"
        )
    if adapter.family == "audio-import":
        object_binding["import_row_path_rule"] = (
            "existing_import_row_bind_the_complete_existing_sound_path_including_"
            "its_final_sound_name; new_import_row_bind_only_its_exact_existing_"
            "immediate_parent_and_pass_the_final_new_sound_name_once_in_the_"
            "declaration; never_reuse_a_parent_binding_for_an_existing_row; "
            "semantic_kind_belongs_to_the_business_declaration; wwise_type_prefixes_"
            "are_forbidden"
        )
    role_declaration = adapter.role_declaration
    if role_declaration is not None:
        object_binding.pop("new_target_parent_rule", None)
    forbidden_inputs = [
        "native_request",
        "model_invented_object_path",
        "object_type",
        "metadata_scope",
        "waapi_args",
        "waapi_options",
    ]
    business_contract = operation_business_contract(
        record.operation,
        record.version,
    )
    if not adapter.supports_field_discovery:
        object_binding = {
            **object_binding,
            "use_only_for": business_contract["binding"]["roles"],
            "role_assignment": (
                "bind_each_required_role_then_copy_its_returned_handle_into_"
                "the_same_named_declaration_field"
            ),
        }

    context = DraftContinuation(
        record, session, adapter, base, authority, binding, object_binding, forbidden_inputs, business_contract,
    )
    if adapter.family == "object-lifecycle":
        return lifecycle_next_action(context)
    if adapter.family == "soundengine-control-business":
        return soundengine_next_action(context)
    if adapter.family == "runtime-control-business":
        return runtime_control_next_action(context)
    if adapter.family == "project-setting-business":
        return project_setting_next_action(context)
    if adapter.family == "source-control-business":
        return source_control_next_action(context)
    if adapter.family == "core-project-object":
        return core_project_next_action(context)
    if adapter.family == "compound-undo-business":
        return compound_undo_next_action(context)
    if adapter.family == "debug-host-control":
        return debug_next_action(context)
    if adapter.family == "authoring-ui-business":
        return authoring_ui_next_action(context)
    if adapter.family == "exact-artifact-code":
        return artifact_next_action(context)
    if adapter.family == "cli-console-business":
        return console_next_action(context)
    if adapter.family in {"authoring-model-business", "authoring-layout-business"}:
        return authoring_resource_next_action(context)
    if adapter.family == "host-ui-debug-business":
        return host_control_next_action(context)
    if adapter.family == "soundbank-planning":
        return soundbank_next_action(context)
    if session is None:
        return initial_binding_next_action(context)
    if role_declaration is not None:
        return assignment_next_action(context)
    if adapter.supports_type_discovery and record.operation != "object.setRTPC":
        return graph_next_action(context)
    if not adapter.supports_field_discovery:
        return object_change_next_action(context)
    if adapter.supports_field_discovery and adapter.family != "audio-import":
        return field_change_next_action(context)
    if adapter.family == "audio-import":
        return audio_import_next_action(context)
    return declaration_next_action(context)
