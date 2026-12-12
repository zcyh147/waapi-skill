"""Copy-ready runtime actions for the current business Draft."""

from __future__ import annotations

from typing import Any, Mapping

from .gateway_copy import operation_draft_prefix_copy_binding
from .gateway_draft_continuation import DraftContinuation
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS


def soundengine_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_soundengine_plan_prefix = context.prefix("draft-declare-soundengine-plan")
    forbidden_inputs = context.forbidden_inputs
    object_bind_prefix = context.prefix("draft-bind-object")
    record = context.record
    role_object_binding = context.role_object_binding
    session = context.session
    roles = business_contract["binding"].get(
        "required_roles",
        business_contract["binding"]["roles"],
    )
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_soundengine_outcome",
            "gateway": (
                "business_outcome_to_exact_native_request_preview_and_lifecycle"
            ),
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "native_soundengine_id",
            "native_overload_branch",
            "native_array",
            "wire_type",
            "complete_request",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is not None and adapter.is_complete(session):
        return {
            **shared,
            "required_next_phase": "check_complete_soundengine_plan",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    bound_roles = (
        set()
        if session is None
        else {
            row.get("role")
            for row in session.handles.as_dict()["objects"]
            if isinstance(row, Mapping) and isinstance(row.get("role"), str)
        }
    )
    next_role = next((role for role in roles if role not in bound_roles), None)
    if next_role is not None:
        role_binding = role_object_binding(next_role)
        exact_type = {
            "event": "Event",
            "state_group": "StateGroup",
            "state": "State",
            "switch_group": "SwitchGroup",
            "switch": "Switch",
            "trigger": "Trigger",
            "game_parameter": "GameParameter",
            "sound_bank": "SoundBank",
            "aux_bus": "AuxBus",
        }.get(next_role)
        if exact_type is not None:
            exact_name = operation_draft_prefix_copy_binding(
                [
                    *object_bind_prefix,
                    "--role",
                    next_role,
                    "--exact-type-name",
                    exact_type,
                ]
            )
            exact_name["append"] = [
                f"<exact-{next_role.replace('_', '-')}-name>"
            ]
            role_binding = {
                **role_binding,
                "by_exact_name": exact_name,
                "direct_query_before_binding": "forbidden",
                "selection_rule": (
                    "user_supplied_exact_name_uses_by_exact_name; "
                    "user_supplied_complete_path_uses_by_path_segments; "
                    "user_selected_guid_uses_by_id"
                ),
                "name_rule": (
                    f"the_gateway_fixes_type_{exact_type}_and_requires_one_"
                    "unique_exact_name_match"
                ),
            }
        return {
            **shared,
            "required_next_phase": "bind_next_soundengine_role",
            "object_binding": role_binding,
        }
    declaration = {
        **operation_draft_prefix_copy_binding(
            declare_soundengine_plan_prefix,
            append_action=(
                "copy_verbatim_then_append_one_complete_soundengine_plan"
            ),
        ),
        "append_fields": business_contract["declaration"],
        "append": {
            "ak.soundengine.postMsgMonitor": [
                "--monitor-message <exact-bounded-message>"
            ],
            "ak.soundengine.registerGameObj": [
                "--game-object-name <exact-runtime-game-object-name>"
            ],
            "ak.soundengine.unregisterGameObj": [
                "<exactly-one-of --game-object-handle <gateway-runtime-game-object-handle> | --all-game-objects>"
            ],
            "ak.soundengine.postEvent": [
                "--event-handle <bound-event-handle>",
                *(
                    ["--game-object-handle <gateway-runtime-game-object-handle>"]
                    if record.version in {"2021.1", "2022.1", "2023.1"}
                    else [
                        "[--game-object-handle <gateway-runtime-game-object-handle>]"
                    ]
                ),
            ],
            "ak.soundengine.stopPlayingID": [
                "--playing-handle <gateway-runtime-playing-handle>",
                "[--fade-duration-ms <nonnegative-whole-milliseconds>]",
                "[--fade-curve <Log3|Sine|Log1|InvSCurve|Linear|SCurve|Exp1|SineRecip|Exp3>]",
            ],
            "ak.soundengine.executeActionOnEvent": [
                "--event-handle <bound-event-handle>",
                "--action <Stop|Pause|Resume|Break|ReleaseEnvelope>",
                "[--game-object-handle <gateway-runtime-game-object-handle>]",
                "[--fade-duration-ms <nonnegative-whole-milliseconds>]",
                "[--fade-curve <Log3|Sine|Log1|InvSCurve|Linear|SCurve|Exp1|SineRecip|Exp3>]",
            ],
            "ak.soundengine.stopAll": [
                "[--game-object-handle <gateway-runtime-game-object-handle>]",
            ],
            "ak.soundengine.seekOnEvent": [
                "--event-handle <bound-event-handle>",
                "<exactly-one-of --position-ms <whole-ms> | --position-percent <0..100>>",
                "[--playing-handle <gateway-runtime-playing-handle> | --game-object-handle <gateway-runtime-game-object-handle>]",
                "[--nearest-marker]",
            ],
            "ak.soundengine.setState": [
                "--state-group-handle <bound-state-group-handle>",
                "--state-handle <bound-direct-child-state-handle>",
            ],
            "ak.soundengine.setSwitch": [
                "--switch-group-handle <bound-switch-group-handle>",
                "--switch-handle <bound-direct-child-switch-handle>",
                *(
                    ["--game-object-handle <gateway-runtime-game-object-handle>"]
                    if record.version in {"2021.1", "2022.1"}
                    else ["[--game-object-handle <gateway-runtime-game-object-handle>]"]
                ),
            ],
            "ak.soundengine.postTrigger": [
                "--trigger-handle <bound-trigger-handle>",
                *(
                    ["--game-object-handle <gateway-runtime-game-object-handle>"]
                    if record.version in {"2021.1", "2022.1"}
                    else ["[--game-object-handle <gateway-runtime-game-object-handle>]"]
                ),
            ],
            "ak.soundengine.setRTPCValue": [
                "--game-parameter-handle <bound-game-parameter-handle>",
                "--value <finite-business-value>",
                "<exactly-one-of --game-object-handle <gateway-runtime-game-object-handle> | --global-scope>" if record.version in {"2021.1", "2022.1"} else "[--game-object-handle <gateway-runtime-game-object-handle> | --global-scope] (omission uses the transport game object)",
            ],
            "ak.soundengine.resetRTPCValue": [
                "--game-parameter-handle <bound-game-parameter-handle>",
                "<exactly-one-of --game-object-handle <gateway-runtime-game-object-handle> | --global-scope>" if record.version in {"2021.1", "2022.1"} else "[--game-object-handle <gateway-runtime-game-object-handle> | --global-scope] (omission uses the transport game object)",
            ],
            "ak.soundengine.loadBank": [
                "--sound-bank-handle <bound-sound-bank-handle>",
            ],
            "ak.soundengine.unloadBank": [
                "--sound-bank-handle <bound-sound-bank-handle>",
            ],
            "ak.soundengine.setDefaultListeners": [
                "<exactly-one-of --listener-handle <gateway-runtime-game-object-handle> [repeat] | --clear-listeners>",
            ],
            "ak.soundengine.setListeners": [
                "--emitter-handle <gateway-runtime-game-object-handle>",
                "<exactly-one-of --listener-handle <gateway-runtime-game-object-handle> [repeat] | --clear-listeners>",
            ],
            "ak.soundengine.setPosition": [
                "--game-object-handle <gateway-runtime-game-object-handle>",
                "--position-frame <x> <y> <z> <front-x> <front-y> <front-z> <top-x> <top-y> <top-z>",
            ],
            "ak.soundengine.setMultiplePositions": [
                "--game-object-handle <gateway-runtime-game-object-handle>",
                "--multi-position-mode <SingleSource|MultiSources|MultiDirections>",
                "<exactly-one-of --position-frame <x> <y> <z> <front-x> <front-y> <front-z> <top-x> <top-y> <top-z> [repeat for each frame] | --clear-positions>",
            ],
            "ak.soundengine.setObjectObstructionAndOcclusion": [
                "--emitter-handle <gateway-runtime-game-object-handle>",
                "--listener-handle <gateway-runtime-game-object-handle>",
                "--obstruction-percent <0..100>",
                "--occlusion-percent <0..100>",
            ],
            "ak.soundengine.setScalingFactor": [
                "--game-object-handle <gateway-runtime-game-object-handle>",
                "--attenuation-scale-percent <positive-percentage>",
            ],
            "ak.soundengine.setGameObjectOutputBusVolume": [
                "--emitter-handle <gateway-runtime-game-object-handle>",
                "<exactly-one-of --listener-handle <gateway-runtime-game-object-handle> | --all-listeners>",
                "<exactly-one-of --volume-db <finite-decibels-within-append-fields-maximum> | --volume-percent <0..1600; zero is silence>>",
            ],
            "ak.soundengine.setListenerSpatialization": [
                "--listener-handle <gateway-runtime-game-object-handle>",
                "--spatialization <enabled|disabled>",
                "<exactly-one-of --channel-layout <1.0|1.1|2.0|2.1|3.0|3.1|4.0|4.1|5.0|5.1|6.0|6.1|7.0|7.1> | --channel-layout-kind Standard --channel-speaker <Wwise-speaker-name> [repeat] | --channel-layout-kind <Anonymous|Ambisonic> --channel-count <channels> | --channel-layout-kind Objects>",
                "[--speaker-offset-db <standard-speaker-name> <decibels>] [repeat per changed standard speaker]",
                "[--channel-offset-db <one-based-channel-index> <decibels>] [repeat per changed Anonymous or Ambisonic channel]",
            ],
            "ak.soundengine.setGameObjectAuxSendValues": [
                "--emitter-handle <gateway-runtime-game-object-handle>",
                "<one-or-both --aux-send <listener-game-object-handle> <bound-aux-bus-handle> <0..1600-percent> | --aux-send-all-listeners <bound-aux-bus-handle> <0..1600-percent> [combined 1..4 rows]; or --clear-aux-sends>",
            ],
        }[record.operation],
        "submit_once": True,
        "native_request_input": "forbidden",
    }
    if record.operation == "ak.soundengine.setGameObjectAuxSendValues":
        declaration["optional_aux_bus_binding"] = {
            **role_object_binding("aux_bus"),
            "repeat": "bind once for each distinct Aux Bus, maximum four",
            "skip_only_when": "--clear-aux-sends is the complete user intent",
        }
    return {
        **shared,
        "required_next_phase": "declare_complete_soundengine_plan",
        "declaration": declaration,
    }


def runtime_control_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_runtime_control_plan_prefix = context.prefix("draft-declare-runtime-control-plan")
    forbidden_inputs = context.forbidden_inputs
    record = context.record
    role_object_binding = context.role_object_binding
    session = context.session
    roles = business_contract["binding"]["roles"]
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": {
            "agent": "natural_language_to_closed_runtime_control_outcome",
            "gateway": (
                "business_outcome_to_exact_native_request_preview_and_lifecycle"
            ),
        },
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "native_cursor_enum",
            "native_runtime_handle",
            "complete_request",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is not None and adapter.is_complete(session):
        return {
            **shared,
            "required_next_phase": "check_complete_runtime_control_plan",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    bound_roles = (
        set()
        if session is None
        else {
            row.get("role")
            for row in session.handles.as_dict()["objects"]
            if isinstance(row, Mapping) and isinstance(row.get("role"), str)
        }
    )
    next_role = next((role for role in roles if role not in bound_roles), None)
    if next_role is not None:
        return {
            **shared,
            "required_next_phase": "bind_next_runtime_control_role",
            "object_binding": role_object_binding(next_role),
        }
    append_by_operation = {
        "ak.wwise.core.profiler.moveCursor": [
            "--cursor-move first-frame|last-frame|next-frame|previous-frame"
        ],
        "ak.wwise.core.profiler.setCursorTime": [
            "--cursor-target-ms <signed-integer-milliseconds>"
        ],
        "ak.wwise.core.profiler.enableProfilerData": [
            "--capture-data <disclosed-version-data-set> enable|disable (repeat, preserving rows and order) OR --capture-data-empty"
        ],
        "ak.wwise.core.log.addItem": [
            "--message <exact-bounded-message>",
            "[--log-channel <disclosed-log-view>]",
            "[--severity message|warning|error|fatal]",
        ],
        "ak.wwise.core.log.clear": [
            "--log-channel <disclosed-log-view>"
        ],
        "ak.wwise.core.remote.connect": [
            "--remote-host <exact-host-or-prof-capture>",
            "[--application-name <exact-application-name>]",
            "[--command-port <1..65535>]",
            *(
                ["[--notification-port <1..65535>] (Wwise 2021.1 only)"]
                if record.version == "2021.1"
                else []
            ),
        ],
        "ak.wwise.core.transport.create": [
            "--target-handle <bound-target-handle>",
            "[--game-object-id <unsigned-64-bit-id>]",
        ],
        "ak.wwise.core.transport.destroy": [
            "--transport-handle <gateway-transport-session-handle>"
        ],
        "ak.wwise.core.transport.executeAction": [
            "--audition-action play|stop|pause|toggle-play-stop|play-directly",
            "--transport-scope one-transport|all-active",
            "[--transport-handle <gateway-transport-session-handle>]",
        ],
        "ak.wwise.core.transport.prepare": [
            "--target-handle <bound-target-handle>"
        ],
        "ak.wwise.core.transport.useOriginals": [
            "--audition-media originals|converted"
        ],
        "ak.wwise.core.profiler.registerMeter": [
            "--meter-object-handle <bound-meter-object-handle>"
        ],
        "ak.wwise.core.profiler.unregisterMeter": [
            "--meter-object-handle <bound-meter-object-handle>"
        ],
        "ak.wwise.core.profiler.saveCapture": [
            "--capture-output-directory <exact-authorized-absolute-directory>",
            "--capture-name <host-valid-capture-name>",
        ],
    }
    declaration = {
        **operation_draft_prefix_copy_binding(
            declare_runtime_control_plan_prefix,
            append_action=(
                "copy_verbatim_then_append_one_complete_runtime_control_plan"
            ),
        ),
        "append_fields": business_contract["declaration"],
        "append": append_by_operation[record.operation],
        "submit_once": True,
        "native_request_input": "forbidden",
    }
    return {
        **shared,
        "required_next_phase": "declare_complete_runtime_control_plan",
        "declaration": declaration,
    }
