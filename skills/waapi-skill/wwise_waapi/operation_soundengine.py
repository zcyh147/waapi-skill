"""Bind exact SoundEngine identities and observe a State or Switch once after execution."""

from __future__ import annotations

import time
from typing import Any, Mapping

from .builders.common import SemanticValidationError
from .builders.schema import validate_semantic_result
from .operation_contracts import OperationContractError, OperationRequest, ReadCall
from .operation_identity import _resolve_identity
from .operation_object_reads import _valid_object_id
from .operation_readbacks import same_identity as _same_identity


def prepare(
    *, api: str, call_args, request: OperationRequest, read: ReadCall, roles, verification, warnings,
) -> dict[str, Any]:
    soundengine_role_specs = {
        "ak.soundengine.postEvent": (("event", "event", "Event"),),
        "ak.soundengine.executeActionOnEvent": (
            ("event", "event", "Event"),
        ),
        "ak.soundengine.seekOnEvent": (("event", "event", "Event"),),
        "ak.soundengine.setState": (
            ("stateGroup", "state_group", "StateGroup"),
            ("state", "state", "State"),
        ),
        "ak.soundengine.setSwitch": (
            ("switchGroup", "switch_group", "SwitchGroup"),
            ("switchState", "switch", "Switch"),
        ),
        "ak.soundengine.postTrigger": (
            ("trigger", "trigger", "Trigger"),
        ),
        "ak.soundengine.setRTPCValue": (
            ("rtpc", "game_parameter", "GameParameter"),
        ),
        "ak.soundengine.resetRTPCValue": (
            ("rtpc", "game_parameter", "GameParameter"),
        ),
        "ak.soundengine.loadBank": (
            ("soundBank", "sound_bank", "SoundBank"),
        ),
        "ak.soundengine.unloadBank": (
            ("soundBank", "sound_bank", "SoundBank"),
        ),
    }
    for argument_name, role_name, expected_type in soundengine_role_specs.get(
        api, ()
    ):
        resolved = _resolve_identity(
            {"kind": "id", "value": call_args.get(argument_name)},
            role=role_name,
            read=read,
        )
        if resolved.row.get("type") != expected_type:
            raise OperationContractError(
                "INVALID_IDENTITY",
                f"SoundEngine {role_name} target must remain {expected_type}.",
                details={
                    "id": resolved.object,
                    "actual_type": resolved.row.get("type"),
                },
            )
        roles[role_name] = resolved
    if api == "ak.soundengine.setGameObjectAuxSendValues":
        aux_rows = call_args.get("auxSendValues")
        if not isinstance(aux_rows, list):
            raise OperationContractError(
                "INVALID_IDENTITY",
                "SoundEngine auxiliary sends must remain one bounded row list.",
            )
        for index, row in enumerate(aux_rows, start=1):
            aux_bus_id = row.get("auxBus") if isinstance(row, Mapping) else None
            role_name = f"aux_bus_{index}"
            resolved = _resolve_identity(
                {"kind": "id", "value": aux_bus_id},
                role=role_name,
                read=read,
            )
            if resolved.row.get("type") != "AuxBus":
                raise OperationContractError(
                    "INVALID_IDENTITY",
                    "SoundEngine auxiliary send target must remain an AuxBus.",
                    details={
                        "id": resolved.object,
                        "actual_type": resolved.row.get("type"),
                    },
                )
            roles[role_name] = resolved
    for group_role, value_role in (
        ("state_group", "state"),
        ("switch_group", "switch"),
    ):
        if group_role not in roles or value_role not in roles:
            continue
        group_path = roles[group_role].row.get("path")
        value_path = roles[value_role].row.get("path")
        if (
            not isinstance(group_path, str)
            or not isinstance(value_path, str)
            or value_path.rsplit("\\", 1)[0] != group_path
        ):
            raise OperationContractError(
                "INVALID_IDENTITY",
                f"SoundEngine {value_role} must remain a direct child of {group_role}.",
                details={
                    "group_id": roles[group_role].object,
                    "value_id": roles[value_role].object,
                },
            )
    if api in {"ak.soundengine.setState", "ak.soundengine.setSwitch"}:
        is_state = api.endswith("setState")
        if request.version != "2021.1" and (is_state or "gameObject" in call_args):
            group_field = "stateGroup" if is_state else "switchGroup"
            verification = {
                "kind": "soundengine-state-effect", "uri": api, "version": request.version,
                "getter_uri": "ak.soundengine.getState" if is_state else "ak.soundengine.getSwitch",
                "getter_args": {group_field: call_args[group_field],
                    **({"gameObject": call_args["gameObject"]} if not is_state else {})},
                "getter_options": {"return": ["id"]},
                "expected_value_id": call_args["state" if is_state else "switchState"],
                "observation_delay_seconds": 0.01,
            }
        else:
            verification["business_observation_boundary"] = (
                "Matching 2021.1 WAAPI state/switch observer remains unresolved; SDK Query APIs exist but are not a Gateway route."
                if request.version == "2021.1" else
                "The setter's omitted transport-game-object scope is not proven equal to the getter's omitted scope."
            )
            warnings.append(verification["business_observation_boundary"])
    return verification


def verify(*, prepared, plan, read_call: ReadCall, readbacks, check, check_result_schema, validate_roles) -> str:
    check_result_schema(plan["uri"], plan["version"])
    roles = validate_roles(prepared, read_call=read_call)
    readbacks.extend(roles.get("readbacks", ()))
    check("Exact bound group and value identities still match the immutable Preview", roles.get("ok") is True, roles)
    if roles.get("ok") is True:
        # The matching getState documentation permits a brief asynchronous
        # update delay. Observe once after a bounded 10ms settling interval;
        # neither the original write nor a mismatching observation is retried.
        time.sleep(plan["observation_delay_seconds"])
        observed = read_call(plan["getter_uri"], plan["getter_args"], plan["getter_options"])
        readbacks.append({"uri": plan["getter_uri"], "args": plan["getter_args"],
            "options": plan["getter_options"], "result": observed})
        try:
            validation = validate_semantic_result(plan["getter_uri"], observed, version=plan["version"])
        except SemanticValidationError as exc:
            check("Independent SoundEngine observation matches its reflected result contract", False, exc.as_dict())
        else:
            check("Independent SoundEngine observation matches its reflected result contract", True, validation.as_dict())
        value = observed.get("return") if isinstance(observed, Mapping) else None
        actual_id = value.get("id") if isinstance(value, Mapping) else None
        check("Independent runtime group value matches the requested State or Switch identity",
            _valid_object_id(actual_id) and _same_identity(actual_id, plan["expected_value_id"]),
            {"expected_value_id": plan["expected_value_id"], "actual_value_id": actual_id,
                "scope": plan["getter_args"]})
    return "independent_soundengine_state_observation"
