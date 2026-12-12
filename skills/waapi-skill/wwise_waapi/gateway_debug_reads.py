"""Validate requests without running their target and read bounded WAL observations."""

from __future__ import annotations

import argparse
import stat
import time
from pathlib import Path
from typing import Any, Mapping

from . import gateway_dispatch
from .builders.debug_lua import DebugLuaContractError, MAX_WAL_TREE_NODES, normalize_wal_tree_result
from .builders.schema import validate_semantic_payload, validate_semantic_result
from .canonical import canonical_json_bytes, canonical_sha256
from .capabilities import CapabilityCatalog, CapabilityNotFoundError
from .console_project_operations import exact_console_project_absence
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import unreflected_interface_payload
from .gateway_config import (
    require_runtime_directory_outside_project,
    resolve_catalog_versions,
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from .gateway_contracts import GET_PROJECT_INFO_URI
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_json_input import MAX_GATEWAY_JSON_INPUT_BYTES, parse_json_object
from .gateway_reads import (
    _opening_project_timeout_allows_read,
    _retained_read_get_info,
    _retained_read_has_session,
)
from .gateway_response import (
    dispatch_call_summary,
    require_project_identity,
    strict_call_result_mapping,
)
from .gateway_transport import GatewayConnection
from .gateway_wal_peak_pages import _wal_peak_next_command, _wal_peak_observation_store
from .typed_requests import TYPED_REQUEST_COMPLEX_TRACER_URI


def preflight_debug_read_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Reject fixed debug-read scalar boundaries before opening WAAPI."""

    if args.command == "debug-wal-tree":
        if (
            isinstance(args.max_nodes, bool)
            or not isinstance(args.max_nodes, int)
            or not 1 <= args.max_nodes <= MAX_WAL_TREE_NODES
        ):
            raise GatewayInputError(
                "debug-wal-tree --max-nodes must be between 1 and "
                f"{MAX_WAL_TREE_NODES}"
            )
        if args.wal_page is not None:
            from wwise_waapi.wal_read_continuation import parse_wal_page, WalContinuationError
            try:
                parse_wal_page(args.wal_page)
            except WalContinuationError as exc:
                raise GatewayInputError(str(exc)) from exc
        return
    if args.command != "debug-validate-call":
        raise GatewayInputError(f"unsupported debug-read command: {args.command}")

    (version,) = resolve_catalog_versions(args, env=env)
    try:
        target = CapabilityCatalog().describe(version, args.api)
    except CapabilityNotFoundError as exc:
        raise GatewayInputError(
            f"debug-validate-call target is not reflected in Wwise {version}: {args.api}"
        ) from exc
    if target.item_type != "function":
        raise GatewayInputError("debug-validate-call target must be a WAAPI function")

    call_args: dict[str, Any] = {"id": target.uri}
    if args.artifact_file is not None:
        artifact = Path(args.artifact_file).expanduser()
        if not artifact.is_absolute():
            raise GatewayInputError(
                "debug-validate-call --artifact-file must be an absolute path"
            )
        try:
            artifact_stat = artifact.lstat()
        except OSError as exc:
            raise GatewayInputError(
                "debug-validate-call --artifact-file must exist"
            ) from exc
        if stat.S_ISLNK(artifact_stat.st_mode) or not stat.S_ISREG(artifact_stat.st_mode):
            raise GatewayInputError(
                "debug-validate-call --artifact-file must be a regular non-symlink file"
            )
        if artifact_stat.st_size > MAX_GATEWAY_JSON_INPUT_BYTES:
            raise GatewayInputError(
                "debug-validate-call --artifact-file exceeds the "
                f"{MAX_GATEWAY_JSON_INPUT_BYTES}-byte input limit"
            )
        try:
            text = artifact.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise GatewayInputError(
                "debug-validate-call --artifact-file must be readable UTF-8"
            ) from exc
        envelope = parse_json_object(text, "--artifact-file")
        unknown = sorted(set(envelope) - {"args", "options", "result"})
        if unknown:
            raise GatewayInputError(
                "debug-validate-call --artifact-file accepts only args, options, "
                f"and result objects; unknown keys: {', '.join(unknown)}"
            )
        for section, value in envelope.items():
            if not isinstance(value, dict):
                raise GatewayInputError(
                    f"debug-validate-call artifact {section} must be a JSON object"
                )
            call_args[section] = value
        args.artifact_digest = canonical_sha256(envelope)
        args.artifact_file = str(artifact)
    else:
        args.artifact_digest = None
    args.debug_validation_args = call_args


def dispatch_debug_validation(
    call_args: Mapping[str, Any],
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate one Gateway-owned exact Debug call envelope."""

    api = TYPED_REQUEST_COMPLEX_TRACER_URI
    capability = CapabilityCatalog().describe(detected_version, api)
    normalized_args = dict(call_args)
    supplied_sections = [
        name for name in ("args", "options", "result") if name in normalized_args
    ]
    request_validation = validate_semantic_payload(
        api, normalized_args, {}, version=detected_version
    )
    result = gateway_dispatch.dispatch(
        dispatcher,
        api,
        connection=connection,
        version=detected_version,
        args=normalized_args,
        options={},
        result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]),
    )
    if result.get("waapi_error_uri") == "ak.wwise.invalid_procedure_uri":
        return {
            "ok": True,
            "status": "unsupported_boundary",
            **dict(common),
            "api_attempted": api,
            "validated_api": normalized_args["id"],
            "supplied_sections": supplied_sections,
            "error_code": "DEBUG_BUILD_REQUIRED",
            "message": (
                "The running Wwise build does not register this Debug read; "
                "use a matching Debug-capable Authoring build for live execution proof."
            ),
            "executed": False,
            "call": dispatch_call_summary(result),
            "agent_result": None,
        }
    result_validation = (
        validate_semantic_result(api, result.get("result"), version=detected_version)
        if result.get("ok")
        else None
    )
    return {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **dict(common),
        "api_attempted": api,
        "validated_api": normalized_args["id"],
        "supplied_sections": supplied_sections,
        "call": dispatch_call_summary(result),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict() if result_validation else None,
        },
        "agent_result": (
            {
                "validated_api": normalized_args["id"],
                "supplied_sections": supplied_sections,
                "accepted_by_wwise": True,
            }
            if result.get("ok")
            else None
        ),
    }


