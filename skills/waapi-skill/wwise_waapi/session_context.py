"""Build first-use facts from validated config and the current Gateway result."""

from __future__ import annotations

from typing import Any, Mapping

from .config import PROJECT_MODIFICATION_POLICIES
from .versions import SUPPORTED_WWISE_VERSION_KEYS


def _catalog_versions(result: Mapping[str, Any]) -> list[str]:
    versions = result.get("versions")
    if isinstance(versions, list):
        return versions if all(version in SUPPORTED_WWISE_VERSION_KEYS for version in versions) else []
    version = result.get("version")
    return [version] if version in SUPPORTED_WWISE_VERSION_KEYS else []


def build_session_context(
    result: Mapping[str, Any],
    *,
    config: Mapping[str, Any] | None,
    catalog_result: bool,
    catalog_override: str | None,
) -> dict[str, Any]:
    """Project session context without performing any I/O."""

    config = config or {}
    endpoint = result.get("endpoint")
    if not isinstance(endpoint, Mapping):
        endpoint = {}
    host = endpoint.get("host")
    if not isinstance(host, str) or not host:
        host = config.get("waapi_host")
    port = endpoint.get("port")
    if type(port) is not int:
        port = config.get("waapi_port")
    url = endpoint.get("url")
    if not isinstance(url, str) or not url:
        url = f"ws://{host}:{port}/waapi" if host is not None and port is not None else None

    configured_version = config.get("wwise_version")
    detected = result.get("detected_version")
    detected_version = detected if detected in SUPPORTED_WWISE_VERSION_KEYS else None
    policy = config.get("project_modification_policy")

    versions = _catalog_versions(result) if catalog_result else []
    version_facts: dict[str, Any] = {}
    if versions:
        if len(versions) > 1:
            catalog_source = "all_versions"
        elif catalog_override is not None:
            catalog_source = "explicit_override"
        elif configured_version is not None:
            catalog_source = "configured"
        else:
            catalog_source = "default"
        version_facts.update(
            configured_version=configured_version,
            catalog_versions=versions,
            catalog_version_source=catalog_source,
        )

    adapter_version = detected_version or configured_version
    if detected_version is not None:
        adapter_version_source = "live_detection"
        version_facts.update(configured_version=configured_version, detected_version=detected_version)
    elif configured_version is not None:
        adapter_version_source = "configured"
    else:
        adapter_version_source = "unavailable"

    return {
        "contract": "waapi-skill.session-context/v2",
        "available": all(value is not None for value in (host, port, url, adapter_version, policy)),
        "endpoint": {"host": host, "port": port, "url": url},
        "adapter_version": adapter_version,
        "adapter_version_source": adapter_version_source,
        "project_modification_policy": policy,
        "available_project_modification_policies": list(PROJECT_MODIFICATION_POLICIES),
        "one_time_introduction": {
            "contract": "waapi-skill.session-introduction/v2",
            "emit_condition": "visible_conversation_intro_absent",
            "emit_timing": "first_agent_message_after_gateway_result",
            "atomic": True,
            "style": "natural_prose_in_user_language",
            "facts": {
                "skill_name": "waapi-skill",
                "endpoint_url": url,
                "adapter_version": adapter_version,
                **version_facts,
                "project_modification_policy": policy,
                "available_project_modification_policies": list(PROJECT_MODIFICATION_POLICIES),
            },
            "machine_readable_result_policy": "separate_progress_message",
        },
    }
