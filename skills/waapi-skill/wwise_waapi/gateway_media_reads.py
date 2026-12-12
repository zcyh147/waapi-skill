"""Prepare and dispatch media and build reads with bounded continuation support."""

from __future__ import annotations

import argparse
import time
from typing import Any, Mapping

from . import gateway_copy, gateway_dispatch
from .builders.common import SemanticValidationError
from .builders.schema import validate_semantic_payload, validate_semantic_result
from .business_declarations import normalize_live_object_identity
from .canonical import canonical_sha256
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import live_capability
from .gateway_config import (
    load_gateway_config,
    require_runtime_directory_outside_project,
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from .gateway_contracts import OBJECT_GET_URI
from .gateway_encoding import probe_gateway_json_document_size
from .gateway_errors import BusinessFieldInputError, GatewayInputError, GatewayResultShapeError
from .gateway_identity import _canonical_guid
from .gateway_reads import (
    _retained_read_get_info,
    _retained_read_has_session,
    _retained_read_host_scope,
    current_project,
    transaction_read_call,
)
from .gateway_response import dispatch_call_summary
from .gateway_transport import GatewayConnection
from .gateway_wal_peak_pages import _wal_peak_next_command, _wal_peak_observation_store
from .media_build_business import (
    MediaBuildBusinessError,
    materialize_media_build_business_request,
    normalize_media_build_result,
)
from .media_build_business_cli import MediaBuildBusinessCliError, media_build_input_from_namespace
from .media_build_business_contracts import (
    MEDIA_POOL_GET_URI,
    PEAKS_REGION_URI,
    PEAKS_TRIMMED_URI,
    SOUNDBANK_GET_INCLUSIONS_URI,
)


def preflight_media_build_read(
    args: argparse.Namespace,
    version: str,
    *,
    env: Mapping[str, str],
) -> None:
    try:
        restored_plan = None
        args.media_query_record = None
        if args.api == MEDIA_POOL_GET_URI and args.media_query is not None:
            from wwise_waapi.media_pool_continuation import MediaPoolContinuationError, MediaPoolQueryStore
            store = MediaPoolQueryStore(resolve_transaction_state_directory(args, env=env))
            record = store.resolve(args.media_query)
            if record["context"].get("configuration") != selected_connection_binding(env):
                raise MediaPoolContinuationError("Media Pool query configuration changed; start the search again")
            args.media_query_record = record
            restored_plan = record["plan"]
        media_input = media_build_input_from_namespace(
            args,
            operation=args.api,
            version=version,
            restored_media_pool_plan=restored_plan,
        )
    except (MediaBuildBusinessCliError, ValueError, OSError) as exc:
        raise GatewayInputError(str(exc)) from exc
    args.media_build_request = media_input.materialized_request
    args.media_build_plan = media_input.deferred_media_pool_plan
    args.core_business_version = version


def dispatch_media_build_business_read(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Revalidate and execute one closed media/build business read."""

    def native_failure_evidence(native_call: Mapping[str, Any], *, maximum_inline_bytes: int | None = None) -> dict[str, Any]:
        observation = native_call.get("result")
        inline_limit = maximum_inline_bytes or (6 * 1024 if args.api in {PEAKS_REGION_URI, PEAKS_TRIMMED_URI} else 64 * 1024)
        evidence: dict[str, Any] = {"call": dispatch_call_summary(native_call)}
        if probe_gateway_json_document_size(observation, inline_limit) == "ok":
            evidence["native_observation"] = observation
        else:
            evidence["native_observation_boundary"] = {
                "complete": False, "inline_limit_bytes": inline_limit,
                "native_result_sha256": canonical_sha256(observation),
                "evidence_path": native_call.get("evidence_path"),
            }
        return evidence

    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    assert project is not None
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    field_discovery_call = None
    media_page = None
    media_context_available = False
    if args.api == MEDIA_POOL_GET_URI:
        field_api = "ak.wwise.core.mediaPool.getFields"
        field_capability = live_capability(
            detected_version,
            field_api,
            live_info=live_info,
        )
        field_discovery_call = gateway_dispatch.dispatch(
            dispatcher,
            field_api,
            connection=connection,
            version=detected_version,
            args={},
            options={},
            result_limit_bytes=int(
                field_capability.execution_contract["result_limit_bytes"]
            ),
            operation_timeout=float(
                field_capability.execution_contract["timeout_seconds"]
            ),
        )
        if not field_discovery_call.get("ok"):
            return {
                "ok": False,
                "status": "error",
                **dict(common),
                "api_attempted": args.api,
                "field_discovery_call": dispatch_call_summary(field_discovery_call),
                "agent_result": None,
            }
        field_result = field_discovery_call.get("result")
        available_fields = (
            field_result.get("return")
            if isinstance(field_result, Mapping)
            else None
        )
        if not isinstance(available_fields, list):
            raise GatewayResultShapeError(
                "Media Pool field discovery must return an exact-case field list.",
                details={"result_type": type(field_result).__name__},
                error_code="MEDIA_BUILD_FIELD_DISCOVERY_INVALID",
            )
        try:
            request = materialize_media_build_business_request(
                args.api,
                detected_version,
                args.media_build_plan,
                available_media_fields=available_fields,
            )
        except MediaBuildBusinessError as exc:
            details = None
            if exc.field_choices is not None:
                choices = [name for name in exc.field_choices if len(name) <= 256][:20]
                details = {"field_choices": choices, "field_choices_complete": len(choices) == len(exc.field_choices),
                           "next_command": gateway_copy.transaction_next_command("metadata", ["metadata", "media-pool-fields"])}
            if details is not None:
                raise BusinessFieldInputError(str(exc), details=details, error_code=exc.code) from exc
            raise GatewayInputError(str(exc)) from exc
        from wwise_waapi.media_pool_continuation import MediaPoolContinuationError, prepare_media_pool_page
        media_context_available = (_canonical_guid(live_info.get("sessionId")) and isinstance(live_info.get("processId"), int)
                                   and not isinstance(live_info.get("processId"), bool) and live_info["processId"] > 0)
        media_context = {
            "configuration": selected_connection_binding(env),
            "modification_policy": load_gateway_config(env).config.project_modification_policy,
            "endpoint": common["endpoint"],
            "live": {key: live_info.get(key) for key in ("sessionId", "processId", "version")},
            "project": {key: project.get(key) for key in ("id", "path")},
        }
        try:
            if args.media_query_record is not None:
                state_dir = resolve_transaction_state_directory(args, env=env)
                require_runtime_directory_outside_project(state_dir, project=project)
                if args.media_query_record["context"] != media_context:
                    raise MediaPoolContinuationError("Stored Media Pool query belongs to a different live context; start the search again")
            media_page = prepare_media_pool_page(request, token=args.media_page, context=media_context)
        except MediaPoolContinuationError as exc:
            raise GatewayResultShapeError(str(exc), details={"native_query_dispatched": False}, error_code=exc.code) from exc
    else:
        request = args.media_build_request
    is_peak = args.api in {PEAKS_REGION_URI, PEAKS_TRIMMED_URI}
    if is_peak:
        from wwise_waapi.media_pool_continuation import MediaPoolContinuationError
        from wwise_waapi.peak_read_continuation import PeakContinuationError, finish_peak_page, parse_peak_page, peak_page_argv

        def peak_scope(observed_project, observed_info):
            return {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
                "origin_attested": True, "live": _retained_read_host_scope(observed_info),
                "project": {key: observed_project.get(key) for key in ("id", "path", "filePath")}}

        peak_context = peak_scope(project, live_info)
        peak_context_sha256 = canonical_sha256(peak_context)
        peak_request_sha256 = canonical_sha256(request)

        def peak_argv(token):
            return peak_page_argv(request, token)

        if args.peak_page is not None:
            try:
                locator = parse_peak_page(args.peak_page)
                store = _wal_peak_observation_store(args, env=env, project=project)
                record, seal = store.resolve_page(locator, request_sha256=peak_request_sha256)
                if record["context"] != peak_context:
                    raise PeakContinuationError("Peak configuration, project or host session changed; start the read again")
                plan = record["plan"]
                normalized = finish_peak_page(plan["observation"], offset=locator.offset,
                    observed_at=locator.observed_at, result_hash=plan["native_result_sha256"],
                    next_command=_wal_peak_next_command(args, kind=locator.kind, observed_at=locator.observed_at,
                        page_argv=peak_argv, record=record, seal=seal))
            except (PeakContinuationError, MediaPoolContinuationError, OSError) as exc:
                raise GatewayResultShapeError(str(exc), details={"native_query_dispatched": False},
                    error_code=exc.code if isinstance(exc, PeakContinuationError) else "PEAK_CONTINUATION_CHANGED") from exc
            return {"ok": True, "status": "partial" if normalized.get("projection_complete") is False else "ok",
                **common, "api_attempted": args.api, "business_request": {"operation": args.api, **request["business_request"]},
                "native_query_dispatched": False, "agent_result": normalized}
    if args.api == MEDIA_POOL_GET_URI:
        required_type = None
        identity_rows = None
    else:
        identity_id = request["business_request"].get(
            "audio_source_id"
            if args.api in {PEAKS_REGION_URI, PEAKS_TRIMMED_URI}
            else "soundbank_id"
        )
        required_type = (
            "AudioFileSource"
            if args.api in {PEAKS_REGION_URI, PEAKS_TRIMMED_URI}
            else "SoundBank"
        )
        if not isinstance(identity_id, str):  # pragma: no cover - preflight invariant
            raise GatewayInputError("Media/build request lacks its object identity")
        identity_result = read_call(
            OBJECT_GET_URI,
            {"from": {"id": [identity_id]}},
            {"return": ["id", "name", "type", "path"]},
        )
        identity_rows = identity_result.get("return")
        identity = (
            identity_rows[0]
            if isinstance(identity_rows, list) and len(identity_rows) == 1
            else None
        )
        try:
            normalized_identity = normalize_live_object_identity(identity)
        except ValueError:
            normalized_identity = None
        if (
            normalized_identity is None
            or normalized_identity.object_id != identity_id.upper()
            or normalized_identity.object_type != required_type
        ):
            raise GatewayResultShapeError(
                f"Media/build read requires one exact live {required_type} identity.",
                details={
                    "requested_id": identity_id,
                    "required_type": required_type,
                    "actual_rows": identity_rows,
                },
                error_code="MEDIA_BUILD_IDENTITY_MISMATCH",
            )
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
    result = gateway_dispatch.dispatch(
        dispatcher,
        request["api"],
        connection=connection,
        version=detected_version,
        args=request["args"],
        options=request["options"],
        allow_destructive=True,
        result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]),
    )
    try:
        result_validation = (
            validate_semantic_result(request["api"], result.get("result"), version=detected_version)
            if result.get("ok") else None
        )
    except SemanticValidationError as exc:
        raise GatewayResultShapeError(str(exc), details=native_failure_evidence(result),
            error_code="MEDIA_BUILD_RESULT_INVALID") from exc
    normalized = None
    result_identity_rows: list[Mapping[str, Any]] = []
    if result.get("ok"):
        if args.api == SOUNDBANK_GET_INCLUSIONS_URI:
            raw_result = result.get("result")
            raw_inclusions = (
                raw_result.get("inclusions")
                if isinstance(raw_result, Mapping)
                else None
            )
            if not isinstance(raw_inclusions, list):
                raise GatewayResultShapeError(
                    "SoundBank inclusion result lacks its inclusion list.",
                    details={"result_type": type(raw_result).__name__},
                    error_code="MEDIA_BUILD_RESULT_INVALID",
                )
            if len(raw_inclusions) > 500:
                raise GatewayResultShapeError(
                    "SoundBank inclusion result exceeds 500 rows.",
                    details={"count": len(raw_inclusions), "limit": 500},
                    error_code="MEDIA_BUILD_RESULT_LIMIT_EXCEEDED",
                )
            inclusion_ids = []
            for row in raw_inclusions:
                object_id = row.get("object") if isinstance(row, Mapping) else None
                if not isinstance(object_id, str) or not _canonical_guid(object_id):
                    raise GatewayResultShapeError(
                        "SoundBank inclusion result contains a malformed object identity.",
                        details={"row": row},
                        error_code="MEDIA_BUILD_RESULT_INVALID",
                    )
                inclusion_ids.append(object_id)
            if len({value.upper() for value in inclusion_ids}) != len(inclusion_ids):
                raise GatewayResultShapeError(
                    "SoundBank inclusion result contains duplicate object identities.",
                    details={"count": len(inclusion_ids)},
                    error_code="MEDIA_BUILD_RESULT_INVALID",
                )
            if inclusion_ids:
                resolved = read_call(
                    OBJECT_GET_URI,
                    {"from": {"id": inclusion_ids}},
                    {"return": ["id", "name", "type", "path"]},
                )
                raw_rows = resolved.get("return")
                if not isinstance(raw_rows, list):
                    raise GatewayResultShapeError(
                        "SoundBank inclusion identity read is malformed.",
                        details={"result_type": type(raw_rows).__name__},
                        error_code="MEDIA_BUILD_RESULT_INVALID",
                    )
                result_identity_rows = raw_rows
        try:
            normalized = normalize_media_build_result(
                request,
                result.get("result"),
                identity_rows=result_identity_rows,
            )
        except MediaBuildBusinessError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details={"media_build_error_code": exc.code, **native_failure_evidence(result)},
                error_code=exc.code,
            ) from exc
        if is_peak:
            observed_at = int(time.time())
            result_hash = canonical_sha256(result["result"])
            def retain_peak():
                after_info = _retained_read_get_info(dispatcher, connection=connection,
                    version=detected_version, error_code="PEAK_CONTINUATION_CHANGED")
                after_project, _ = current_project(dispatcher, connection=connection, version=detected_version)
                after_context = peak_scope(after_project, after_info)
                if canonical_sha256(after_context) != peak_context_sha256:
                    raise PeakContinuationError("Peak configuration, project or host session changed during the read")
                return _wal_peak_observation_store(args, env=env, project=after_project), {
                    "request_sha256": peak_request_sha256, "native_result_sha256": result_hash,
                    "observation": normalized}, after_context

            try:
                normalized = finish_peak_page(normalized, offset=0, observed_at=observed_at, result_hash=result_hash,
                    next_command=_wal_peak_next_command(args, kind="pk2", observed_at=observed_at,
                        page_argv=peak_argv, retain=retain_peak) if _retained_read_has_session(live_info) else None)
            except (PeakContinuationError, MediaPoolContinuationError, OSError) as exc:
                raise GatewayResultShapeError(str(exc), details=native_failure_evidence(result, maximum_inline_bytes=4096),
                    error_code=exc.code if isinstance(exc, PeakContinuationError) else "PEAK_PROJECTION_LIMIT_EXCEEDED") from exc
        if args.api == MEDIA_POOL_GET_URI:
            from wwise_waapi.media_pool_continuation import finish_media_pool_page, media_pool_continuation_argv
            try:
                normalized, next_page, next_maximum = finish_media_pool_page(media_page, rows=result["result"]["return"],
                    request=request, normalized=normalized, context_available=media_context_available)
            except MediaPoolContinuationError as exc:
                raise GatewayResultShapeError(str(exc), details=native_failure_evidence(result), error_code=exc.code) from exc
            if next_page is not None:
                from wwise_waapi.media_pool_continuation import MediaPoolQueryStore
                handle = args.media_query
                state_dir = None
                if handle is not None:
                    state_dir = resolve_transaction_state_directory(args, env=env)
                next_command = gateway_copy.transaction_next_command("core-call", media_pool_continuation_argv(args.media_build_plan, token=next_page, maximum=next_maximum))
                if handle is None and probe_gateway_json_document_size(next_command, 64 * 1024) != "ok":
                    try:
                        state_dir = resolve_transaction_state_directory(args, env=env)
                        require_runtime_directory_outside_project(state_dir, project=project)
                        handle = MediaPoolQueryStore(state_dir).issue(plan=args.media_build_plan, context=media_context, issued=media_page.issued)
                    except (MediaPoolContinuationError, GatewayInputError, OSError) as exc:
                        normalized["page"]["query_state_unavailable"] = str(exc)[:512]
                if handle is not None:
                    next_command = gateway_copy.transaction_next_command("core-call", ["core-call", MEDIA_POOL_GET_URI,
                        "--max-results", str(next_maximum), "--media-query", handle, "--media-page", next_page], state_dir=state_dir)
                if probe_gateway_json_document_size(next_command, 64 * 1024) == "ok":
                    normalized["next_command"] = next_command
                else:
                    normalized["page"].update({
                        "continuation_unavailable_reason": "continuation_command_limit_exceeded",
                        "continuation_command_limit_bytes": 64 * 1024,
                    })
            elif args.media_query is not None and normalized.get("complete") is True:
                from wwise_waapi.media_pool_continuation import MediaPoolQueryStore
                try:
                    MediaPoolQueryStore(resolve_transaction_state_directory(args, env=env)).retire(args.media_query)
                except (MediaPoolContinuationError, OSError) as exc:
                    normalized["page"]["query_state_cleanup"] = {"complete": False, "message": str(exc)[:512]}
    incomplete_media_pool = (
        args.api == MEDIA_POOL_GET_URI
        and isinstance(normalized, Mapping)
        and normalized.get("incomplete_reason") == "candidate_limit_reached_before_exact_case_post_filter"
    )
    effective_ok = bool(result.get("ok")) and not incomplete_media_pool
    return {
        "ok": effective_ok,
        "status": (
            "incomplete_boundary"
            if incomplete_media_pool
            else "partial"
            if isinstance(normalized, Mapping) and (
                normalized.get("projection_complete") is False
                or args.api == MEDIA_POOL_GET_URI and normalized.get("complete") is False
            )
            else "ok"
            if result.get("ok")
            else "error"
        ),
        **dict(common),
        "api_attempted": args.api,
        **(
            {
                "error_code": "MEDIA_POOL_POST_FILTER_INCOMPLETE",
                "message": (
                    "The Media Pool candidate response reached maxResults, so "
                    "the exact-case post-filter cannot prove completeness."
                ),
            }
            if incomplete_media_pool
            else {}
        ),
        "business_request": {
            "operation": args.api,
            **dict(request["business_request"]),
        },
        "project_call": dispatch_call_summary(project_call),
        "identity_read": {
            "count": (0 if required_type is None else 1) + len(result_identity_rows),
            "exact": True,
            "required_type": required_type,
        },
        **(
            {
                "field_discovery": {
                    "api": "ak.wwise.core.mediaPool.getFields",
                    "field_count": len(available_fields),
                    "exact_case": True,
                    "call": dispatch_call_summary(field_discovery_call),
                }
            }
            if field_discovery_call is not None
            else {}
        ),
        "call": dispatch_call_summary(result),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict() if result_validation else None,
        },
        **({key: value for key, value in native_failure_evidence(result).items() if key != "call"}
           if incomplete_media_pool else {}),
        **({"read_page": normalized["page"]} if incomplete_media_pool else {}),
        **({"next_command": normalized["next_command"]}
           if incomplete_media_pool and "next_command" in normalized else {}),
        **({"read_resource_boundary": {
                "requested_pairs_per_channel": request["business_request"]["peak_pair_count"],
                "requested_channel_mode": request["business_request"]["channel_mode"],
                "combined_native_result_limit_bytes": int(capability.execution_contract["result_limit_bytes"]),
                "native_capability_or_completion_proven": False,
                "next_step": "Review the disclosed schema and choose an explicit smaller read; original resolution, region and channel mode are preserved and never silently changed",
            }, "next_command": gateway_copy.transaction_next_command("request-schema", ["request-schema", args.api])}
           if is_peak and result.get("error_code") == "RESULT_TOO_LARGE" else {}),
        "agent_result": None if incomplete_media_pool else normalized,
    }
