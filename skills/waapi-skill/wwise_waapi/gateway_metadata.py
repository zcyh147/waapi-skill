"""Route live metadata operations and project the versioned attenuation curve read."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from . import gateway_dispatch
from .builders.metadata import MetadataBuilder, parse_get_attenuation_curve_result
from .dispatcher import WwiseDispatcher
from .gateway_errors import GatewayInputError
from .gateway_metadata_fields import dispatch_scoped_metadata
from .gateway_metadata_inventory import dispatch_media_pool_fields, dispatch_metadata_types
from .gateway_response import dispatch_call_summary
from .gateway_transport import GatewayConnection
from .metadata_discovery import ReadCall


def dispatch_metadata(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    metadata_cached_read_call: Callable[..., ReadCall],
) -> dict[str, Any]:
    if args.operation == "media-pool-fields":
        return dispatch_media_pool_fields(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.operation == "types":
        return dispatch_metadata_types(
            args,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.operation in {"discover", "property-state", "list", "detail"}:
        return dispatch_scoped_metadata(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
            metadata_cached_read_call=metadata_cached_read_call,
        )
    if args.operation != "attenuation":
        raise GatewayInputError(f"unsupported metadata operation: {args.operation}")
    return _dispatch_attenuation(
        args,
        connection=connection,
        detected_version=detected_version,
        dispatcher=dispatcher,
        common=common,
    )


def _dispatch_attenuation(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    preview = MetadataBuilder(version=detected_version).get_attenuation_curve(
        object=args.object,
        curve_type=args.curve_type,
        platform=args.platform,
    )
    envelope = preview.envelope
    result = gateway_dispatch.dispatch(
        dispatcher,
        envelope.uri,
        connection=connection,
        version=detected_version,
        args=envelope.args,
        options=envelope.options,
    )
    normalized = _normalize_attenuation_result(result) if result.get("ok") else None
    payload = {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **common,
        "operation": args.operation,
        "semantic_preview": preview.as_dict(),
        "call": dispatch_call_summary(result),
    }
    payload["agent_result"] = (
        {
            "curve_role": args.curve_role,
            "use": normalized["use"],
            "points": normalized["points"],
        }
        if normalized is not None
        else None
    )
    return payload


def _normalize_attenuation_result(result: Mapping[str, Any]) -> dict[str, Any] | None:
    payload = result.get("result")
    if not isinstance(payload, Mapping):
        raise GatewayInputError("metadata attenuation result must be a JSON object")
    record = parse_get_attenuation_curve_result(payload, allow_documented_empty=True)
    return record.as_dict() if record is not None else None
