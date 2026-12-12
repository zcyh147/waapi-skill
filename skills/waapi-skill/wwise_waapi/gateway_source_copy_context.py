"""Proof scope and Save choices for checked, previewed and verified copies."""

from __future__ import annotations

from pathlib import Path

from . import gateway_copy


def source_copy_save_choice(next_command, *, stage, state_dir):
    """Disclose refusal without changing the normal policy-owned continuation."""
    return {
        'contract': 'waapi-skill.source-copy-save-choice/v1',
        'stage': stage,
        'selection_source': 'explicit_decline_otherwise_existing_policy',
        'save_notice': 'Save persists all pending changes in the current project, including changes outside this copy.',
        'evaluate_in_order': [
            {'choice': 'decline_save', 'condition': 'user_explicitly_declines_save',
                'command_pointer': '/continuation/next_command'},
            {'choice': 'prepare_save', 'condition': 'otherwise_continue_under_existing_policy',
                'command_pointer': '/next_command'},
        ],
        'first_true_choice_is_the_only_next_action': True,
        'decline_outcome': {'executes_save': False, 'complete_copy_preservation': False,
            'remaining_scope': 'ordinary_live_copy_observations',
            'remaining_action': ('normal_copy_preview_and_authorization' if stage == 'baseline'
                else 'finalize_existing_copy_without_complete_saved_proof')},
        'next_command': gateway_copy.transaction_next_command('continue-source-copy-proof',
            [*next_command['gateway_argv'], '--decline-save'], state_dir=state_dir),
    }


def source_copy_proof_context(*, configuration, project_guard, state_dir):
    return {'project_guard': dict(project_guard), 'state_dir': Path(state_dir),
        'binding': {'project_guard': dict(project_guard), 'connection_configuration': configuration}}


def source_copy_preview_context(*, request, configuration, project_guard, state_dir, draft, request_digest):
    from wwise_waapi.source_copy_proof import DECISION, ORIGIN

    composition = (draft.composition or {}) if draft is not None else {}
    origin = composition.get(ORIGIN)
    if origin is None and not (request["operation"] == "object.copy"
            and request["arguments"].get("verify_saved_source") is True):
        return None
    return {**source_copy_proof_context(configuration=configuration, project_guard=project_guard, state_dir=state_dir),
        "save_origin": origin, "proof_decision": composition.get(DECISION), "request_digest": request_digest}
