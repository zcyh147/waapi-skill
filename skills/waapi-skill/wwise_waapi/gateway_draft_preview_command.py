"""Offer immutable Preview only according to the checked operation action."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import gateway_copy
from .compound_undo_business import CompoundParentDraftBinding
from .draft_authorization import DraftAction, draft_action
from .gateway_copy import operation_draft_exact_copy_binding, operation_draft_prefix_copy_binding
from .operation_drafts import OperationDraftRecord
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS
from .typed_operations import compound_business_child_operations


def _draft_preview_command(
    record: OperationDraftRecord,
    *,
    action: DraftAction,
    task_authority: str,
    state_dir: str | Path | None,
) -> dict[str, Any]:
    return gateway_copy.transaction_next_command(
        "preview-from-draft",
        [
            "preview-from-draft",
            record.draft_id,
            "--task-authority",
            task_authority,
            "--expected-revision",
            str(record.revision),
            *action.preview_flags(),
        ],
        state_dir=state_dir,
    )


def checked_business_action(record, *, authority, base, state_dir):
    raw_compound_parent = (
        record.composition.get("compound_parent")
        if record.composition is not None
        else None
    )
    if raw_compound_parent is not None:
        parent = CompoundParentDraftBinding.from_dict(
            raw_compound_parent
        )
        start_next_child = [
            *base,
            "draft-start-undo-child",
            parent.draft_id,
            "--task-authority",
            parent.task_authority,
            "--expected-revision",
            str(parent.expected_revision),
        ]
        finish_parent = [
            *base,
            "draft-declare-undo-plan",
            parent.draft_id,
            "--task-authority",
            parent.task_authority,
            "--expected-revision",
            str(parent.expected_revision),
        ]
        return {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "required_next_phase": (
                "return_checked_child_to_compound_parent"
            ),
            "checked_child_argument": [
                "--child-draft",
                record.draft_id,
                authority,
            ],
            "start_next_child": {
                **operation_draft_prefix_copy_binding(
                    start_next_child
                ),
                "append": ["--operation <eligible-child-operation>"],
                "eligible_operations": sorted(
                    compound_business_child_operations(record.version)
                ),
            },
            "finish_parent": {
                **operation_draft_prefix_copy_binding(finish_parent),
                "append": [
                    "--display-name <user-facing-Wwise-Undo-step-name>",
                    "each checked_child_argument in exact user-requested order",
                ],
            },
            "child_preview": "forbidden",
            "decision_rule": (
                "start_next_child_when_a_requested_child_outcome_remains; "
                "otherwise_finish_parent_with_every_checked_child_argument"
            ),
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        }
    preview = _draft_preview_command(
        record,
        action=draft_action(record.operation, record.version),
        task_authority=authority,
        state_dir=state_dir,
    )
    return {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "required_next_phase": "preview_from_checked_business_draft",
        **operation_draft_exact_copy_binding(preview["full_argv"]),
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
    }
