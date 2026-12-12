"""Host, profile and route boundaries shared across Gateway commands."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .authoring_core_manifest import COMMON_URIS as AUTHORING_CORE_URIS, requires_core_supplement
from .authoring_layout import LAYOUT_READ_URIS
from .authoring_layout_business import LAYOUT_MUTATION_URIS
from .authoring_model_business import MODEL_OPERATIONS
from .authoring_ui_commands_manifest import AUTHORING_UI_COMMAND_URIS
from .authoring_ui_topics_manifest import AUTHORING_UI_OBSERVATION_TOPICS
from .capabilities import CapabilityCatalog, CapabilityRecord
from .gateway_contracts import GATEWAY_RESULT_CONTRACT, OBJECT_GET_URI
from .gateway_errors import GatewayInputError
from .operation_contracts import OperationContractError
from .operation_ui_command_workflow import UI_COMMAND_OPERATIONS
from .transaction_locality import is_loopback_waapi_host, local_filesystem_path_roles
from .versions import version_key_from_get_info


AUTHORING_HOST_REQUIRED_URIS = MODEL_OPERATIONS | LAYOUT_MUTATION_URIS | LAYOUT_READ_URIS | AUTHORING_UI_COMMAND_URIS | AUTHORING_UI_OBSERVATION_TOPICS | AUTHORING_CORE_URIS | {"ak.wwise.ui.getSelectedFiles"}


def query_object_required_payload(*, common: Mapping[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": False,
        "status": "query_object_required",
        "command": "call",
        "api": OBJECT_GET_URI,
        "error_code": "QUERY_OBJECT_REQUIRED",
        "message": (
            "The public generic call path does not accept ak.wwise.core.object.get. "
            "Use query-object with the closed business declaration, or the bounded "
            "advanced WAQL contract only when that declaration cannot express the "
            "required server-side read semantic; both retain Gateway-owned result limits."
        ),
        "required_command": "query-object",
        "executed": False,
    }
    if common is not None:
        payload.update(dict(common))
    return payload


def fixed_command_required_payload(
    api: str,
    commands: Sequence[str],
    *,
    common: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Keep reviewed fixed-function URIs inside their packaged command contracts."""

    payload: dict[str, Any] = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": False,
        "status": "fixed_command_required",
        "command": "call",
        "api": api,
        "error_code": "FIXED_COMMAND_REQUIRED",
        "message": (
            f"The public generic call path does not accept {api}. "
            f"Use its packaged fixed command: {', '.join(commands)}."
        ),
        "required_commands": list(commands),
        "executed": False,
    }
    if len(commands) == 1:
        payload["required_command"] = commands[0]
    if common is not None:
        payload.update(dict(common))
    return payload


def wait_topic_required_payload(api: str, *, common: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Keep reviewed topic observation inside the bounded wait contract."""

    payload: dict[str, Any] = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": False,
        "status": "wait_topic_required",
        "command": "call",
        "api": api,
        "error_code": "WAIT_TOPIC_REQUIRED",
        "message": (
            f"The public generic call path does not accept topic {api}. "
            "Use wait-topic so the observation is deadline-bounded and always unsubscribed."
        ),
        "required_command": "wait-topic",
        "executed": False,
    }
    if common is not None:
        payload.update(dict(common))
    return payload


def unsupported_interface_payload(
    api: str,
    reason: str,
    *,
    command: str,
    common: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Reject one catalog safety boundary before business dispatch or subscription."""

    payload: dict[str, Any] = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": False,
        "status": "unsupported_by_skill_interface",
        "command": command,
        "api": api,
        "error_code": "UNSUPPORTED_BY_SKILL_INTERFACE",
        "message": reason,
        "executed": False,
    }
    if common is not None:
        payload.update(dict(common))
    return payload


def unreflected_interface_payload(
    api: str,
    version: str,
    *,
    command: str,
    common: Mapping[str, Any] | None = None,
    safety_context: str | None = None,
) -> dict[str, Any]:
    """Return the public unsupported boundary for a URI absent from one manifest."""

    message = (
        f"WAAPI URI {api!r} is not reflected by Wwise {version} and has no "
        "packaged executable route in the Skill interface."
    )
    if safety_context:
        message += f" The immutable Skill safety policy also blocks this URI: {safety_context}"
    return unsupported_interface_payload(
        api,
        message,
        command=command,
        common=common,
    )


