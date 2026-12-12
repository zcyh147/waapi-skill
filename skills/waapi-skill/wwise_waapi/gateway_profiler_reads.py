"""Compile capture positions and resolve profiler identities before bounded reads."""

from __future__ import annotations

import argparse
import re
from typing import Any, Mapping

from . import gateway_dispatch
from .builders.schema import (
    validate_resolved_semantic_result,
    validate_semantic_payload,
    validate_semantic_result,
)
from .builders.stable_reads import (
    MAX_BUS_PIPELINE_IDS,
    STABLE_READ_RESULT_LIMIT_BYTES,
    build_profiler_game_objects_request,
    build_profiler_voice_contributions_request,
    normalize_profiler_game_objects_result,
    normalize_profiler_time,
    normalize_profiler_voice_contributions_result,
)
from .dispatcher import WwiseDispatcher
from .gateway_config import (
    resolve_catalog_versions,
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_identity import _canonical_guid
from .gateway_reads import current_project
from .gateway_response import dispatch_call_summary
from .gateway_transport import GatewayConnection
from .runtime_inspection_business import (
    RuntimeInspectionBusinessError,
    profiler_pipeline_id_from_handle,
)
from .runtime_inspection_business_contracts import PROFILER_GET_CURSOR_TIME_URI


PROFILER_PIPELINE_IDENTITY_RETURN_FIELDS = (
    "pipelineID",
    "gameObjectID",
    "objectGUID",
    "objectName",
    "gameObjectName",
)


MAX_PROFILER_PIPELINE_IDENTITY_ROWS = 4096


def preflight_stable_read_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Compile profiler capture and object intent before opening WAAPI."""

    (version,) = resolve_catalog_versions(args, env=env)
    capture = getattr(args, "capture", None)
    capture_ms = getattr(args, "capture_ms", None)
    args.time = (
        "capture"
        if capture == "latest"
        else "user"
        if capture == "user-cursor"
        else capture_ms
    )
    if args.command == "profiler-game-objects":
        build_profiler_game_objects_request(
            version=version,
            time=args.time,
        )
        return
    from wwise_waapi.runtime_inspection_observations import RuntimeInspectionObservationStore, resolve_pipeline, validate_pipeline_handle
    args.profiler_pipeline_bindings = {}
    def resolve_handle(value, kind):
        try:
            validate_pipeline_handle(value)
            binding = resolve_pipeline(RuntimeInspectionObservationStore(resolve_transaction_state_directory(args, env=env)),
                value, kind=kind, configuration=selected_connection_binding(env))
            args.profiler_pipeline_bindings[value] = binding
            return profiler_pipeline_id_from_handle(value, kind=kind, binding=binding)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    if args.voice_instance_handle is not None:
        try:
            args.voice_pipeline_id = resolve_handle(args.voice_instance_handle, "voice")
        except RuntimeInspectionBusinessError as exc:
            raise GatewayInputError(str(exc)) from exc
        if args.game_object_id is not None:
            raise GatewayInputError(
                "--game-object-id is only used with --voice-object-id; a voice "
                "instance handle is already exact"
            )
    elif not _canonical_guid(args.voice_object_id):
        raise GatewayInputError(
            "profiler-voice-contributions --voice-object-id must be a canonical GUID"
        )
    bus_object_ids = tuple(args.bus_object_id)
    bus_instance_handles = tuple(args.bus_instance_handle)
    if args.bus_path is not None and (bus_object_ids or bus_instance_handles):
        raise GatewayInputError("--bus-path conflicts with explicit Bus object identities or instance handles")
    if bus_object_ids and bus_instance_handles:
        raise GatewayInputError(
            "profiler-voice-contributions accepts either Bus object identities or "
            "Gateway Bus instance handles, not both"
        )
    if max(len(bus_object_ids), len(bus_instance_handles)) > MAX_BUS_PIPELINE_IDS:
        raise GatewayInputError(
            "profiler-voice-contributions accepts at most "
            f"{MAX_BUS_PIPELINE_IDS} ordered Bus identities"
        )
    if (
        any(not _canonical_guid(value) for value in bus_object_ids)
        or len({value.casefold() for value in bus_object_ids}) != len(bus_object_ids)
    ):
        raise GatewayInputError(
            "profiler-voice-contributions --bus-object-id values must be unique "
            "canonical GUIDs"
        )
    if bus_instance_handles:
        try:
            args.bus_pipeline_id = [
                resolve_handle(value, "bus")
                for value in bus_instance_handles
            ]
        except RuntimeInspectionBusinessError as exc:
            raise GatewayInputError(str(exc)) from exc
        if len(set(args.bus_pipeline_id)) != len(args.bus_pipeline_id):
            raise GatewayInputError(
                "profiler-voice-contributions Bus instance handles must be unique"
            )
    if args.game_object_id is not None:
        minimum_game_object_id = -(1 << 63) if version in {"2024.1", "2025.1"} else 0
        if re.fullmatch(r"-?[0-9]+", args.game_object_id) is None:
            raise GatewayInputError(
                "profiler-voice-contributions --game-object-id must be an integer "
                f"in [{minimum_game_object_id}, {(1 << 64) - 1}] for Wwise {version}"
            )
        game_object_id = int(args.game_object_id)
        if not minimum_game_object_id <= game_object_id <= (1 << 64) - 1:
            raise GatewayInputError(
                "profiler-voice-contributions --game-object-id must be an integer "
                f"in [{minimum_game_object_id}, {(1 << 64) - 1}] for Wwise {version}"
            )
        args.game_object_id = game_object_id
    # Validate the shared capture value now; pipeline IDs are derived from the
    # bounded getVoices/getBusses reads after connection.
    args.time = normalize_profiler_time(args.time)


def resolve_profiler_voice_path(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    env: Mapping[str, str],
    live_info: Mapping[str, Any],
) -> tuple[int, tuple[int, ...]] | dict[str, Any]:
    """Resolve semantic voice/Bus identities to one live pipeline path."""

    if isinstance(args.time, str):
        choice = args.time
        cursor = gateway_dispatch.dispatch(dispatcher, PROFILER_GET_CURSOR_TIME_URI, connection=connection, version=detected_version,
            args={"cursor": choice}, options={}, allow_destructive=True, result_limit_bytes=4096)
        raw_cursor = cursor.get("result")
        args.time = raw_cursor.get("return") if cursor.get("ok") and isinstance(raw_cursor, Mapping) else None
        if type(args.time) is not int or args.time < 0:
            raise GatewayResultShapeError("Profiler cursor did not return an available fixed capture position",
                details={"api": PROFILER_GET_CURSOR_TIME_URI, "cursor": choice, "result": repr(raw_cursor)[:160]},
                error_code="INVALID_STABLE_READ_RESULT")
    if args.profiler_pipeline_bindings:
        project, _project_call = current_project(dispatcher, connection=connection, version=detected_version)
        context = {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
            "project": {key: project.get(key) for key in ("id", "path", "filePath")},
            "live": {key: live_info.get(key) for key in ("version", "sessionId", "processId")}}
        if type(args.time) is not int or args.time < 0 or any(binding["context"] != context or binding["time"] != args.time
                for binding in args.profiler_pipeline_bindings.values()):
            raise GatewayInputError("Profiler instance observation belongs to another capture position, project or host context; refresh the read")

    def read_rows(api: str) -> tuple[list[dict[str, Any]], Mapping[str, Any]]:
        request_args = {"time": args.time}
        request_options = {
            "return": list(PROFILER_PIPELINE_IDENTITY_RETURN_FIELDS)
        }
        validation = validate_semantic_payload(
            api,
            request_args,
            request_options,
            version=detected_version,
        )
        result = gateway_dispatch.dispatch(
            dispatcher,
            api,
            connection=connection,
            version=detected_version,
            args=request_args,
            options=request_options,
            # These are read-only implementation dependencies of the closed
            # voice-contribution Adapter. Their separate public routes now use
            # the same Gateway-owned runtime-inspection business contracts.
            allow_destructive=True,
            result_limit_bytes=STABLE_READ_RESULT_LIMIT_BYTES,
        )
        if not result.get("ok"):
            return [], {
                "ok": False,
                "status": "error",
                **dict(common),
                "api_attempted": api,
                "schema_validation": {
                    "request": validation.as_dict(),
                    "result": None,
                },
                "call": dispatch_call_summary(result),
            }
        payload = result.get("result")
        rows = payload.get("return") if isinstance(payload, Mapping) else None
        if not isinstance(rows, list) or len(rows) > MAX_PROFILER_PIPELINE_IDENTITY_ROWS:
            raise GatewayResultShapeError(
                "Profiler identity lookup returned an invalid bounded row array.",
                details={
                    "api": api,
                    "maximum_rows": MAX_PROFILER_PIPELINE_IDENTITY_ROWS,
                },
                error_code="INVALID_STABLE_READ_RESULT",
            )
        required = set(PROFILER_PIPELINE_IDENTITY_RETURN_FIELDS)
        # voiceReturn/busReturn use uint64 through 2023, then the pinned
        # common id64bits union (int64 or uint64) in 2024/2025.
        minimum_game_object_id = -(1 << 63) if detected_version in {"2024.1", "2025.1"} else 0
        normalized: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            if not isinstance(row, Mapping) or not required <= set(row):
                raise GatewayResultShapeError(
                    "Profiler identity lookup returned a malformed row.",
                    details={"api": api, "row_index": index},
                    error_code="INVALID_STABLE_READ_RESULT",
                )
            pipeline_id = row.get("pipelineID")
            game_object_id = row.get("gameObjectID")
            object_guid = row.get("objectGUID")
            if (
                isinstance(pipeline_id, bool)
                or not isinstance(pipeline_id, int)
                or not 0 <= pipeline_id <= 0xFFFFFFFF
                or isinstance(game_object_id, bool)
                or not isinstance(game_object_id, int)
                or not minimum_game_object_id <= game_object_id <= (1 << 64) - 1
                or not _canonical_guid(object_guid)
            ):
                raise GatewayResultShapeError(
                    "Profiler identity lookup returned invalid identity values.",
                    details={"api": api, "row_index": index},
                    error_code="INVALID_STABLE_READ_RESULT",
                )
            normalized.append(dict(row))
        kind = "voice" if api.endswith("getVoices") else "bus"
        for binding in args.profiler_pipeline_bindings.values():
            if binding["kind"] == kind:
                matching = [row for row in normalized if row["pipelineID"] == binding["native_id"]]
                if len(matching) != 1 or any(matching[0].get(key) != value for key, value in binding["identity"].items()):
                    raise GatewayInputError("Profiler capture instance identity changed or is unavailable; refresh the original read")
        return normalized, result

    voices, voice_result = read_rows("ak.wwise.core.profiler.getVoices")
    if not voice_result.get("ok", True):
        return dict(voice_result)
    if args.voice_pipeline_id is not None:
        voice_matches = [row for row in voices if row["pipelineID"] == args.voice_pipeline_id]
        if len(voice_matches) != 1:
            return {
                "ok": True,
                "status": "needs_clarification",
                **dict(common),
                "operation": "profiler-voice-contributions",
                "agent_result": {
                    "voice_instance_handle": args.voice_instance_handle,
                    "matching_voice_count": len(voice_matches),
                    "repair": "refresh the bounded Profiler voice result and copy its current handle",
                },
            }
    else:
        voice_matches = [
            row for row in voices
            if str(row["objectGUID"]).casefold() == args.voice_object_id.casefold()
            and (args.game_object_id is None or row["gameObjectID"] == args.game_object_id)
        ]
        if len(voice_matches) != 1:
            return {
                "ok": True,
                "status": "needs_clarification",
                **dict(common),
                "operation": "profiler-voice-contributions",
                "agent_result": {
                    "requested_voice_object_id": args.voice_object_id,
                    "matching_voice_count": len(voice_matches),
                    "candidates": [
                        {"object_name": row["objectName"], "game_object_id": row["gameObjectID"],
                         "game_object_name": row["gameObjectName"]}
                        for row in voice_matches
                    ],
                    "repair": "provide --game-object-id when more than one active voice matches",
                },
            }
    voice = voice_matches[0]
    bus_pipeline_ids: list[int] = []
    if args.bus_pipeline_id or args.bus_object_id:
        busses, bus_result = read_rows("ak.wwise.core.profiler.getBusses")
        if not bus_result.get("ok", True):
            return dict(bus_result)
        requested_busses = (list(zip(args.bus_instance_handle, args.bus_pipeline_id, strict=True))
            if args.bus_pipeline_id else [(identity, None) for identity in args.bus_object_id])
        for requested, pipeline_id in requested_busses:
            matches = [
                row for row in busses
                if (row["pipelineID"] == pipeline_id if pipeline_id is not None
                    else str(row["objectGUID"]).casefold() == requested.casefold())
                and row["gameObjectID"] == voice["gameObjectID"]
            ]
            if len(matches) != 1:
                return {
                    "ok": True,
                    "status": "needs_clarification",
                    **dict(common),
                    "operation": "profiler-voice-contributions",
                    "agent_result": {
                        ("bus_instance_handle" if pipeline_id is not None else "requested_bus_object_id"): requested,
                        "matching_bus_count": len(matches),
                        "repair": ("refresh the bounded Profiler bus result for the selected voice and copy its current handle"
                            if pipeline_id is not None else "choose one Bus identity active for the selected game object"),
                    },
                }
            bus_pipeline_ids.append(int(matches[0]["pipelineID"]))
    return int(voice["pipelineID"]), tuple(bus_pipeline_ids)


def dispatch_profiler_voice_contributions_request(
    request: Any,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Run the one existing bounded voice-contribution read adapter."""

    request_validation = validate_semantic_payload(
        request.uri,
        request.args,
        request.options,
        version=detected_version,
    )
    result = gateway_dispatch.dispatch(
        dispatcher,
        request.uri,
        connection=connection,
        version=detected_version,
        args=request.args,
        options=request.options,
        result_limit_bytes=STABLE_READ_RESULT_LIMIT_BYTES,
    )
    if not result.get("ok"):
        return {
            "ok": False,
            "status": "error",
            **dict(common),
            "semantic_preview": request.as_dict(),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": None,
            },
            "call": dispatch_call_summary(result),
        }
    raw_result = result.get("result")
    result_validation = validate_resolved_semantic_result(
        request.uri,
        raw_result,
        version=detected_version,
    )
    projection = normalize_profiler_voice_contributions_result(
        version=detected_version,
        result=raw_result,
    )
    return {
        "ok": True,
        "status": "ok",
        **dict(common),
        "semantic_preview": request.as_dict(),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict(),
        },
        "call": dispatch_call_summary(result),
        "agent_result": projection,
    }


