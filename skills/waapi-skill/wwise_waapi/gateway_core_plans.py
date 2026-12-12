"""Declare Core object changes and project settings against their live bindings."""

from __future__ import annotations

import argparse
import math
from typing import Any, Mapping

from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .core_business_contracts import core_business_contract_data
from .dispatcher import WwiseDispatcher
from .gateway_draft_binding import _open_business_binding
from .gateway_draft_values import _parse_business_value
from .gateway_errors import GatewayInputError
from .gateway_plan_update import apply_plan_update, load_plan_session
from .gateway_transport import GatewayConnection
from .project_setting_business_contracts import project_setting_business_contract_data
from .transaction_runtime import build_project_guard
from .transactions import TransactionStore


def dispatch_business_core_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one complete Core business plan without native request fields."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "core-project-object" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    session = load_plan_session(binding, scope="Core plan")
    contract = core_business_contract_data(
        binding.record.operation,
        detected_version,
    )
    field_types = contract["declaration"]["field_types"]
    plan: dict[str, Any] = {}

    def put_scalar(name: str, value: Any, *, accepted: set[str]) -> None:
        value_type = field_types.get(name)
        if value_type not in accepted:
            raise GatewayInputError(
                f"Core business field {name!r} is unavailable through this input form"
            )
        if name in plan:
            raise GatewayInputError(f"Core business field {name!r} was supplied twice")
        plan[name] = value

    def append_item(name: str, value: Any, *, accepted: set[str]) -> None:
        value_type = field_types.get(name)
        if value_type not in accepted:
            raise GatewayInputError(
                f"Core business collection {name!r} is unavailable through this input form"
            )
        current = plan.setdefault(name, [])
        if not isinstance(current, list):  # pragma: no cover - local invariant
            raise GatewayInputError(f"Core business field {name!r} has conflicting forms")
        current.append(value)

    for name, handle in args.role:
        value_type = field_types.get(name)
        if value_type == "bound_object_handle":
            put_scalar(name, handle, accepted={value_type})
        elif value_type == "bound_object_handle_list":
            append_item(name, handle, accepted={value_type})
        else:
            raise GatewayInputError(
                f"Core business role {name!r} is not disclosed for this operation"
            )
    for name, handle in args.type:
        put_scalar(name, handle, accepted={"bound_type_handle"})
    for name, handle in args.field:
        value_type = field_types.get(name)
        if value_type == "bound_field_handle":
            put_scalar(name, handle, accepted={value_type})
        elif value_type == "bound_field_handle_list":
            append_item(name, handle, accepted={value_type})
        else:
            raise GatewayInputError(
                f"Core business field role {name!r} is not disclosed for this operation"
            )
    for name in args.empty:
        if "empty" not in contract["declaration"]["input_forms"].get(name, {}):
            raise GatewayInputError(f"Core business collection {name!r} does not admit an empty replacement")
        if name in plan:
            raise GatewayInputError(f"Core business field {name!r} has conflicting or repeated forms")
        plan[name] = []
    for name, raw in args.value:
        value_type = field_types.get(name)
        if value_type == "boolean":
            value = _parse_business_value("boolean", raw, field=name)
        elif value_type in {"finite_number_lte_zero", "finite_number_gte_zero"}:
            value = _parse_business_value("number", raw, field=name)
        elif value_type in {"nonnegative_integer", "integer_clamped_to_assignment_count"}:
            value = _parse_business_value("integer", raw, field=name)
        elif value_type in {
            "attenuation_curve_kind",
            "attenuation_curve_source",
            "paste_list_mode",
            "platform_name",
            "wwise_object_name",
            "exact_user_io_root",
            "latest_project_history_scope",
            "owned_history_expectation_receipt",
        }:
            value = raw
        else:
            raise GatewayInputError(
                f"Core business value {name!r} is not disclosed for this operation"
            )
        put_scalar(name, value, accepted={str(value_type)})
    for name, raw in args.item:
        append_item(
            name,
            raw,
            accepted={"platform_name_list", "language_name_list"},
        )
    if args.curve_point or field_types.get("points") == "attenuation_curve_points":
        if field_types.get("points") != "attenuation_curve_points":
            raise GatewayInputError("Curve points are unavailable for this Core operation")
        points: list[dict[str, Any]] = []
        for index, (raw_x, raw_y, shape) in enumerate(args.curve_point):
            try:
                x = float(raw_x)
                y = float(raw_y)
            except ValueError as exc:
                raise GatewayInputError(
                    f"Curve point {index} requires finite numeric X and Y values"
                ) from exc
            if not math.isfinite(x) or not math.isfinite(y):
                raise GatewayInputError(
                    f"Curve point {index} requires finite numeric X and Y values"
                )
            points.append({"x": x, "y": y, "shape": shape})
        plan["points"] = points
    if args.blend_edge:
        if field_types.get("edges") != "blend_assignment_edges":
            raise GatewayInputError("Blend edges are unavailable for this Core operation")
        edges: list[dict[str, Any]] = []
        for index, (raw_edge, mode, raw_fade, shape) in enumerate(args.blend_edge):
            try:
                edge_position = float(raw_edge)
                fade_position = None if raw_fade == "none" else float(raw_fade)
            except ValueError as exc:
                raise GatewayInputError(
                    f"Blend edge {index} requires finite numeric positions"
                ) from exc
            if not math.isfinite(edge_position) or (
                fade_position is not None and not math.isfinite(fade_position)
            ):
                raise GatewayInputError(
                    f"Blend edge {index} requires finite numeric positions"
                )
            edge = {
                "edge_position": edge_position,
                "fade_mode": mode,
                "shape": shape,
            }
            if fade_position is not None:
                edge["fade_position"] = fade_position
            edges.append(edge)
        plan["edges"] = edges

    from wwise_waapi.edit_history_contracts import HISTORY_VERSIONS
    if binding.record.operation in HISTORY_VERSIONS:
        from wwise_waapi.edit_history_business import capture_history_binding, history_draft_reference
        if set(plan) not in ({"history_scope"}, {"history_scope", "expectation_receipt"}) or plan["history_scope"] != "latest_project_history":
            raise GatewayInputError("History requires explicit latest_project_history scope and an optional owned expectation receipt")
        current_guard = build_project_guard(endpoint=common["endpoint"], version=detected_version,
            live_info=live_info, project=binding.project)
        try:
            history = capture_history_binding(binding.record.operation, TransactionStore(binding.state_dir),
                plan.pop("expectation_receipt", None), current_guard=current_guard)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
        plan["history_binding"] = history_draft_reference(history, store=TransactionStore(binding.state_dir), context=session.context)

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings({"core_plan": plan})
        adapter.materialize(candidate, history_state_dir=binding.state_dir)
        return candidate

    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )


