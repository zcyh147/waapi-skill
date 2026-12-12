"""Prepare atomic field declaration edits for the current Draft revision."""

from __future__ import annotations

import math
from typing import Any

from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import ExistingObjectTarget
from .gateway_draft_values import (
    _new_control_input_business_value,
    _parse_bound_field_business_value,
)
from .gateway_errors import GatewayInputError


def field_change_update(adapter, args, inspected, session):
    bound_field = session.handles.bound_field(args.field_handle)
    fields: dict[str, Any] = {"field_handle": args.field_handle}
    if args.new_control_input_kind is not None:
        if inspected.operation != "object.set":
            raise GatewayInputError("New owned ControlInput replacement uses the disclosed object.set Business Draft")
        fields = {"field_values": {args.field_handle: {"new_control_input_business":
            _new_control_input_business_value(args, session)}}}
    elif args.new_control_input_name is not None or args.new_control_input_notes is not None or args.new_control_input_field_value:
        raise GatewayInputError("New Control Input fields require --new-control-input-kind")
    elif inspected.operation == "object.set":
        raise GatewayInputError("The graph field-change outcome requires one new owned ControlInput")
    elif args.business_value is not None:
        fields["business_value"] = _parse_bound_field_business_value(
            bound_field,
            args.business_value,
            field="business_value",
            session=session,
        )
    elif args.target_handle is not None:
        fields["reference_outcome"] = args.target_handle
    elif args.clear_reference:
        fields["reference_outcome"] = "clear"
    elif args.link_state is not None:
        fields["link_state"] = args.link_state
    else:  # pragma: no cover - argparse requires one outcome
        raise GatewayInputError("Field change requires one business outcome")

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        candidate = current.with_existing_declaration(
            declaration_id="change",
            target=ExistingObjectTarget(args.object_handle),
            fields=fields,
        )
        adapter.materialize(candidate)
        return candidate

    event_type = "declaration.added"
    return update, event_type


def rtpc_update(adapter, args, inspected, session):
    points: list[dict[str, Any]] = []
    for index, (raw_x, raw_y, shape) in enumerate(args.point):
        try:
            x = float(raw_x)
            y = float(raw_y)
        except ValueError as exc:
            raise GatewayInputError(
                f"RTPC point {index} requires finite numeric X and Y values"
            ) from exc
        if not math.isfinite(x) or not math.isfinite(y):
            raise GatewayInputError(
                f"RTPC point {index} requires finite numeric X and Y values"
            )
        points.append(
            {
                "x": int(x) if x.is_integer() else x,
                "y": int(y) if y.is_integer() else y,
                "shape": shape,
            }
        )
    input_fields = {"control_input_handle": args.control_input_handle}
    if args.new_control_input_kind is not None:
        input_fields = {"new_control_input": _new_control_input_business_value(args, session)}
    elif (args.new_control_input_name is not None or args.new_control_input_notes is not None
          or args.new_control_input_field_value):
        raise GatewayInputError("New Control Input fields require --new-control-input-kind")
    fields = {
        **input_fields,
        "curve_points": points,
        "field_handle": args.field_handle,
        **({} if args.mode is None else {"mode": args.mode}),
        **({} if args.notes is None else {"notes": args.notes}),
    }

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        if inspected.operation == "object.set":
            if args.declaration_id is None:
                raise GatewayInputError("Graph RTPC declarations require --declaration-id")
            candidate = current.with_rtpc_declaration(declaration_id=args.declaration_id,
                owner_handle=args.object_handle, fields=fields)
        else:
            if args.declaration_id is not None:
                raise GatewayInputError("--declaration-id belongs to graph RTPC declarations")
            candidate = current.with_existing_declaration(
                declaration_id="rtpc", target=ExistingObjectTarget(args.object_handle), fields=fields)
        adapter.materialize(candidate)
        return candidate

    event_type = "declaration.added"
    return update, event_type
