"""Live project, transport and game object identities for business declarations."""

from __future__ import annotations

from typing import Any, Mapping

from .business_declarations import BusinessContext
from .gateway_errors import GatewayResultShapeError
from .runtime_game_object_handles import RuntimeGameObjectContext
from .runtime_transport_handles import RuntimeTransportContext


def _business_context_from_live(
    *,
    task_authority: str,
    project: Mapping[str, Any],
    detected_version: str,
    live_info: Mapping[str, Any],
) -> BusinessContext:
    version = live_info.get("version")
    display_name = version.get("displayName") if isinstance(version, Mapping) else None
    if not isinstance(display_name, str) or not display_name:
        raise GatewayResultShapeError(
            "Live Wwise build identity is unavailable for business handle binding.",
            details={"required_field": "version.displayName"},
            error_code="INVALID_STATUS_RESULT",
        )
    return BusinessContext.create(
        task_authority=task_authority,
        project_id=str(project["id"]),
        project_path=str(project["path"]),
        wwise_version=detected_version,
        wwise_build=display_name,
    )


def _business_context_without_project(
    *,
    task_authority: str,
    detected_version: str,
    live_info: Mapping[str, Any],
) -> BusinessContext:
    """Bind a project-transition-only declaration while no project is open.

    The host/UI project adapters do not expose object or field handles. Their
    immutable transaction Preview captures the real ``state=none`` project
    guard later, so this private sentinel cannot stand in for live project
    identity in a mutation or verifier.
    """

    version = live_info.get("version")
    display_name = version.get("displayName") if isinstance(version, Mapping) else None
    if not isinstance(display_name, str) or not display_name:
        raise GatewayResultShapeError(
            "Live Wwise build identity is unavailable for business handle binding.",
            details={"required_field": "version.displayName"},
            error_code="INVALID_STATUS_RESULT",
        )
    return BusinessContext.create(
        task_authority=task_authority,
        project_id="waapi-skill:no-current-project",
        project_path="waapi-skill:no-current-project",
        wwise_version=detected_version,
        wwise_build=display_name,
    )


def _runtime_transport_context_from_live(
    *,
    endpoint: Mapping[str, Any],
    project: Mapping[str, Any],
    detected_version: str,
    live_info: Mapping[str, Any],
) -> RuntimeTransportContext:
    version = live_info.get("version")
    display_name = version.get("displayName") if isinstance(version, Mapping) else None
    endpoint_url = endpoint.get("url")
    if not isinstance(endpoint_url, str) or not endpoint_url:
        host = endpoint.get("host")
        port = endpoint.get("port")
        if not isinstance(host, str) or isinstance(port, bool) or not isinstance(port, int):
            raise GatewayResultShapeError(
                "Live endpoint identity is unavailable for transport handle binding.",
                details={"required_fields": ["endpoint.url", "endpoint.host", "endpoint.port"],
                    "binding": "runtime_transport_context"},
                error_code="INVALID_STATUS_RESULT",
            )
        endpoint_url = f"ws://{host}:{port}/waapi"
    if not isinstance(display_name, str) or not display_name:
        raise GatewayResultShapeError(
            "Live Wwise build identity is unavailable for transport handle binding.",
            details={"required_field": "version.displayName", "binding": "runtime_transport_context"},
            error_code="INVALID_STATUS_RESULT",
        )
    return RuntimeTransportContext(
        endpoint_url=endpoint_url,
        project_id=str(project["id"]),
        project_path=str(project["path"]),
        wwise_version=detected_version,
        wwise_build=display_name,
    )


def _runtime_game_object_context_from_live(
    *,
    endpoint: Mapping[str, Any],
    project: Mapping[str, Any],
    detected_version: str,
    live_info: Mapping[str, Any],
) -> RuntimeGameObjectContext:
    transport_context = _runtime_transport_context_from_live(
        endpoint=endpoint,
        project=project,
        detected_version=detected_version,
        live_info=live_info,
    )
    return RuntimeGameObjectContext(
        endpoint_url=transport_context.endpoint_url,
        project_id=transport_context.project_id,
        project_path=transport_context.project_path,
        wwise_version=transport_context.wwise_version,
        wwise_build=transport_context.wwise_build,
    )
