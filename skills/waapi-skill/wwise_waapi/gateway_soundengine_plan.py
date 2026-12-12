"""Resolve and bind SoundEngine game objects, listeners and playing handles."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .dispatcher import WwiseDispatcher
from .gateway_business_context import _runtime_game_object_context_from_live
from .gateway_draft_binding import _open_business_binding
from .gateway_errors import GatewayInputError
from .gateway_plan_update import apply_plan_update, load_plan_session
from .gateway_transport import GatewayConnection
from .runtime_game_object_handles import RuntimeGameObjectHandleStore
from .runtime_playing_handles import RuntimePlayingHandleStore
from .soundengine_business_contracts import soundengine_control_business_contract_data


def dispatch_business_soundengine_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one complete SoundEngine outcome without native request fields."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if (
        adapter.family != "soundengine-control-business"
        or not adapter.accepts_update_command(args.command)
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    load_plan_session(binding, scope="SoundEngine")
    contract = soundengine_control_business_contract_data(
        binding.record.operation,
        detected_version,
    )
    field_types = contract["declaration"]["field_types"]
    supplied = {
        "monitor_message": args.monitor_message,
        "game_object_name": args.game_object_name,
        "all_game_objects": args.all_game_objects,
        "game_object_handle": args.game_object_handle,
        "event_handle": args.event_handle,
        "action": args.action,
        "playing_handle": args.playing_handle,
        "fade_duration_ms": args.fade_duration_ms,
        "fade_curve": args.fade_curve,
        "position_ms": args.position_ms,
        "position_percent": args.position_percent,
        "nearest_marker": args.nearest_marker,
        "state_group_handle": args.state_group_handle,
        "state_handle": args.state_handle,
        "switch_group_handle": args.switch_group_handle,
        "switch_handle": args.switch_handle,
        "trigger_handle": args.trigger_handle,
        "game_parameter_handle": args.game_parameter_handle,
        "value": args.value,
        "global_scope": args.global_scope,
        "sound_bank_handle": args.sound_bank_handle,
        "emitter_handle": args.emitter_handle,
        "obstruction_percent": args.obstruction_percent,
        "occlusion_percent": args.occlusion_percent,
        "attenuation_scale_percent": args.attenuation_scale_percent,
        "volume_db": args.volume_db,
        "volume_percent": args.volume_percent,
        "all_listeners": args.all_listeners,
        "clear_listeners": args.clear_listeners,
        "multi_position_mode": args.multi_position_mode,
        "clear_positions": args.clear_positions,
        "spatialization": args.spatialization,
        "channel_layout": args.channel_layout,
        "channel_layout_kind": args.channel_layout_kind,
        "channel_speakers": args.channel_speaker,
        "channel_count": args.channel_count,
        "speaker_offsets_db": args.speaker_offset_db,
        "channel_offsets_db": args.channel_offset_db,
        "aux_sends": args.aux_send,
        "aux_sends_all_listeners": args.aux_send_all_listeners,
        "clear_aux_sends": args.clear_aux_sends,
    }
    if args.listener_handle is not None:
        if "listener_handles" in field_types:
            supplied["listener_handles"] = args.listener_handle
        else:
            supplied["listener_handle"] = (
                args.listener_handle[0]
                if len(args.listener_handle) == 1
                else args.listener_handle
            )
    if args.position_frame is not None:
        if "position_frames" in field_types:
            supplied["position_frames"] = args.position_frame
        else:
            supplied["position_frame"] = (
                args.position_frame[0]
                if len(args.position_frame) == 1
                else args.position_frame
            )
    plan = {
        name: value
        for name, value in supplied.items()
        if value is not None and name in field_types
    }
    undisclosed = [
        name
        for name, value in supplied.items()
        if value is not None and name not in field_types
    ]
    if undisclosed:
        raise GatewayInputError(
            "SoundEngine fields are not disclosed for this operation: "
            + ", ".join(sorted(undisclosed))
        )

    game_object_record = None
    if "game_object_handle" in plan:
        game_object_record = RuntimeGameObjectHandleStore(binding.state_dir).resolve(
            plan["game_object_handle"],
            context=_runtime_game_object_context_from_live(
                endpoint=common["endpoint"],
                project=binding.project,
                detected_version=detected_version,
                live_info=live_info,
            ),
        )
    playing_record = None
    if "playing_handle" in plan:
        playing_record = RuntimePlayingHandleStore(binding.state_dir).resolve(
            plan["playing_handle"],
            context=_runtime_game_object_context_from_live(
                endpoint=common["endpoint"],
                project=binding.project,
                detected_version=detected_version,
                live_info=live_info,
            ),
        )
    runtime_context = _runtime_game_object_context_from_live(
        endpoint=common["endpoint"],
        project=binding.project,
        detected_version=detected_version,
        live_info=live_info,
    )
    runtime_game_object_records = {}
    runtime_handle_values: list[str] = []
    for field in ("emitter_handle", "listener_handle"):
        value = plan.get(field)
        if isinstance(value, str):
            runtime_handle_values.append(value)
    listener_handles = plan.get("listener_handles")
    if isinstance(listener_handles, list):
        runtime_handle_values.extend(listener_handles)
    aux_sends = plan.get("aux_sends")
    if isinstance(aux_sends, list):
        runtime_handle_values.extend(
            row[0]
            for row in aux_sends
            if isinstance(row, list) and len(row) == 3 and isinstance(row[0], str)
        )
    for handle in dict.fromkeys(runtime_handle_values):
        record = RuntimeGameObjectHandleStore(binding.state_dir).resolve(
            handle,
            context=runtime_context,
        )
        runtime_game_object_records[handle] = record.as_dict()

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings(
            {
                "soundengine_plan": plan,
                **(
                    {"runtime_game_object_binding": game_object_record.as_dict()}
                    if game_object_record is not None
                    else {}
                ),
                **(
                    {"runtime_playing_binding": playing_record.as_dict()}
                    if playing_record is not None
                    else {}
                ),
                **(
                    {"runtime_game_object_bindings": runtime_game_object_records}
                    if runtime_game_object_records
                    else {}
                ),
            }
        )
        adapter.materialize(candidate)
        return candidate

    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )
