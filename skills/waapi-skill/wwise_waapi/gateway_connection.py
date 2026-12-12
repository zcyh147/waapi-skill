"""Gateway connection policy, host detection and live session context."""

from __future__ import annotations

import argparse
import math
import time
from typing import Any, Mapping

from . import gateway_config
from .config import SkillConfig
from .console_project_operations import CONSOLE_PROJECT_LOAD_URIS
from .dispatcher import WwiseDispatcher
from .gateway_config import (
    load_gateway_config,
    resolve_external_runtime_directory,
    resolve_transaction_state_directory,
    resolve_transaction_store,
    selected_connection_binding,
)
from .gateway_contracts import (
    DEFAULT_HOST,
    DEFAULT_METADATA_DISCOVERY_TIMEOUT,
    DEFAULT_TIMEOUT,
    DEFAULT_TRANSACTION_TIMEOUT,
    ENV_EVIDENCE_DIR,
    GET_INFO_URI,
    OFFLINE_CATALOG_COMMANDS,
)
from .gateway_errors import GatewayInputError, normalize_gateway_exception, require_mapping
from .gateway_transport import GatewayConnection, GatewayDeadline, GatewayTransport
from .operation_drafts import OperationDraftStore
from .session_context import build_session_context
from .versions import SUPPORTED_WWISE_VERSION_KEYS, version_key_from_get_info


DRAFT_METADATA_DISCOVERY_COMMANDS = frozenset(
    {"draft-discover-fields", "draft-discover-types"}
)


class AuthoringUiRuntimeManifestStore:
    """Read-only dispatcher adapter for the explicit Authoring UI profile."""

    def __init__(self, base_store: Any) -> None:
        self._base_store = base_store

    def load(self, version: str) -> dict[str, Any]:
        return self._base_store.load_authoring_ui_profile(version)


def attach_gateway_session_context(
    payload: Mapping[str, Any],
    *,
    args: argparse.Namespace,
    env: Mapping[str, str],
) -> dict[str, Any]:
    """Attach bounded onboarding facts without opening another WAAPI connection."""

    agent_result = payload.get("agent_result")
    next_command = payload.get("next_command")
    result = {
        key: value
        for key, value in payload.items()
        if key not in {"agent_result", "next_command"}
    }
    result["session_context"] = build_gateway_session_context(
        args=args,
        env=env,
        payload=payload,
    )
    if "next_command" in payload:
        # Keep the exact executable continuation as the final actionable
        # top-level field.  This makes the packaged absolute launcher path
        # salient after all evidence and onboarding context.
        result["next_command"] = next_command
    if "agent_result" in payload:
        # Machine-readable callers rely on this projection remaining the final
        # insertion-ordered field so it can be emitted verbatim and then stop.
        result["agent_result"] = agent_result
    return result


