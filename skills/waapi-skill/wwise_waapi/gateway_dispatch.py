"""Apply live deadlines and protected-provider checks to each Gateway dispatch."""

from __future__ import annotations

import math
from typing import Any, Callable, Mapping

from .dispatcher import WwiseDispatcher
from .gateway_contracts import MAX_GATEWAY_RESULT_JSON_BYTES
from .gateway_errors import GatewayInputError
from .gateway_identity import normalize_exact_object_absence
from .gateway_transport import GatewayConnection, GatewayTransport
from .source_control_business_contracts import SOURCE_CONTROL_SET_PROVIDER_URI


def dispatch(
    dispatcher: WwiseDispatcher,
    api: str,
    *,
    connection: GatewayConnection,
    version: str,
    args: Mapping[str, Any] | None = None,
    options: Mapping[str, Any] | None = None,
    dry_run: bool = False,
    allow_destructive: bool = False,
    topic_mode: str = "wait",
    topic_match: Mapping[str, Any] | None = None,
    topic_event_count: int = 1,
    topic_event_validator: Callable[[Any], Any] | None = None,
    live_behavior: bool = False,
    exact_object_lookup: bool = False,
    operation_timeout: float | None = None,
    result_limit_bytes: int = MAX_GATEWAY_RESULT_JSON_BYTES,
    protected_provider_binding: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    remaining = connection.deadline.require_remaining(f"dispatch {api}")
    dispatch_timeout = (
        remaining
        if operation_timeout is None
        else min(remaining, max(0.0, float(operation_timeout)))
    )
    if protected_provider_binding is not None:
        if api != SOURCE_CONTROL_SET_PROVIDER_URI:
            raise GatewayInputError("Protected provider recipe has the wrong fixed URI")
        if isinstance(dispatcher.client, GatewayTransport):
            dispatcher.client.protect_provider_transport()
    result = dispatcher.dispatch(
        api,
        version=version,
        args=args,
        options=options,
        timeout=dispatch_timeout,
        dry_run=dry_run,
        allow_destructive=allow_destructive,
        evidence_dir=connection.evidence_dir,
        topic_mode=topic_mode,
        topic_match=topic_match,
        topic_event_count=topic_event_count,
        topic_event_validator=topic_event_validator,
        live_behavior=live_behavior,
        result_limit_bytes=result_limit_bytes,
        protected_provider_binding=protected_provider_binding,
    )
    if result.get("error_code") == "TIMEOUT":
        result = dict(result)
        details = dict(result.get("details") or {})
        elapsed = connection.deadline.elapsed()
        unbounded = math.isinf(connection.timeout)
        details.setdefault("phase", f"dispatch {api}")
        details.setdefault(
            "configured_timeout_seconds",
            None if unbounded else connection.timeout,
        )
        details.setdefault("timeout_mode", "unbounded" if unbounded else "finite")
        details.setdefault(
            "operation_timeout_seconds",
            None if math.isinf(dispatch_timeout) else dispatch_timeout,
        )
        details.setdefault("elapsed_seconds", elapsed)
        details.setdefault(
            "deadline_exhausted",
            False if unbounded else elapsed >= connection.timeout,
        )
        details.setdefault("cleanup_pending", False)
        details.setdefault("abort_requested", False)
        result["details"] = details
    return normalize_exact_object_absence(
        api=api,
        args=args,
        result=result,
        exact_object_lookup=exact_object_lookup,
    )