def dispatch_debug_wal_tree(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    api = "ak.wwise.debug.getWalTree"
    try:
        capability = CapabilityCatalog().describe(detected_version, api)
    except CapabilityNotFoundError:
        return unreflected_interface_payload(
            api,
            detected_version,
            command=args.command,
            common=common,
        )
    if (
        capability.preferred_route != "fixed_command"
        or args.command not in capability.fixed_commands
    ):
        raise GatewayInputError(
            f"{api} is not bound to the packaged {args.command} route in Wwise {detected_version}"
        )
    from wwise_waapi.canonical import sha256_hex
    from wwise_waapi.media_pool_continuation import MediaPoolContinuationError
    from wwise_waapi.wal_read_continuation import finish_wal_page, inline_wal_result, parse_wal_page, WalContinuationError

    def wal_host_scope(observed_info):
        return {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
            "origin_attested": True, "live": dict(observed_info)}

    wal_context = wal_host_scope(live_info)
    request_sha256 = canonical_sha256({"api": api, "max_nodes": args.max_nodes})
    session_available = _retained_read_has_session(live_info)

    def wal_argv(token):
        return ["debug-wal-tree", "--max-nodes", str(args.max_nodes), "--wal-page", token]

    def wal_project_scope(observed_info, *, opening=False):
        project_call = gateway_dispatch.dispatch(dispatcher, GET_PROJECT_INFO_URI, connection=connection, version=detected_version)
        if project_call.get("ok"):
            try:
                project = require_project_identity(strict_call_result_mapping(project_call, command=args.command,
                    error_code="WAL_CONTINUATION_CHANGED"), command=args.command, error_code="WAL_CONTINUATION_CHANGED")
            except GatewayResultShapeError:
                return None, None
            return {"project": {key: project.get(key) for key in ("id", "path", "filePath")}}, project
        if exact_console_project_absence(project_call, detected_version, observed_info):
            return {"project": None, "project_state": "certified_no_project"}, None
        if project_call.get("error_code") == "TIMEOUT":
            if opening and _opening_project_timeout_allows_read(project_call, connection=connection):
                return None, None
            raise GatewayResultShapeError("Project context timed out during WAL paging",
                details={"project_call": dispatch_call_summary(project_call)}, error_code="TIMEOUT")
        return None, None

    if args.wal_page is not None:
        try:
            locator = parse_wal_page(args.wal_page)
            if not session_available:
                raise WalContinuationError("WAL paging requires the positively identified origin host session")
            store = _wal_peak_observation_store(args, env=env, project=None)
            record, seal = store.resolve_page(locator, request_sha256=request_sha256)
            # Reject host, configuration and page-size changes before the
            # project read, then attest the available project identity.
            if any(record["context"].get(key) != value for key, value in wal_context.items()):
                raise WalContinuationError("WAL configuration, endpoint, build or host session changed; restart the original read")
            project_scope, project = wal_project_scope(live_info)
            if project_scope is None or record["context"] != {**wal_context, **project_scope}:
                raise WalContinuationError("WAL project context changed or could not be certified; restart the original read")
            if project is not None:
                require_runtime_directory_outside_project(resolve_transaction_state_directory(args, env=env), project=project)
            plan = record["plan"]
            projection = finish_wal_page(**plan["observation"], offset=locator.offset, observed_at=locator.observed_at,
                result_sha256=plan["native_result_sha256"], next_command=_wal_peak_next_command(
                    args, kind=locator.kind, observed_at=locator.observed_at, page_argv=wal_argv, record=record, seal=seal))
        except (WalContinuationError, MediaPoolContinuationError, OSError) as exc:
            raise GatewayResultShapeError(str(exc), details={"native_query_dispatched": False},
                error_code=exc.code if isinstance(exc, WalContinuationError) else "WAL_CONTINUATION_CHANGED") from exc
        projection["page"].update(project_identity_available=project is not None,
            host_session_identity_available=True,
            project_state=project_scope.get("project_state", "identified"))
        return {"ok": True, "status": "ok", **common, "api_attempted": api,
            "native_query_dispatched": False, "agent_result": projection}
    project_scope, _ = wal_project_scope(live_info, opening=True) if session_available else (None, None)
    origin_digest = canonical_sha256({**wal_context, **project_scope}) if project_scope is not None else None
    request_validation = validate_semantic_payload(
        api,
        {},
        {},
        version=detected_version,
    )
    result = gateway_dispatch.dispatch(
        dispatcher,
        api,
        connection=connection,
        version=detected_version,
        args={},
        options={},
        result_limit_bytes=int(
            capability.execution_contract["result_limit_bytes"]
        ),
        operation_timeout=float(
            capability.execution_contract["timeout_seconds"]
        ),
    )
    if result.get("waapi_error_uri") == "ak.wwise.invalid_procedure_uri":
        return {
            "ok": True,
            "status": "unsupported_boundary",
            **common,
            "api_attempted": api,
            "error_code": "DEBUG_BUILD_REQUIRED",
            "message": (
                "The running Wwise build does not register this Debug read; "
                "use a matching Debug-capable Authoring build for live execution proof."
            ),
            "executed": False,
            "call": dispatch_call_summary(result),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": None,
            },
            "agent_result": None,
        }
    if not result.get("ok"):
        return {
            "ok": False,
            "status": "error",
            **common,
            "api_attempted": api,
            "call": dispatch_call_summary(result),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": None,
            },
        }
    result_validation = validate_semantic_result(
        api,
        result.get("result"),
        version=detected_version,
    )
    try:
        normalized = normalize_wal_tree_result(result.get("result"), take=args.max_nodes)
        projection = inline_wal_result(result["result"], normalized)
        if projection is None:
            observed_at = int(time.time())
            document = canonical_json_bytes(result["result"])
            result_hash = sha256_hex(document)
            observation = {"document": document.decode("utf-8"),
                "total_count": normalized["total_count"], "take": normalized["take"]}

            def retain_wal():
                after_info = _retained_read_get_info(dispatcher, connection=connection,
                    version=detected_version, error_code="WAL_CONTINUATION_CHANGED")
                after_scope, after_project = wal_project_scope(after_info)
                if after_scope is None:
                    raise WalContinuationError("WAL project context could not be certified after the read")
                after_context = {**wal_host_scope(after_info), **after_scope}
                if canonical_sha256(after_context) != origin_digest:
                    raise WalContinuationError("WAL configuration, project or host session changed during the read")
                return _wal_peak_observation_store(args, env=env, project=after_project), {
                    "request_sha256": request_sha256, "native_result_sha256": result_hash,
                    "observation": observation}, after_context

            projection = finish_wal_page(**observation, offset=0, observed_at=observed_at, result_sha256=result_hash,
                next_command=_wal_peak_next_command(args, kind="wal2", observed_at=observed_at,
                    page_argv=wal_argv, retain=retain_wal) if origin_digest is not None else None)
            projection["page"].update(host_session_identity_available=session_available,
                project_identity_available=project_scope is not None and project_scope["project"] is not None,
                project_state=project_scope.get("project_state", "identified") if project_scope is not None else "unobserved")
            if not projection["observation_complete"] and origin_digest is None:
                projection["page"]["continuation_unavailable_reason"] = (
                    "project_identity_unavailable" if session_available else "host_session_identity_unavailable")
    except (WalContinuationError, MediaPoolContinuationError, OSError) as exc:
        raise GatewayResultShapeError(str(exc), details={"native_query_dispatched": True},
            error_code=exc.code if isinstance(exc, WalContinuationError) else "WAL_PROJECTION_LIMIT_EXCEEDED") from exc
    except DebugLuaContractError as exc:
        raise GatewayResultShapeError(
            str(exc),
            details=exc.details,
            error_code=exc.error_code,
        ) from exc
    return {
        "ok": True,
        "status": "ok",
        **common,
        "api_attempted": api,
        "call": dispatch_call_summary(result),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict(),
        },
        "agent_result": projection,
    }


def dispatch_debug_validate_call(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    api = TYPED_REQUEST_COMPLEX_TRACER_URI
    try:
        capability = CapabilityCatalog().describe(detected_version, api)
    except CapabilityNotFoundError:
        return unreflected_interface_payload(
            api,
            detected_version,
            command=args.command,
            common=common,
        )
    if (
        capability.preferred_route != "fixed_command"
        or args.command not in capability.fixed_commands
    ):
        raise GatewayInputError(
            f"{api} is not bound to the packaged {args.command} route in Wwise {detected_version}"
        )
    artifact = (
        {
            "path": args.artifact_file,
            "digest": args.artifact_digest,
            "authority": "user_owned_exact_artifact",
        }
        if args.artifact_file is not None
        else None
    )
    return dispatch_debug_validation(
        args.debug_validation_args,
        connection=connection,
        detected_version=detected_version,
        dispatcher=dispatcher,
        common={**common, "artifact": artifact},
    )