def build_gateway_session_context(
    *,
    args: argparse.Namespace,
    env: Mapping[str, str],
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Read the selected configuration and project the Gateway result."""

    try:
        config = load_gateway_config(env).config.as_dict()
    except GatewayInputError:
        config = None
    return build_session_context(
        payload,
        config=config,
        catalog_result=args.command in OFFLINE_CATALOG_COMMANDS and payload.get("ok") is True,
        catalog_override=args.version,
    )


def require_persisted_connection_binding(
    args: argparse.Namespace, *, env: Mapping[str, str]
) -> None:
    if getattr(args, "draft_id", None) is not None:
        record = OperationDraftStore(
            resolve_transaction_state_directory(args, env=env)
        ).inspect(args.draft_id, task_authority=args.task_authority)
        if record.intent is None or args.command == "preview-from-draft":
            record.require_standard_intent()
        binding = record.connection_binding
        if binding is None:
            raise GatewayInputError(
                "This Draft predates durable connection binding; recreate it using the selected configuration."
            )
        if binding.get("configuration") != selected_connection_binding(env):
            raise GatewayInputError(
                "Selected connection configuration changed after Draft creation; recreate the Draft."
            )
        if getattr(args, "request_change", False):
            record.require_reviewed_design(
                args.expected_revision, load_gateway_config(env).config.project_modification_policy
            )
        if args.command in {"draft-check", "preview-from-draft"}:
            record.require_reviewed_change_policy(load_gateway_config(env).config.project_modification_policy)
    if getattr(args, "transaction_id", None) is not None:
        artifact = resolve_transaction_store(args, env=env).load_preview(
            args.transaction_id
        ).artifact
        binding = artifact.get("connection_configuration")
        if binding is None:
            raise GatewayInputError(
                "This transaction predates durable connection binding; recreate its Preview using the selected configuration."
            )
        if binding != selected_connection_binding(env):
            raise GatewayInputError(
                "Selected connection configuration changed after Preview creation; recreate the Preview."
            )


def attest_draft_live_connection(
    args: argparse.Namespace, *, env: Mapping[str, str],
    live_info: Mapping[str, Any], project: Mapping[str, Any] | None,
    configuration: Mapping[str, Any] | None = None,
) -> Any:
    if getattr(args, "draft_id", None) is None:
        return None
    store = OperationDraftStore(
        resolve_transaction_state_directory(args, env=env)
    )
    record = store.inspect(args.draft_id, task_authority=args.task_authority)
    live = {
        "version": dict(require_mapping(live_info.get("version"), "getInfo version")),
        "project_id": project.get("id") if project is not None else None,
    }
    if record.operation in CONSOLE_PROJECT_LOAD_URIS:
        live["console_runtime"] = {key: live_info.get(key)
            for key in ("isCommandLine", "sessionId", "processId", "processPath")}
    return store.attest_connection(
        args.draft_id, task_authority=args.task_authority,
        configuration=configuration if configuration is not None else selected_connection_binding(env),
        live=live,
    )


def resolve_connection(args: argparse.Namespace, *, env: Mapping[str, str]) -> GatewayConnection:
    config = load_gateway_config(env).config
    selected_connection_binding(env)
    host = config.waapi_host or DEFAULT_HOST
    try:
        host = SkillConfig(gateway_config.SKILL_ROOT, waapi_host=str(host)).as_dict()["waapi_host"]
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    raw_port: int | str | None = config.waapi_port
    if raw_port is None:
        raise GatewayInputError(
            "WAAPI port is required in the selected config; "
            "use config-show/config-set to inspect or change saved values"
        )
    try:
        port = int(raw_port)
    except (TypeError, ValueError) as exc:
        raise GatewayInputError(f"WAAPI port must be an integer, got {raw_port!r}") from exc
    if not 1 <= port <= 65535:
        raise GatewayInputError(f"WAAPI port must be between 1 and 65535, got {port}")
    version_hint = config.wwise_version
    if version_hint is not None and version_hint not in SUPPORTED_WWISE_VERSION_KEYS:
        raise GatewayInputError(
            f"Unsupported Wwise version {version_hint!r}; supported versions: "
            f"{', '.join(SUPPORTED_WWISE_VERSION_KEYS)}"
        )
    evidence_text = args.evidence_dir or env.get(ENV_EVIDENCE_DIR)
    evidence_dir = (
        resolve_external_runtime_directory(
            evidence_text,
            label="--evidence-dir" if args.evidence_dir else f"${ENV_EVIDENCE_DIR}",
        )
        if evidence_text
        else None
    )
    no_topic_timeout = bool(
        args.command == "wait-topic" and getattr(args, "no_timeout", False)
    )
    continuous_topic_timeout = bool(
        args.command == "stream-topic" and args.timeout is None
    )
    raw_timeout = (
        math.inf
        if no_topic_timeout or continuous_topic_timeout
        else (
            args.timeout
            if args.timeout is not None
            else (
                DEFAULT_TRANSACTION_TIMEOUT
                if args.command
                in {
                    "preview-from-draft",
                    "execute",
                    "verify",
                }
                or (
                    args.command == "typed-zero-call"
                    and bool(getattr(args, "typed_zero_requires_preview", False))
                )
                or (
                    args.command == "typed-call"
                    and bool(getattr(args, "typed_requires_preview", False))
                )
                or args.command == "typed-operation"
                else float(args.typed_zero_read_timeout)
                if (
                    args.command == "typed-zero-call"
                    and getattr(args, "typed_zero_read_timeout", None) is not None
                )
                else float(args.typed_read_timeout)
                if (
                    args.command == "typed-call"
                    and getattr(args, "typed_read_timeout", None) is not None
                )
                else DEFAULT_METADATA_DISCOVERY_TIMEOUT
                if (
                    args.command == "metadata"
                    and args.operation == "discover"
                )
                or args.command in DRAFT_METADATA_DISCOVERY_COMMANDS
                else DEFAULT_TIMEOUT
            )
        )
    )
    if (
        raw_timeout <= 0
        or (
            not math.isfinite(raw_timeout)
            and not (
                (no_topic_timeout or continuous_topic_timeout)
                and raw_timeout == math.inf
            )
        )
    ):
        raise GatewayInputError("timeout must be finite and greater than zero")
    timeout = float(raw_timeout)
    return GatewayConnection(
        host=host,
        port=port,
        version_hint=str(version_hint) if version_hint else None,
        evidence_dir=evidence_dir,
        timeout=timeout,
        deadline=GatewayDeadline.start(timeout),
    )


PROJECT_TRANSITION_SETTLE_POLL_SECONDS = 0.1


def _is_transient_project_transition_lock(exc: BaseException) -> bool:
    """Accept only Wwise's explicit project transition lock reasons."""

    normalized = normalize_gateway_exception(exc)
    if normalized.get("waapi_error_uri") != "ak.wwise.locked":
        return False
    metadata = normalized.get("waapi_error_details")
    details = metadata.get("details") if isinstance(metadata, Mapping) else None
    reasons = details.get("reasons") if isinstance(details, Mapping) else None
    allowed = {
        "Closing project in progress",
        "Opening project in progress",
        "Loading project in progress",
    }
    return (
        isinstance(reasons, list)
        and bool(reasons)
        and all(isinstance(reason, str) and reason in allowed for reason in reasons)
    )


def detect_live_host(
    connection: GatewayConnection,
    transport: GatewayTransport,
    *,
    wait_for_project_transition: bool,
) -> tuple[Mapping[str, Any], str, bool | None]:
    """Observe the host before comparing it with the configured version."""

    while True:
        version_detection_timeout = connection.deadline.require_remaining(
            "version_detection.getInfo"
        )
        if math.isinf(version_detection_timeout):
            version_detection_timeout = DEFAULT_TIMEOUT
        try:
            live_info = transport.call_with_timeout(
                GET_INFO_URI,
                timeout=version_detection_timeout,
                phase="version_detection.getInfo",
            )
            break
        except Exception as exc:
            if not (
                wait_for_project_transition
                and _is_transient_project_transition_lock(exc)
            ):
                raise
            connection.deadline.require_remaining(
                "wait for Authoring project transition"
            )
            time.sleep(PROJECT_TRANSITION_SETTLE_POLL_SECONDS)
    detected_version = version_key_from_get_info(require_mapping(live_info, "getInfo response"))
    observed_host = live_info.get("isCommandLine")
    runtime_is_command_line = observed_host if isinstance(observed_host, bool) else None
    return live_info, detected_version, runtime_is_command_line


def live_dispatcher(
    connection: GatewayConnection,
    transport: GatewayTransport,
    detected_version: str,
    is_command_line: bool | None,
) -> WwiseDispatcher:
    """Select the Authoring overlay only on an explicit live Authoring result."""

    if connection.version_hint and connection.version_hint != detected_version:
        raise GatewayInputError(
            f"Connected Wwise is {detected_version}, but the requested version is {connection.version_hint}"
        )
    dispatcher = WwiseDispatcher(client=transport)
    if is_command_line is False:
        dispatcher.manifest_store = AuthoringUiRuntimeManifestStore(
            dispatcher.manifest_store
        )
    return dispatcher