def dispatch_profiler_game_objects(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    request = build_profiler_game_objects_request(
        version=detected_version,
        time=args.time,
    )
    request_validation = validate_semantic_payload(
        request.uri,
        request.args,
        request.options,
        version=detected_version,
    )
    result = gateway_dispatch.dispatch(
        dispatcher,
        request.uri,
        connection=connection,
        version=detected_version,
        args=request.args,
        options=request.options,
        result_limit_bytes=STABLE_READ_RESULT_LIMIT_BYTES,
    )
    if not result.get("ok"):
        return {
            "ok": False,
            "status": "error",
            **common,
            "semantic_preview": request.as_dict(),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": None,
            },
            "call": dispatch_call_summary(result),
        }
    raw_result = result.get("result")
    result_validation = validate_semantic_result(
        request.uri,
        raw_result,
        version=detected_version,
    )
    projection = normalize_profiler_game_objects_result(
        version=detected_version,
        result=raw_result,
    )
    return {
        "ok": True,
        "status": "ok",
        **common,
        "semantic_preview": request.as_dict(),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict(),
        },
        "call": dispatch_call_summary(result),
        "agent_result": projection,
    }


def dispatch_profiler_voice_contributions(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    resolved = resolve_profiler_voice_path(
        args,
        connection=connection,
        detected_version=detected_version,
        dispatcher=dispatcher,
        common=common,
        env=env,
        live_info=live_info,
    )
    if isinstance(resolved, dict):
        return resolved
    voice_pipeline_id, bus_pipeline_ids = resolved
    request = build_profiler_voice_contributions_request(
        version=detected_version,
        time=args.time,
        voice_pipeline_id=voice_pipeline_id,
        bus_pipeline_ids=None if args.bus_path == "wwise-default" else bus_pipeline_ids,
    )
    return dispatch_profiler_voice_contributions_request(
        request,
        connection=connection,
        detected_version=detected_version,
        dispatcher=dispatcher,
        common=common,
    )
