"""Project Draft lifecycle state with the applicable business or typed receipt."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from .design_preview import design_receipt
from .gateway_contracts import GATEWAY_RESULT_CONTRACT
from .gateway_draft_actions import _business_next_action_binding
from .gateway_draft_facts import draft_facts
from .gateway_draft_receipt import business_draft_receipt
from .gateway_draft_typed_actions import editable_typed_draft
from .operation_drafts import OPERATION_DRAFT_CONTRACT, OperationDraftRecord, OperationDraftState
from .operation_registry import operation_uses_business_declaration


def operation_draft_payload(
    command: str,
    record: OperationDraftRecord,
    *,
    offline: bool = True,
    state_dir: str | Path | None = None,
    compact_actions: Sequence[Mapping[str, Any]] | None = None,
    prior_record: OperationDraftRecord | None = None,
    task_authority: str | None = None,
) -> dict[str, Any]:
    """Project bounded lifecycle facts without inventing adapter-owned fields."""

    if record.intent == "design" and record.check is not None:
        receipt = design_receipt(command, record.check["design_preview"], offline=offline)
        draft = {
            "draft_id": record.draft_id, "revision": record.revision, "intent": "design",
            "lifecycle_state": record.state.value, "check": {"status": "passed"},
        }
        if command == "draft-check" and (record.composition or {}).get("compound_parent"):
            draft["next_action_binding"] = _business_next_action_binding(
                record, task_authority=task_authority, state_dir=state_dir,
            )
        return {"draft": draft, **receipt}

    projection = draft_facts(
        command, record, compact_actions=compact_actions, prior_record=prior_record,
    )
    draft = {
        "contract": OPERATION_DRAFT_CONTRACT,
        "draft_id": record.draft_id,
        "lifecycle_state": record.state.value,
        "revision": record.revision,
        "binding": {
            "operation": record.operation,
            "version": record.version,
            "schema_digest": record.schema_digest,
        },
        **(
            {}
            if compact_actions is not None
            else {
                "created_at": record.created_at,
                "updated_at": record.updated_at,
                "expires_at": record.expires_at,
            }
        ),
        **projection,
    }
    if (
        record.state is OperationDraftState.EDITABLE
        and operation_uses_business_declaration(
            record.operation,
            record.version,
        )
    ):
        return business_draft_receipt(
            command, record, draft, task_authority=task_authority, prior_record=prior_record,
            state_dir=state_dir, offline=offline,
        )
    if record.state is OperationDraftState.EDITABLE:
        draft = editable_typed_draft(
            command, record, draft, compact_actions=compact_actions, task_authority=task_authority,
        )
    if record.intent == "design":
        draft["intent"] = "design"
    return {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": record.state.value,
        "command": command,
        "offline": offline,
        "draft": draft,
    }
