"""Validate and deliver live runtime observations or their retained pages."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from . import gateway_copy, gateway_dispatch
from .builders.schema import (
    validate_resolved_semantic_result,
    validate_semantic_payload,
    validate_semantic_result,
)
from .builders.stable_reads import STABLE_READ_RESULT_LIMIT_BYTES
from .canonical import canonical_json_bytes
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import live_capability, runtime_authoring_host_required_payload
from .gateway_business_context import _runtime_transport_context_from_live
from .gateway_config import (
    require_runtime_directory_outside_project,
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from .gateway_contracts import MAX_GATEWAY_RESULT_JSON_BYTES
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_profiler_reads import PROFILER_PIPELINE_IDENTITY_RETURN_FIELDS
from .gateway_reads import current_project, transaction_read_call
from .gateway_response import dispatch_call_summary
from .gateway_transport import GatewayConnection
from .runtime_inspection_business import (
    RuntimeInspectionBusinessError,
    materialize_runtime_inspection_business_request,
    normalize_runtime_inspection_result,
    rtpc_validated_name_compatibility,
)
from .runtime_inspection_business_contracts import (
    PROFILER_GET_CURSOR_TIME_URI,
    TRANSPORT_GET_STATE_URI,
    runtime_inspection_business_contract_data,
    runtime_log_observation_support,
    runtime_transport_requires_authoring,
)
from .runtime_transport_handles import (
    RuntimeTransportHandleError,
    RuntimeTransportHandleStore,
    validate_runtime_transport_handle,
)


def preflight_runtime_inspection(
    args: argparse.Namespace,
    version: str,
    *,
    env: Mapping[str, str],
    meter_supplied: bool,
) -> None:
    try:
        runtime_inspection_business_contract_data(args.api, version)
        from wwise_waapi.runtime_inspection_observations import RuntimeInspectionObservationStore, resolve_pipeline, validate_pipeline_handle
        if args.runtime_observation is not None or args.runtime_page is not None:
            if args.runtime_observation is None or args.runtime_page is None or meter_supplied or any(value is not None for value in
                    (args.log_channel, args.max_results, args.profiler_position, args.profiler_cursor, args.result_view, args.result_fields,
                     args.bus_instance_handle, args.voice_instance_handle, args.transport_handle)):
                raise GatewayInputError("Copy only the exact runtime observation and page continuation")
            observation = RuntimeInspectionObservationStore(resolve_transaction_state_directory(args, env=env)).resolve(args.runtime_observation)
            if observation["context"]["configuration"] != selected_connection_binding(env) or observation["plan"]["operation"] != args.api:
                raise GatewayInputError("Runtime observation configuration or operation changed")
            args.runtime_observation_record = observation
            return
        args.profiler_pipeline_bindings = {}
        for kind, handle in (("bus", args.bus_instance_handle), ("voice", args.voice_instance_handle)):
            if handle is not None:
                validate_pipeline_handle(handle)
                args.profiler_pipeline_bindings[handle] = resolve_pipeline(
                    RuntimeInspectionObservationStore(resolve_transaction_state_directory(args, env=env)), handle,
                    kind=kind, configuration=selected_connection_binding(env))
        if args.api == TRANSPORT_GET_STATE_URI:
            validate_runtime_transport_handle(args.transport_handle)
            if any(
                value is not None
                for value in (
                    args.log_channel,
                    args.max_results,
                    args.profiler_position,
                    args.profiler_cursor,
                    args.result_view,
                    args.result_fields,
                    args.bus_instance_handle,
                    args.voice_instance_handle,
                )
            ):
                raise RuntimeInspectionBusinessError(
                    "transport.getState accepts only transport_handle"
                )
            args.runtime_inspection_request = None
            args.runtime_inspection_limit = 1
            args.runtime_inspection_business_request = {
                "transport_handle": args.transport_handle,
            }
            args.core_business_version = version
            return
        request, limit, business_request = materialize_runtime_inspection_business_request(
            args.api,
            version,
            log_channel=args.log_channel,
            max_results=args.max_results,
            profiler_position=args.profiler_position,
            profiler_cursor=args.profiler_cursor,
            result_view=args.result_view,
            result_fields=args.result_fields,
            bus_instance_handle=args.bus_instance_handle,
            voice_instance_handle=args.voice_instance_handle,
            transport_handle=args.transport_handle,
            pipeline_bindings=args.profiler_pipeline_bindings,
        )
    except (RuntimeInspectionBusinessError, ValueError) as exc:
        raise GatewayInputError(str(exc)) from exc
    args.runtime_inspection_request = request
    args.runtime_inspection_limit = limit
    args.runtime_inspection_business_request = business_request
    args.core_business_version = version


def runtime_observation_page_payload(args, *, env):
    from wwise_waapi.runtime_inspection_observations import observation_page
    from wwise_waapi.media_pool_continuation import MediaPoolContinuationError
    try:
        page = observation_page(args.runtime_observation_record, token=args.runtime_page)
    except MediaPoolContinuationError as exc:
        raise GatewayInputError(str(exc)) from exc
    token = page.pop("next_page")
    if token is not None:
        page["next_command"] = gateway_copy.transaction_next_command("core-call", ["core-call", args.api,
            "--runtime-observation", args.runtime_observation_record["handle"], "--runtime-page", token], state_dir=args.state_dir)
    return {"ok": True, "status": "ok" if page["complete"] else "partial", "command": "core-call",
        "api_attempted": args.api, "retained_observation": True, "native_read_dispatched": False, "agent_result": page}


def dispatch_runtime_inspection_business_read(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Execute one bounded runtime-inspection read from business values."""

    if (
        runtime_transport_requires_authoring(args.api, detected_version)
        and live_info.get("isCommandLine") is not False
    ):
        return runtime_authoring_host_required_payload(
            api=args.api,
            command=args.command,
            live_info=live_info,
            common=common,
        )

    project_call = None
    transport_record = None
    if args.api == TRANSPORT_GET_STATE_URI:
        project, project_call = current_project(
            dispatcher,
            connection=connection,
            version=detected_version,
        )
        assert project is not None
        context = _runtime_transport_context_from_live(
            endpoint=common["endpoint"],
            project=project,
            detected_version=detected_version,
            live_info=live_info,
        )
        state_dir = resolve_transaction_state_directory(args, env=env)
        require_runtime_directory_outside_project(state_dir, project=project)
        try:
            transport_record = RuntimeTransportHandleStore(state_dir).resolve(
                args.runtime_inspection_business_request["transport_handle"],
                context=context,
            )
        except RuntimeTransportHandleError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details=exc.details,
                error_code=exc.error_code,
            ) from exc
        try:
            request, _limit, _business_request = (
                materialize_runtime_inspection_business_request(
                    args.api,
                    detected_version,
                    log_channel=None,
                    max_results=None,
                    transport_handle=transport_record.handle,
                    transport_binding=transport_record.binding_dict(),
                )
            )
        except RuntimeInspectionBusinessError as exc:  # pragma: no cover - store invariant
            raise GatewayResultShapeError(
                str(exc),
                details={"api": args.api, "transport_handle": transport_record.handle,
                    "binding_stage": "materialize_stored_transport_binding", "cause_type": type(exc).__name__,
                    "operation_dispatched": False},
                error_code="TRANSPORT_HANDLE_STORE_CORRUPT",
            ) from exc
    else:
        request = dict(args.runtime_inspection_request)
        request["args"] = dict(request["args"])
    observation_context = None
    profiler_rows = args.api.startswith("ak.wwise.core.profiler.") and args.api != PROFILER_GET_CURSOR_TIME_URI
    if profiler_rows:
        project, project_call = current_project(dispatcher, connection=connection, version=detected_version)
        state_dir = resolve_transaction_state_directory(args, env=env)
        require_runtime_directory_outside_project(state_dir, project=project)
        observation_context = {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
            "project": {key: project.get(key) for key in ("id", "path", "filePath")},
            "live": {key: live_info.get(key) for key in ("version", "sessionId", "processId")}}
        if isinstance(request["args"]["time"], str):
            cursor = gateway_dispatch.dispatch(dispatcher, PROFILER_GET_CURSOR_TIME_URI, connection=connection, version=detected_version,
                args={"cursor": request["args"]["time"]}, options={}, allow_destructive=True,
                result_limit_bytes=4096)
            position = cursor.get("result", {}).get("return") if cursor.get("ok") else None
            if type(position) is not int or position < 0:
                raise GatewayResultShapeError("Profiler cursor has no available capture position", details={"api": args.api},
                    error_code="PROFILER_CAPTURE_UNAVAILABLE")
            request["args"]["time"] = position
        for binding in args.profiler_pipeline_bindings.values():
            if binding["context"] != observation_context or binding["time"] != request["args"]["time"]:
                raise GatewayInputError("Profiler instance observation belongs to another capture position, project or host context; refresh the read")
            # Check the same frozen position and canonical identity fields. This
            # is capture evidence, never proof of instantaneous native life.
            identity_api = "ak.wwise.core.profiler.getBusses" if binding["kind"] == "bus" else "ak.wwise.core.profiler.getVoices"
            checked = gateway_dispatch.dispatch(dispatcher, identity_api, connection=connection, version=detected_version,
                args={"time": binding["time"]}, options={"return": list(PROFILER_PIPELINE_IDENTITY_RETURN_FIELDS)},
                allow_destructive=True, result_limit_bytes=STABLE_READ_RESULT_LIMIT_BYTES)
            check_rows = checked.get("result", {}).get("return") if checked.get("ok") else None
            matches = [row for row in check_rows if isinstance(row, Mapping) and row.get("pipelineID") == binding["native_id"]] if isinstance(check_rows, list) else []
            if len(matches) != 1 or any(matches[0].get(key) != value for key, value in binding["identity"].items()):
                raise GatewayInputError("Profiler capture instance identity changed or is unavailable; refresh the original read")
        if args.api.endswith(("getVoices", "getBusses", "getAudioObjects")) and args.runtime_inspection_business_request.get("result_view") in {"summary", "identity", "diagnostics"}:
            identity_fields = ["busGUID", "gameObjectID"] if args.api.endswith("getAudioObjects") else ["objectGUID", "gameObjectID"]
            request["options"] = {"return": list(dict.fromkeys([*request["options"]["return"], *identity_fields]))}
    meter_options = getattr(args, 'meter_object_options', None)
    if meter_options is not None:
        from wwise_waapi.object_query_related_runtime import RelatedQueryError
        def read_meter(options):
            observed = gateway_dispatch.dispatch(dispatcher, args.api, connection=connection, version=detected_version,
                args=request['args'], options=options, allow_destructive=True,
                result_limit_bytes=MAX_GATEWAY_RESULT_JSON_BYTES)
            if not observed.get('ok'):
                raise GatewayResultShapeError('Meter preparation read failed', details={'call':observed}, error_code='METER_OBJECT_READ_FAILED')
            validate_semantic_result(args.api, observed['result'], version=detected_version)
            return observed['result']
        try:
            clarification = meter_options.prepare(read_meter=read_meter,time=request['args']['time'],
                read_metadata=transaction_read_call(dispatcher,connection=connection,version=detected_version))
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
        if clarification is not None:
            return {'ok':True,'status':'needs_clarification',**dict(common),'api_attempted':args.api,'agent_result':clarification}
        request['options'] = meter_options.options()
    if not isinstance(request, Mapping):  # pragma: no cover - preflight invariant
        raise GatewayInputError("Runtime-inspection request was not materialized")
    request_validation = validate_semantic_payload(
        request["api"],
        request["args"],
        request["options"],
        version=detected_version,
    )
    capability = live_capability(
        detected_version,
        args.api,
        live_info=live_info,
    )
    transport_binding_call = None
    if args.api == TRANSPORT_GET_STATE_URI:
        transport_id = request["args"].get("transport")
        list_capability = live_capability(
            detected_version,
            "ak.wwise.core.transport.getList",
            live_info=live_info,
        )
        transport_binding_call = gateway_dispatch.dispatch(
            dispatcher,
            "ak.wwise.core.transport.getList",
            connection=connection,
            version=detected_version,
            args={},
            options={},
            allow_destructive=True,
            result_limit_bytes=int(
                list_capability.execution_contract["result_limit_bytes"]
            ),
            operation_timeout=float(
                list_capability.execution_contract["timeout_seconds"]
            ),
        )
        list_payload = transport_binding_call.get("result")
        rows = list_payload.get("list") if isinstance(list_payload, Mapping) else None
        matches = (
            [
                row
                for row in rows
                if isinstance(row, Mapping) and row.get("transport") == transport_id
            ]
            if isinstance(rows, list)
            else []
        )
        if (
            transport_binding_call.get("ok") is not True
            or not isinstance(rows, list)
            or any(not isinstance(row, Mapping) for row in rows)
            or len(matches) != 1
        ):
            raise GatewayResultShapeError(
                "Transport handle does not resolve to exactly one live transport.",
                details={
                    "transport_handle": args.runtime_inspection_business_request.get(
                        "transport_handle"
                    ),
                    "match_count": len(matches),
                },
                error_code="TRANSPORT_HANDLE_NOT_LIVE",
            )
        assert transport_record is not None
        try:
            RuntimeTransportHandleStore.validate_live_row(
                transport_record,
                matches[0],
            )
        except RuntimeTransportHandleError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details=exc.details,
                error_code=exc.error_code,
            ) from exc
    result = gateway_dispatch.dispatch(
        dispatcher,
        request["api"],
        connection=connection,
        version=detected_version,
        args=request["args"],
        options=request["options"],
        # The dispatcher flag admits this reviewed runtime family; callers still
        # cross only the bounded Gateway-owned request and result contracts.
        allow_destructive=True,
        result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]),
    )
    # These captured result families contain referenced rows/subobjects. Validate
    # the complete native payload before projection, pagination, or authority is issued.
    result_validator = (validate_resolved_semantic_result if args.api in {
        "ak.wwise.core.profiler.getVoices", "ak.wwise.core.profiler.getBusses",
        "ak.wwise.core.profiler.getAudioObjects",
        "ak.wwise.core.profiler.getPerformanceMonitor",
        "ak.wwise.core.log.get", "ak.wwise.core.profiler.getMeters",
    } else validate_semantic_result)
    result_validation_options = {}
    if args.api == "ak.wwise.core.profiler.getMeters" and meter_options is not None and (meter_options.meanings or meter_options.related):
        result_validation_options["meter_projection_fields"] = tuple(request["options"].get("return", ()))
    result_validation = (
        result_validator(
            request["api"],
            result.get("result"),
            version=detected_version,
            **result_validation_options,
        )
        if result.get("ok")
        else None
    )
    source_result = result.get('result')
    if result.get('ok') and meter_options is not None:
        try:
            source_result = meter_options.project(source_result)
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
    try:
        normalized = (
            normalize_runtime_inspection_result(
                args.api,
                source_result,
                business_request=args.runtime_inspection_business_request,
                max_results=args.runtime_inspection_limit,
                version=detected_version,
            )
            if result.get("ok")
            else None
        )
    except RuntimeInspectionBusinessError as exc:
        raise GatewayResultShapeError(
            str(exc),
            details={
                "api": args.api,
                "observed_result": result.get("result"),
            },
            error_code="RUNTIME_INSPECTION_RESULT_INVALID",
        ) from exc
    if normalized is not None and args.api == "ak.wwise.core.profiler.getRTPCs" and result_validation is not None:
        # Only the successful normalizer establishes the present-name string
        # guard; conservative schema traversal alone must not claim that check.
        compatibility = rtpc_validated_name_compatibility(detected_version)
        if compatibility is not None:
            from dataclasses import replace
            result_validation = replace(result_validation,
                compatibility_rules=(*result_validation.compatibility_rules, compatibility))
    if normalized is not None and any(field in normalized for field in ("return", "meters", "items")):
        import time
        from wwise_waapi.runtime_inspection_observations import RuntimeInspectionObservationStore, pipeline_key
        # Retain the complete single native observation before presenting any
        # rows. The native dispatcher byte ceiling remains authoritative.
        field = next(field for field in ("return", "meters", "items") if field in normalized)
        native_rows = result["result"][field]
        complete_result = normalize_runtime_inspection_result(args.api, source_result,
            business_request=args.runtime_inspection_business_request, max_results=max(1, len(native_rows)))
        pipeline_bindings = {}
        native_field = "busPipelineID" if args.api.endswith("getAudioObjects") else "pipelineID"
        kind = "voice" if args.api.endswith("getVoices") else "bus"
        has_pipelines = args.api.endswith(("getVoices", "getBusses", "getAudioObjects"))
        for index, (native, row) in enumerate(zip(native_rows, complete_result[field], strict=True)):
            row.pop("bus_instance_handle", None)
            row.pop("voice_instance_handle", None)
            native_id = native.get(native_field)
            if has_pipelines and type(native_id) is int and 0 <= native_id <= 0xFFFFFFFF:
                guid_field = "busGUID" if args.api.endswith("getAudioObjects") else "objectGUID"
                identity = {key: native[source] for key, source in (("objectGUID", guid_field), ("gameObjectID", "gameObjectID")) if source in native}
                if len(identity) == 2:
                    key = pipeline_key(kind, native_id)
                    if key in pipeline_bindings:
                        if pipeline_bindings[key]["identity"] != identity:
                            raise GatewayResultShapeError("Profiler instance has conflicting captured identities", details={"api": args.api}, error_code="PROFILER_IDENTITY_AMBIGUOUS")
                        pipeline_bindings[key]["row_indexes"].append(index)
                    else:
                        pipeline_bindings[key] = {"kind": kind, "native_id": native_id,
                            "time": request["args"]["time"], "identity": identity, "row_indexes": [index]}
        if profiler_rows or len(native_rows) > args.runtime_inspection_limit or len(canonical_json_bytes(complete_result)) > 4096:
            if observation_context is None:
                project, project_call = current_project(dispatcher, connection=connection, version=detected_version)
                state_dir = resolve_transaction_state_directory(args, env=env)
                require_runtime_directory_outside_project(state_dir, project=project)
                observation_context = {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
                    "project": {key: project.get(key) for key in ("id", "path", "filePath")}}
            store = RuntimeInspectionObservationStore(state_dir)
            # Retain one immutable observation. Issued selector decoration is
            # derived from its opaque key without changing the sealed record.
            handle = store.issue(plan={"operation": args.api, "request": request, "result": complete_result,
                "page_size": args.runtime_inspection_limit, "pipeline_bindings": pipeline_bindings},
                context=observation_context, issued=int(time.time()))
            record = store.resolve(handle)
            # Handle decoration is a deterministic projection of retained data;
            # the record itself is never changed after issue.
            args.runtime_observation_record = record
            page_payload = runtime_observation_page_payload(args, env=env)
            normalized = page_payload["agent_result"]
    return {
        "ok": bool(result.get("ok")),
        "status": ("partial" if normalized is not None and normalized.get("complete") is False else "ok") if result.get("ok") else "error",
        **dict(common),
        "api_attempted": args.api,
        "business_request": {
            "operation": args.api,
            **args.runtime_inspection_business_request,
            "max_results": args.runtime_inspection_limit,
        },
        "call": dispatch_call_summary(result),
        **(
            {"project_call": dispatch_call_summary(project_call)}
            if project_call is not None
            else {}
        ),
        **(
            {"transport_binding_call": dispatch_call_summary(transport_binding_call)}
            if transport_binding_call is not None
            else {}
        ),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict() if result_validation else None,
        },
        **({'native_observation_support': runtime_log_observation_support(live_info)}
            if args.api == 'ak.wwise.core.log.get' else {}),
        "agent_result": normalized,
    }
