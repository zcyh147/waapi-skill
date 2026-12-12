"""Read Wwise status, project identity and version-specific default Work Units."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from . import gateway_dispatch
from .builders.schema import (
    validate_resolved_semantic_result,
    validate_semantic_payload,
    validate_semantic_result,
)
from .builders.stable_reads import (
    STABLE_READ_RESULT_LIMIT_BYTES,
    build_project_default_work_units_request,
    normalize_project_default_work_units_result,
)
from .dispatcher import WwiseDispatcher
from .gateway_contracts import GET_INFO_URI, GET_PROJECT_INFO_URI, OBJECT_GET_URI
from .gateway_response import (
    dispatch_call_summary,
    require_project_identity,
    require_single_result_row,
    require_status_info,
    strict_call_result_mapping,
    strict_object_get_rows,
)
from .gateway_transport import GatewayConnection


def status_wwise_summary(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    keys = (
        "apiVersion",
        "displayName",
        "isCommandLine",
        "processId",
        "processPath",
        "sessionId",
        "version",
    )
    return {key: value.get(key) for key in keys if key in value}


def status_project_summary(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    keys = (
        "id",
        "name",
        "type",
        "path",
        "displayTitle",
        "isDirty",
        "currentLanguageId",
        "currentPlatformId",
    )
    return {key: value.get(key) for key in keys if key in value}


def dispatch_status(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    info = gateway_dispatch.dispatch(
        dispatcher,
        GET_INFO_URI,
        connection=connection,
        version=detected_version,
    )
    info_payload = (
        require_status_info(
            strict_call_result_mapping(
                info,
                command="status getInfo",
                error_code="INVALID_STATUS_RESULT",
            ),
            expected_version=detected_version,
        )
        if info.get("ok")
        else None
    )
    if detected_version == "2021.1":
        project_call = gateway_dispatch.dispatch(
            dispatcher,
            OBJECT_GET_URI,
            connection=connection,
            version=detected_version,
            args={"waql": "from type Project take 1"},
            options={"return": ["id", "name", "type", "path"]},
        )
        project_rows = (
            strict_object_get_rows(
                project_call,
                command="status project",
                maximum_rows=1,
                error_code="INVALID_STATUS_RESULT",
            )
            if project_call.get("ok")
            else []
        )
        project = (
            require_single_result_row(
                project_rows,
                command="status project",
                error_code="INVALID_STATUS_RESULT",
            )
            if project_call.get("ok")
            else None
        )
    else:
        project_call = gateway_dispatch.dispatch(
            dispatcher,
            GET_PROJECT_INFO_URI,
            connection=connection,
            version=detected_version,
        )
        project = (
            strict_call_result_mapping(
                project_call,
                command="status getProjectInfo",
                error_code="INVALID_STATUS_RESULT",
            )
            if project_call.get("ok")
            else None
        )
    if project is not None:
        project = require_project_identity(
            project,
            command="status project",
            error_code="INVALID_STATUS_RESULT",
        )
    ok = bool(info.get("ok") and project_call.get("ok") and project is not None)
    payload = {
        "ok": ok,
        "status": "ok" if ok else "error",
        **common,
        "calls": [dispatch_call_summary(info), dispatch_call_summary(project_call)],
        "wwise": status_wwise_summary(info_payload),
        "project": status_project_summary(project),
    }
    if args.detail and ok:
        project_api = OBJECT_GET_URI if detected_version == "2021.1" else GET_PROJECT_INFO_URI
        payload["schema_validation"] = {
            "wwise": validate_resolved_semantic_result(
                GET_INFO_URI, info_payload, version=detected_version,
            ).as_dict(),
            "project": validate_resolved_semantic_result(
                project_api, project_call["result"], version=detected_version,
            ).as_dict(),
        }
        payload["agent_result"] = {
            "wwise": info_payload,
            "project": project,
            "project_source": {
                "api": project_api,
                "get_project_info": "not_reflected" if detected_version == "2021.1" else "available",
            },
        }
    return payload


def dispatch_project_defaults(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    if detected_version == "2021.1":
        projection = normalize_project_default_work_units_result(
            version=detected_version,
            result=None,
        )
        return {
            "ok": True,
            "status": "ok",
            **common,
            "api_attempted": None,
            "call": None,
            "message": (
                "Wwise 2021.1 has no reflected getProjectInfo API; "
                "the 2025.1 default Work Unit fields are unavailable."
            ),
            "agent_result": projection,
        }
    request = build_project_default_work_units_request(
        version=detected_version,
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
    projection = normalize_project_default_work_units_result(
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
