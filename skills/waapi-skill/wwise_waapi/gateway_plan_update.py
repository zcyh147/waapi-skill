"""Revalidate the bound business session and apply one revision-checked plan change."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from .business_declaration_state import BusinessDeclarationSession
from .gateway_draft_binding import _BusinessBinding
from .gateway_draft_view import operation_draft_payload
from .gateway_response import dispatch_call_summary
from .gateway_schema_binding import operation_draft_schema_digest
from .operation_composer import operation_composer_digest
from .operation_drafts import OperationDraftBindingDrift


def load_plan_session(binding: _BusinessBinding, *, scope: str) -> BusinessDeclarationSession:
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            f"Live project or Wwise build differs from the {scope} binding."
        )
    return session


def apply_plan_update(
    args: argparse.Namespace,
    binding: _BusinessBinding,
    *,
    update: Callable[[BusinessDeclarationSession], BusinessDeclarationSession],
    detected_version: str,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload
