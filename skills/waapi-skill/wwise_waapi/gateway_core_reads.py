"""Route reviewed Core reads and resolve object and field identities."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from . import gateway_dispatch
from .builders.schema import validate_semantic_payload, validate_semantic_result
from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import bind_live_field, normalize_live_object_identity
from .canonical import canonical_sha256
from .core_business import materialize_core_business_request
from .core_business_contracts import core_business_contract_data
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import live_capability
from .gateway_business_context import _business_context_from_live
from .gateway_config import resolve_catalog_versions
from .gateway_contracts import OBJECT_GET_URI
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_identity import _canonical_guid
from .gateway_media_reads import dispatch_media_build_business_read, preflight_media_build_read
from .gateway_query_input import _query_sequence_condition
from .gateway_reads import current_project, transaction_read_call
from .gateway_response import dispatch_call_summary
from .gateway_runtime_inspection import (
    dispatch_runtime_inspection_business_read,
    preflight_runtime_inspection,
    runtime_observation_page_payload,
)
from .gateway_soundengine_reads import (
    dispatch_soundengine_business_read,
    preflight_soundengine_read,
)
from .gateway_source_control_reads import (
    dispatch_source_control_status_read,
    preflight_source_control_status,
)
from .gateway_transport import GatewayConnection
from .media_build_business_cli import media_build_fields_supplied
from .media_build_business_contracts import media_build_business_operations
from .metadata_discovery import discover_metadata
from .runtime_inspection_business_contracts import (
    runtime_inspection_business_operations,
    runtime_inspection_business_read_operations,
)
from .soundengine_business_contracts import soundengine_control_business_read_operations


def preflight_core_business_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    parse_args: Callable[[list[str]], argparse.Namespace],
) -> dict[str, Any] | None:
    """Validate one closed Core business read before opening WAAPI."""

    versions = resolve_catalog_versions(args, env=env)
    if len(versions) != 1:
        raise GatewayInputError("core-call requires one exact Wwise version")
    if args.result_fields is not None and args.api not in {
        "ak.wwise.core.profiler.getVoices", "ak.wwise.core.profiler.getBusses",
        "ak.wwise.core.profiler.getAudioObjects",
    }:
        raise GatewayInputError("result_fields applies only to profiler.getVoices, getBusses, or getAudioObjects; use the operation's disclosed inputs")
    from wwise_waapi.profiler_meter_objects import METERS_URI, meter_arguments_supplied, compile_meter_object_options
    meter_supplied = meter_arguments_supplied(args)
    if meter_supplied and args.api != METERS_URI:
        raise GatewayInputError('Meter object options apply only to profiler.getMeters')
    args.meter_object_options = None
    if args.api == METERS_URI:
        try:
            args.meter_object_options = compile_meter_object_options(args, versions[0],compile_condition=lambda condition:_query_sequence_condition(versions[0],condition))
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    status_read_uri = "ak.wwise.core.sourceControl.getStatus"
    if args.api == status_read_uri:
        preflight_source_control_status(args, versions[0], parse_args=parse_args)
        return None
    if args.project_file or args.originals_file or args.exact_file or args.io_root is not None:
        raise GatewayInputError("Source-control file locators apply only to the getStatus read alternative")
    if (args.runtime_observation is not None or args.runtime_page is not None) and args.api not in runtime_inspection_business_read_operations():
        raise GatewayInputError("Runtime observation continuation is valid only for its original runtime-inspection operation")
    from wwise_waapi.soundengine_related_outputs import RELATED_INPUTS
    related_supplied = any(getattr(args, attribute) for _, attribute, _ in RELATED_INPUTS)
    if (related_supplied or args.soundengine_outputs or args.soundengine_platform is not None or args.soundengine_language is not None or args.include_override_source_value or args.include_local_reference) and args.api not in soundengine_control_business_read_operations():
        raise GatewayInputError("--include, --platform and --language apply only to SoundEngine getState/getSwitch")
    if args.api in soundengine_control_business_read_operations():
        preflight_soundengine_read(args, versions[0], parse_args=parse_args)
        return None
    if args.api in runtime_inspection_business_read_operations():
        preflight_runtime_inspection(args, versions[0], env=env, meter_supplied=meter_supplied)
        if getattr(args, "runtime_observation_record", None) is not None:
            return runtime_observation_page_payload(args, env=env)
        return None
    if args.api in media_build_business_operations():
        preflight_media_build_read(args, versions[0], env=env)
        return None
    if media_build_fields_supplied(args):
        raise GatewayInputError(
            "This Core business read does not accept media/build fields"
        )
    contract = core_business_contract_data(args.api, versions[0])
    if contract["execution_shape"] != "bounded_read":
        raise GatewayInputError(
            "This Core business operation requires its Gateway-owned Draft continuation"
        )
    if args.api == "ak.wwise.core.object.diff":
        for field in ("source_id", "target_id"):
            value = getattr(args, field)
            if not isinstance(value, str) or not _canonical_guid(value):
                raise GatewayInputError(
                    f"core-call --{field.replace('_', '-')} requires one exact GUID "
                    "copied from Gateway object evidence"
                )
        if args.source_id.upper() == args.target_id.upper():
            raise GatewayInputError("object.diff requires two distinct objects")
        if any(
            value is not None
            for value in (args.object_id, args.field_meaning, args.platform_name)
        ):
            raise GatewayInputError(
                "object.diff accepts only source and target business identities"
            )
    elif args.api in {
        "ak.wwise.core.switchContainer.getAssignments",
        "ak.wwise.core.blendContainer.getAssignments",
    }:
        if not isinstance(args.object_id, str) or not _canonical_guid(args.object_id):
            raise GatewayInputError(
                "This relationship read requires --object-id copied from Gateway evidence"
            )
        if any(
            value is not None
            for value in (
                args.source_id,
                args.target_id,
                args.field_meaning,
                args.platform_name,
            )
        ):
            raise GatewayInputError(
                "This relationship read accepts only its one object identity"
            )
    elif args.api == "ak.wwise.core.object.isLinked":
        if not isinstance(args.object_id, str) or not _canonical_guid(args.object_id):
            raise GatewayInputError(
                "object.isLinked requires --object-id copied from Gateway evidence"
            )
        if not isinstance(args.field_meaning, str) or not args.field_meaning.strip():
            raise GatewayInputError("object.isLinked requires --field-meaning")
        if not isinstance(args.platform_name, str) or not args.platform_name.strip():
            raise GatewayInputError("object.isLinked requires --platform-name")
        if args.source_id is not None or args.target_id is not None:
            raise GatewayInputError(
                "object.isLinked accepts one object, field meaning, and platform"
            )
    else:  # pragma: no cover - contract registry invariant
        raise GatewayInputError("Unsupported Core business read")
    args.core_business_version = versions[0]
    return None


def dispatch_core_business_read(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Resolve business identities and run one bounded reviewed Core read."""

    if args.core_business_version != detected_version:
        raise GatewayInputError(
            "Core business version changed after preflight; request-schema must be rerun"
        )
    if args.api == "ak.wwise.core.sourceControl.getStatus":
        return dispatch_source_control_status_read(args, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common)
    if args.api in soundengine_control_business_read_operations():
        return dispatch_soundengine_business_read(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.api in media_build_business_operations():
        return dispatch_media_build_business_read(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.api in runtime_inspection_business_operations():
        return dispatch_runtime_inspection_business_read(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    assert project is not None
    if args.api == "ak.wwise.core.object.diff":
        requested = {
            "source": args.source_id,
            "target": args.target_id,
        }
        plan_fields = {
            "source": "source_handle",
            "target": "target_handle",
        }
    elif args.api == "ak.wwise.core.switchContainer.getAssignments":
        requested = {"switch_container": args.object_id}
        plan_fields = {"switch_container": "switch_container_handle"}
    elif args.api == "ak.wwise.core.blendContainer.getAssignments":
        requested = {"blend_track": args.object_id}
        plan_fields = {"blend_track": "blend_track_handle"}
    elif args.api == "ak.wwise.core.object.isLinked":
        requested = {"object": args.object_id}
        plan_fields = {"object": "object_handle"}
    else:  # pragma: no cover - preflight registry invariant
        raise GatewayInputError("Unsupported Core business read")
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    raw = read_call(
        OBJECT_GET_URI,
        {"from": {"id": list(requested.values())}},
        {"return": ["id", "name", "type", "path"]},
    )
    rows = raw.get("return")
    if not isinstance(rows, list) or len(rows) != len(requested):
        raise GatewayResultShapeError(
            "Core business read requires both exact live object identities.",
            details={
                "actual_count": len(rows) if isinstance(rows, list) else None,
                "expected_count": len(requested),
            },
            error_code="CORE_BUSINESS_IDENTITY_MISMATCH",
        )
    by_id: dict[str, Mapping[str, Any]] = {}
    for row_index, row in enumerate(rows):
        try:
            identity = normalize_live_object_identity(row, version=detected_version)
        except ValueError as exc:
            raise GatewayResultShapeError(
                "Core business identity row is malformed.",
                details={"api": args.api, "reason": "malformed_identity", "row_index": row_index,
                    "requested_ids": list(requested.values()), "operation_dispatched": False},
                error_code="CORE_BUSINESS_IDENTITY_MISMATCH",
            ) from exc
        key = identity.object_id
        if key in by_id:
            raise GatewayResultShapeError(
                "Core business identity read returned a duplicate object.",
                details={"api": args.api, "reason": "duplicate_identity", "row_index": row_index,
                    "object_id": key, "requested_ids": list(requested.values()), "operation_dispatched": False},
                error_code="CORE_BUSINESS_IDENTITY_MISMATCH",
            )
        by_id[key] = {
            **row,
            "id": identity.object_id,
            "name": identity.name,
            "type": identity.object_type,
            "path": identity.path,
        }
    if set(by_id) != {value.upper() for value in requested.values()}:
        raise GatewayResultShapeError(
            "Core business identity read did not match the requested objects.",
            details={"api": args.api, "reason": "identity_set_mismatch", "requested_ids": list(requested.values()),
                "actual_ids": sorted(by_id), "operation_dispatched": False},
            error_code="CORE_BUSINESS_IDENTITY_MISMATCH",
        )
    authority = "da1-" + canonical_sha256(
        {"operation": args.api, "roles": requested}
    )[:40]
    session = BusinessDeclarationSession.create(
        _business_context_from_live(
            task_authority=authority,
            project=project,
            detected_version=detected_version,
            live_info=live_info,
        )
    )
    handles: dict[str, str] = {}
    for role, object_id in requested.items():
        row = by_id[object_id.upper()]
        bound = session.handles.bind_object(
            object_id=str(row["id"]),
            name=str(row["name"]),
            object_type=str(row["type"]),
            path=str(row["path"]),
            role=role,
        )
        handles[plan_fields[role]] = bound.handle
    if args.api == "ak.wwise.core.object.isLinked":
        discovery = discover_metadata(
            read_call=read_call,
            queries=(args.field_meaning,),
            object=args.object_id,
            limit=2,
        )
        eligible = [
            candidate
            for candidate in discovery.candidates
            if candidate.get("kind") in {"property", "reference"}
            and isinstance(candidate.get("metadata"), Mapping)
        ]
        if len(eligible) != 1:
            raise GatewayResultShapeError(
                "Core field meaning requires one live metadata candidate.",
                details={
                    "candidate_count": len(eligible),
                    "candidates": [
                        {
                            "label": candidate.get("name"),
                            "kind": candidate.get("kind"),
                        }
                        for candidate in eligible[:2]
                    ],
                },
                error_code="CORE_BUSINESS_FIELD_AMBIGUOUS",
            )
        bound_field = bind_live_field(
            session.handles,
            read_call=read_call,
            scope_kind="object",
            scope_value=args.object_id,
            token=str(eligible[0]["name"]),
            platform=args.platform_name,
        )
        handles["field_handle"] = bound_field.handle
        handles["platform_name"] = args.platform_name
    session = session.with_settings({"core_plan": handles})
    request = materialize_core_business_request(args.api, session)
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
        result_limit_bytes=int(
            capability.execution_contract["result_limit_bytes"]
        ),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]),
    )
    result_validation = (
        validate_semantic_result(
            request["api"],
            result.get("result"),
            version=detected_version,
        )
        if result.get("ok")
        else None
    )
    return {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **common,
        "api_attempted": args.api,
        "business_request": {
            "operation": args.api,
            "roles": requested,
            **(
                {
                    "field_meaning": args.field_meaning,
                    "platform_name": args.platform_name,
                }
                if args.api == "ak.wwise.core.object.isLinked"
                else {}
            ),
        },
        "project_call": dispatch_call_summary(project_call),
        "identity_read": {
            "count": len(requested),
            "exact": True,
        },
        "call": dispatch_call_summary(result),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": (
                result_validation.as_dict() if result_validation else None
            ),
        },
        "agent_result": result.get("result") if result.get("ok") else None,
    }