def dispatch_business_project_setting_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one complete project-setting plan without native request fields."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "project-setting-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    load_plan_session(binding, scope="project-setting")
    contract = project_setting_business_contract_data(
        binding.record.operation,
        detected_version,
    )
    field_types = contract["declaration"]["field_types"]
    plan: dict[str, Any] = {}
    supplied = {
        "sound_handle": args.sound_handle,
        "source_handle": args.source_handle,
        "game_parameter_handle": args.game_parameter_handle,
        "minimum": args.minimum,
        "maximum": args.maximum,
        "curve_update_outcome": args.curve_update_outcome,
        "platform_name": args.platform_name,
    }
    for name, raw in supplied.items():
        if raw is None:
            continue
        value_type = field_types.get(name)
        if value_type in {
            "bound_sound_handle",
            "bound_audio_file_source_handle",
            "bound_sound_source_handle",
            "bound_game_parameter_handle",
        }:
            value: Any = raw
        elif value_type == "finite_number":
            try:
                value = float(raw)
            except ValueError as exc:
                raise GatewayInputError(
                    f"Project-setting field {name!r} requires one finite number"
                ) from exc
            if not math.isfinite(value):
                raise GatewayInputError(
                    f"Project-setting field {name!r} requires one finite number"
                )
        elif value_type in {"platform_name", "range_curve_update_outcome"}:
            value = raw
        else:
            raise GatewayInputError(
                f"Project-setting field {name!r} is not disclosed for this operation"
            )
        plan[name] = value

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings({"project_setting_plan": plan})
        adapter.materialize(candidate)
        return candidate

    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )
