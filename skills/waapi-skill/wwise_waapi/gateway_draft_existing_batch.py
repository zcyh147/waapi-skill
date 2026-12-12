"""Validate and bind one ordered batch of existing target declarations."""

from __future__ import annotations

import argparse
import re
from typing import Any, Mapping

from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import ExistingObjectTarget
from .dispatcher import WwiseDispatcher
from .gateway_draft_batch import OBJECT_SET_BUSINESS_BATCH_MAX_ROWS
from .gateway_draft_binding import _open_business_binding
from .gateway_draft_values import _parse_object_graph_business_fields
from .gateway_draft_view import operation_draft_payload
from .gateway_errors import BusinessFieldInputError, GatewayInputError
from .gateway_response import dispatch_call_summary
from .gateway_schema_binding import operation_draft_schema_digest
from .gateway_transport import GatewayConnection
from .operation_composer import operation_composer_digest
from .operation_drafts import OperationDraftBindingDrift
from .operation_registry import operation_business_contract


def dispatch_business_existing_batch(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Declare one atomic batch from fixed fields or selected scoped handles."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    if binding.record.operation != "object.set":
        raise GatewayInputError(
            "draft-declare-existing-batch is available only for object.set"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    if raw_session is None:
        raise GatewayInputError("Bind every exact target before declaring the batch")
    session = BusinessDeclarationSession.from_dict(raw_session)
    if binding.context != session.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the business declaration binding."
        )
    declaration_contract = operation_business_contract(
        binding.record.operation,
        detected_version,
    ).get("declaration", {})
    raw_stable_field_types = (
        declaration_contract.get("field_value_types")
        if isinstance(declaration_contract, Mapping)
        else None
    )
    stable_field_names = (
        frozenset(raw_stable_field_types)
        if isinstance(raw_stable_field_types, Mapping)
        else frozenset()
    )

    row_order = list(args.row_order)
    rows: dict[str, str] = {}
    for first, second in args.row:
        first_is_handle = re.fullmatch(r"boh1-[0-9a-f]{32}", first) is not None
        second_is_handle = re.fullmatch(r"boh1-[0-9a-f]{32}", second) is not None
        if first_is_handle and not second_is_handle:
            declaration_id, object_handle = second, first
        else:
            declaration_id, object_handle = first, second
        if declaration_id in rows:
            raise GatewayInputError(
                f"Object-set batch declaration id {declaration_id!r} was supplied twice"
            )
        rows[declaration_id] = object_handle
    if (
        not 1 <= len(row_order) <= OBJECT_SET_BUSINESS_BATCH_MAX_ROWS
        or len(row_order) != len(set(row_order))
        or set(row_order) != set(rows)
    ):
        raise GatewayInputError(
            "Object-set batch row order must name each of 1..8 supplied rows exactly once"
        )

    stable_by_id: dict[str, list[tuple[str, str]]] = {}
    dynamic_by_id: dict[str, list[tuple[str, str]]] = {}
    for declaration_id, field_name, value in args.field:
        if field_name not in stable_field_names:
            raise BusinessFieldInputError(
                "Unknown fixed business field; choose a disclosed field or discover a field handle.",
                error_code="UNKNOWN_BUSINESS_FIELD",
                details={"declaration_id": declaration_id, "field": field_name,
                         "choices": sorted(stable_field_names), "draft_changed": False},
            )
        stable_by_id.setdefault(declaration_id, []).append((field_name, value))
    for declaration_id, handle, value in args.field_value:
        dynamic_by_id.setdefault(declaration_id, []).append((handle, value))
    if (set(stable_by_id) | set(dynamic_by_id)) - set(rows):
        raise GatewayInputError(
            "Object-set batch fields reference an unknown declaration id"
        )
    if any(
        declaration_id not in stable_by_id and declaration_id not in dynamic_by_id
        for declaration_id in row_order
    ):
        raise GatewayInputError("Every object-set batch row requires one business outcome")
    field_count = sum(len(pairs) for pairs in stable_by_id.values()) + sum(
        len(pairs) for pairs in dynamic_by_id.values()
    )
    adapter = business_adapter(binding.record.operation)

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate_session = current
        for declaration_id in row_order:
            fields = _parse_object_graph_business_fields(
                candidate_session,
                binding.record.operation,
                stable_by_id.get(declaration_id, []),
                field_value_pairs=dynamic_by_id.get(declaration_id, []),
            )
            candidate_session = candidate_session.with_existing_declaration(
                declaration_id=declaration_id,
                target=ExistingObjectTarget(rows[declaration_id]),
                fields=fields,
            )
        adapter.materialize(candidate_session)
        return candidate_session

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
        event_type="declaration.batch-added",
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
            "batch_receipt": {
                "row_count": len(row_order),
                "field_count": field_count,
                "metadata_scope": "each_exact_bound_object",
                "applied_atomically": True,
            },
        }
    )
    return payload
