"""Session and project witnesses and allowlisted transaction readbacks."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from . import gateway_dispatch
from .authoring_layout import LAYOUT_READ_URIS, MAX_LAYOUT_RESULT_BYTES
from .authoring_model_business import MODEL_READ_URI, PINNED as MODEL_PINNED
from .console_project_operations import CONSOLE_PROJECT_LOAD_URIS, exact_console_project_absence
from .dispatcher import WwiseDispatcher
from .gateway_config import selected_connection_binding
from .gateway_contracts import (
    GET_INFO_URI,
    GET_PROJECT_INFO_URI,
    MAX_GATEWAY_RESULT_JSON_BYTES,
    OBJECT_GET_URI,
)
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_identity import _canonical_guid
from .gateway_response import (
    dispatch_call_summary,
    require_project_identity,
    require_single_result_row,
    strict_call_result_mapping,
    strict_object_get_rows,
)
from .gateway_transport import GatewayConnection
from .metadata_cache import MetadataSessionIdentity
from .operation_registry import OperationContractError, PACKAGED_TRANSACTION_READBACK_URIS


def _retained_read_has_session(live_info: Mapping[str, Any]) -> bool:
    session = live_info.get("sessionId")
    process = live_info.get("processId")
    return (_canonical_guid(session) and session != "{00000000-0000-0000-0000-000000000000}"
            and type(process) is int and process > 0)


def _retained_read_host_scope(live_info: Mapping[str, Any]) -> dict[str, Any]:
    return {key: live_info.get(key) for key in ("sessionId", "processId", "version", "isCommandLine")}


def _opening_project_timeout_allows_read(project_call, *, connection):
    """Only a prompt client exception can leave this optional witness missing."""
    details = project_call.get("details")
    return (project_call.get("error_code") == "TIMEOUT"
            and project_call.get("failure_origin") == "exception"
            and isinstance(details, Mapping)
            and details.get("provenance") is None
            and all(details.get(key) is False for key in
                    ("deadline_exhausted", "cleanup_pending", "abort_requested"))
            and connection.deadline.remaining() > 0)


def _retained_read_get_info(dispatcher, *, connection, version, error_code):
    call = gateway_dispatch.dispatch(dispatcher, GET_INFO_URI, connection=connection, version=version)
    if call.get("ok") is not True:
        raise GatewayResultShapeError("Host session could not be rechecked for the retained observation",
            details={"call": dispatch_call_summary(call)},
            error_code="TIMEOUT" if call.get("error_code") == "TIMEOUT" else error_code)
    return strict_call_result_mapping(call, command="retained observation host", error_code=error_code)


def current_project(
    dispatcher: WwiseDispatcher,
    *,
    connection: GatewayConnection,
    version: str,
    allow_none: bool = False,
    no_project_operation: str | None = None,
    live_info: Mapping[str, Any] | None = None,
) -> tuple[Mapping[str, Any] | None, Mapping[str, Any]]:
    if allow_none:
        # Zero rows prove absence. Console open/create additionally admit the
        # exact native no-project error below, bound to this live runtime.
        project_call = gateway_dispatch.dispatch(
            dispatcher,
            OBJECT_GET_URI,
            connection=connection,
            version=version,
            args={"waql": "from type Project take 2"},
            options={"return": ["id", "name", "type", "path", "filePath"]},
        )
        if project_call.get("ok") is not True:
            # Console open/create are also legal when object.get itself requires
            # a project. Only the exact native getProjectInfo absence result can
            # certify this branch, bound to this invocation's Console runtime.
            if no_project_operation in CONSOLE_PROJECT_LOAD_URIS:
                absence_call = gateway_dispatch.dispatch(dispatcher, GET_PROJECT_INFO_URI,
                    connection=connection, version=version)
                if exact_console_project_absence(absence_call, version, live_info):
                    return None, {**absence_call, "prior_project_probe": dispatch_call_summary(project_call)}
            raise GatewayInputError(
                "Project transition probe failed; refusing to infer that no project is open"
            )
        rows = strict_object_get_rows(
            project_call,
            command="transaction project transition guard",
            maximum_rows=1,
            error_code="INVALID_PROJECT_RESULT",
        )
        if not rows:
            return None, project_call
        project = require_single_result_row(
            rows,
            command="transaction project transition guard",
            error_code="INVALID_PROJECT_RESULT",
        )
        return require_project_identity(
            project,
            command="transaction project transition guard",
        ), project_call
    if version == "2021.1":
        project_call = gateway_dispatch.dispatch(
            dispatcher,
            OBJECT_GET_URI,
            connection=connection,
            version=version,
            args={"waql": "from type Project take 1"},
            options={"return": ["id", "name", "type", "path", "filePath"]},
        )
        rows = (
            strict_object_get_rows(
                project_call,
                command="transaction project guard",
                maximum_rows=1,
                error_code="INVALID_PROJECT_RESULT",
            )
            if project_call.get("ok")
            else []
        )
        if project_call.get("ok") is not True:
            raise GatewayInputError("2021.1 project guard object.get call failed")
        project = require_single_result_row(
            rows,
            command="transaction project guard",
            error_code="INVALID_PROJECT_RESULT",
        )
        return require_project_identity(project, command="transaction project guard"), project_call
    project_call = gateway_dispatch.dispatch(
        dispatcher,
        GET_PROJECT_INFO_URI,
        connection=connection,
        version=version,
    )
    if project_call.get("ok") is not True:
        raise GatewayInputError("getProjectInfo failed while building the transaction project guard")
    project = strict_call_result_mapping(
        project_call,
        command="transaction project guard getProjectInfo",
        error_code="INVALID_PROJECT_RESULT",
    )
    return require_project_identity(project, command="transaction project guard"), project_call


def transaction_read_call(
    dispatcher: WwiseDispatcher,
    *,
    connection: GatewayConnection,
    version: str,
    call_sink: list[dict[str, Any]] | None = None,
) -> Callable[[str, Mapping[str, Any], Mapping[str, Any]], Mapping[str, Any]]:
    def read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
        if uri not in PACKAGED_TRANSACTION_READBACK_URIS:
            raise OperationContractError(
                "UNREVIEWED_READBACK_URI",
                f"Transaction readback URI {uri!r} is not in the packaged read-only allowlist.",
                details={"uri": uri},
            )
        result = gateway_dispatch.dispatch(
            dispatcher,
            uri,
            connection=connection,
            version=version,
            args=args,
            options=options,
            # These exact URIs are operation-owned readbacks.  Some are routed
            # as policy-gated transactions for public use, so the generic
            # dispatcher gate must be bypassed internally without broadening
            # the public direct-call surface.
            allow_destructive=True,
            operation_timeout=10 if uri in LAYOUT_READ_URIS or uri == "ak.wwise.core.blendContainer.getAssignments" else None,
            result_limit_bytes=(MAX_LAYOUT_RESULT_BYTES if uri in LAYOUT_READ_URIS else
                                256 * 1024 if uri == "ak.wwise.core.blendContainer.getAssignments" else MAX_GATEWAY_RESULT_JSON_BYTES),
        )
        if result.get("ok") is not True:
            raise OperationContractError(
                "READBACK_FAILED",
                f"Read-only transaction preflight failed for {uri}.",
                details={"call": result},
            )
        if call_sink is not None:
            call_sink.append(dispatch_call_summary(result))
        payload = result.get("result")
        if uri == MODEL_READ_URI and isinstance(payload, list):
            return payload
        if not isinstance(payload, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                f"Read-only transaction preflight for {uri} did not return a JSON object.",
                details={"call": result},
            )
        return dict(payload)

    return read


def authoring_resource_context(args: argparse.Namespace, *, env: Mapping[str, str], connection: GatewayConnection,
    detected_version: str, live_info: Mapping[str, Any], dispatcher: WwiseDispatcher) -> dict[str, Any]:
    project, _ = current_project(dispatcher, connection=connection, version=detected_version)
    identity = MetadataSessionIdentity.from_live_context(endpoint=connection.url, live_info=live_info,
        project=project, resource_digest=MODEL_PINNED[detected_version])
    return {'session': identity.as_dict(), 'configuration': selected_connection_binding(env), 'project_path': project['path']}