def transaction_required_payload(
    api: str,
    *,
    capability: CapabilityRecord | None = None,
    common: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Keep a closed mutation URI out of generic call, including dry-run."""

    payload: dict[str, Any] = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": False,
        "status": "transaction_required",
        "command": "call",
        "api": api,
        "error_code": "TRANSACTION_REQUIRED",
        "message": (
            "This URI is available only through the packaged preview, authorization, execution, "
            "and verification transaction interface; generic call and --dry-run cannot bypass it."
        ),
        "executed": False,
        "verified": False,
    }
    if capability is not None:
        payload["capability"] = capability.as_dict(detail=False)
    if common is not None:
        payload.update(dict(common))
    return payload


def catalog_route_boundary_payload(
    capability: CapabilityRecord,
    *,
    command: str,
    common: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Translate the catalog's one public route into a gateway boundary payload."""

    if command in {"wait-topic", "stream-topic"}:
        if capability.item_type != "topic":
            raise GatewayInputError(
                f"{command} requires a reflected topic URI, got {capability.item_type}: {capability.uri}"
            )
        if capability.safety.interface_status == "unsupported_by_skill_interface":
            return unsupported_interface_payload(
                capability.uri,
                capability.safety.reason,
                command=command,
                common=common,
            )
        if capability.preferred_route != "bounded_topic_wait":
            return unsupported_interface_payload(
                capability.uri,
                "This topic has no reviewed subscription route in the packaged Skill interface.",
                command=command,
                common=common,
            )
        return None

    if command != "call":
        return None
    if capability.item_type == "topic":
        if capability.safety.interface_status == "unsupported_by_skill_interface":
            return unsupported_interface_payload(
                capability.uri,
                capability.safety.reason,
                command="call",
                common=common,
            )
        return wait_topic_required_payload(capability.uri, common=common)
    if capability.safety.interface_status == "unsupported_by_skill_interface":
        return unsupported_interface_payload(
            capability.uri,
            capability.safety.reason,
            command="call",
            common=common,
        )
    if capability.preferred_route == "fixed_command":
        if capability.uri == OBJECT_GET_URI:
            return query_object_required_payload(common=common)
        return fixed_command_required_payload(
            capability.uri,
            capability.fixed_commands,
            common=common,
        )
    if capability.preferred_route == "transaction_operation":
        return transaction_required_payload(
            capability.uri,
            capability=capability,
            common=common,
        )
    if capability.preferred_route == "manifest_dispatch":
        return None
    return unsupported_interface_payload(
        capability.uri,
        "The catalog does not expose a public generic-call route for this URI.",
        command="call",
        common=common,
    )


def live_capability(
    version: str,
    api: str,
    *,
    live_info: Mapping[str, Any],
) -> CapabilityRecord:
    """Resolve a capability from the host profile proven by live getInfo."""

    catalog = CapabilityCatalog()
    if live_info.get("isCommandLine") is False:
        return catalog.authoring_ui_describe(version, api)
    return catalog.describe(version, api)


def authoring_host_required_payload(
    *,
    api: str | None,
    command: str,
    live_info: Mapping[str, Any],
    common: Mapping[str, Any] | None = None,
    operation: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": False,
        "status": "authoring_host_required",
        "command": command,
        "error_code": "AUTHORING_HOST_REQUIRED",
        "message": (
            "This Wwise Authoring capability requires Wwise Authoring; "
            "WwiseConsole cannot expose or execute it."
        ),
        "details": {
            "is_command_line": live_info.get("isCommandLine"),
            "required_host": "wwise-authoring",
        },
        "executed": False,
        "verified": False,
    }
    if api is not None:
        payload["api"] = api
    if operation is not None:
        payload["operation"] = operation
    if common is not None:
        payload.update(dict(common))
    return payload


def runtime_authoring_host_required_payload(
    *,
    api: str,
    command: str,
    live_info: Mapping[str, Any],
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the explicit Authoring boundary for Remote and audition routes."""

    payload = authoring_host_required_payload(
        api=api,
        command=command,
        live_info=live_info,
        common=common,
        operation=api,
    )
    payload["message"] = (
        "This route requires a live Wwise Authoring host for the detected version."
    )
    return payload


def command_line_host_required_payload(
    *,
    command: str,
    live_info: Mapping[str, Any],
    common: Mapping[str, Any] | None = None,
    operation: str,
) -> dict[str, Any]:
    """Return the closed boundary for Console-only operations."""

    payload: dict[str, Any] = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": False,
        "status": "command_line_host_required",
        "command": command,
        "error_code": "COMMAND_LINE_HOST_REQUIRED",
        "message": (
            "This operation requires WwiseConsole; Wwise Authoring cannot "
            "preview or execute it."
        ),
        "details": {
            "is_command_line": live_info.get("isCommandLine"),
            "required_host": "wwise-console",
        },
        "operation": operation,
        "executed": False,
        "verified": False,
    }
    if common is not None:
        payload.update(dict(common))
    return payload


def authoring_host_platform(live_info: Mapping[str, Any]) -> str:
    """Map only the official live getInfo platform values used by Authoring."""

    platform = live_info.get("platform")
    if not isinstance(platform, str):
        raise OperationContractError(
            "HOST_PLATFORM_UNAVAILABLE",
            "Wwise Authoring getInfo did not return a usable platform.",
            details={"platform": platform, "supported": ["x64", "win32", "macosx"]},
        )
    mapped = {
        "x64": "windows",
        "win32": "windows",
        "macosx": "macos",
    }.get(platform.strip().casefold())
    if mapped is None:
        raise OperationContractError(
            "HOST_PLATFORM_UNAVAILABLE",
            "Wwise Authoring reported a platform that the closed command-registration adapter does not support.",
            details={
                "platform": platform,
                "supported": ["x64", "win32", "macosx"],
            },
        )
    return mapped


def live_authoring_api_boundary(
    api: str,
    *,
    command: str,
    live_info: Mapping[str, Any],
    common: Mapping[str, Any],
) -> dict[str, Any] | None:
    if api not in AUTHORING_HOST_REQUIRED_URIS:
        return None
    if live_info.get("isCommandLine") is False:
        return None
    return authoring_host_required_payload(
        api=api,
        command=command,
        live_info=live_info,
        common=common,
    )


def live_authoring_transaction_boundary(
    request_payload: Mapping[str, Any],
    *,
    command: str,
    live_info: Mapping[str, Any],
    common: Mapping[str, Any],
) -> dict[str, Any] | None:
    operation = request_payload.get("operation")
    arguments = request_payload.get("arguments")
    native_api = (
        arguments.get("api")
        if operation == "waapi.call" and isinstance(arguments, Mapping)
        else None
    )
    if native_api in LAYOUT_MUTATION_URIS or native_api in {"ak.wwise.ui.project.close", "ak.wwise.ui.project.create", "ak.wwise.ui.project.open"} or (
        isinstance(native_api, str)
        and requires_core_supplement(version_key_from_get_info(live_info), native_api)
    ):
        if live_info.get("isCommandLine") is not False:
            return authoring_host_required_payload(
                api=str(native_api),
                command=command,
                live_info=live_info,
                common=common,
                operation=str(native_api),
            )
        return None
    if operation == "lua.executeCliFile" and live_info.get("isCommandLine") is not True:
        return command_line_host_required_payload(
            command=command,
            live_info=live_info,
            common=common,
            operation=operation,
        )
    if operation not in {*UI_COMMAND_OPERATIONS, "ui.captureScreen"}:
        return None
    if live_info.get("isCommandLine") is not False:
        return authoring_host_required_payload(
            api=None,
            command=command,
            live_info=live_info,
            common=common,
            operation=str(operation),
        )
    owned_unregister = (
        operation == "ui.commands.unregister"
        and isinstance(arguments, Mapping)
        and "commands" in arguments
    )
    if operation == "ui.commands.register" or owned_unregister:
        # Fail before project reads or preview creation when the live platform
        # cannot be represented by the closed register adapter.
        authoring_host_platform(live_info)
    return None


def local_filesystem_host_required_payload(
    *,
    command: str,
    endpoint_host: str,
    operation: str,
    path_roles: Sequence[str],
    common: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": False,
        "status": "local_waapi_host_required",
        "command": command,
        "operation": operation,
        "error_code": "LOCAL_WAAPI_HOST_REQUIRED",
        "message": (
            "This transaction binds filesystem state proved on the gateway "
            "machine or uses the fail-closed isolated transaction route, so "
            "its WAAPI endpoint must be an explicit loopback host."
        ),
        "details": {
            "boundary_basis": (
                "gateway_local_filesystem_or_isolated_transaction"
            ),
            "endpoint_host": endpoint_host,
            "path_roles": list(path_roles),
            "required_endpoint_scope": "loopback",
            "local_proof_is_remote_host_proof": False,
        },
        "executed": False,
        "verified": False,
        **dict(common),
    }


def local_filesystem_transaction_boundary(
    request_payload: Mapping[str, Any],
    *,
    command: str,
    endpoint_host: str,
    common: Mapping[str, Any],
) -> dict[str, Any] | None:
    operation = request_payload.get("operation")
    if not isinstance(operation, str):
        return None
    path_roles = local_filesystem_path_roles(request_payload)
    if not path_roles or is_loopback_waapi_host(endpoint_host):
        return None
    return local_filesystem_host_required_payload(
        command=command,
        endpoint_host=endpoint_host,
        operation=operation,
        path_roles=path_roles,
        common=common,
    )
