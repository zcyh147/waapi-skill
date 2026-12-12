"""Bind the conversion platform and installed codec without claiming an observed replacement."""

from __future__ import annotations

from typing import Mapping

from .operation_contracts import OperationContractError, OperationRequest, ReadCall


def prepare(*, call_args, request: OperationRequest, read: ReadCall, metadata, call_metadata, warnings) -> None:
    from .conversion_plugin import prepare as prepare_conversion, notice as conversion_notice, ConversionPluginError
    try:
        conversion_plan = prepare_conversion(call_args, read=read, version=request.version)
    except ConversionPluginError as exc:
        raise OperationContractError("INVALID_CONVERSION_PLUGIN_OBSERVATION", str(exc)) from exc
    metadata["conversion_plugin"] = conversion_plan
    call_metadata["conversion_plugin"] = conversion_notice(conversion_plan)
    warnings.append(
        "Conversion setter verification is result_schema_checked with business_state_verified=false. "
        "Actual replacement, platform-to-codec GUID association and other-platform preservation "
        "remain unverified; prior codec properties may reset. No codec GUID or automatic configuration follows.")


def guard(*, prepared, call_args, read_call: ReadCall, version: str) -> None:
    from .conversion_plugin import PLAN_CONTRACT, observe as observe_conversion, ConversionPluginError
    plan = prepared.get("pre_state", {}).get("conversion_plugin")
    if not isinstance(plan, Mapping) or plan.get("contract") != PLAN_CONTRACT:
        raise OperationContractError("INVALID_PREVIEW", "Conversion setter requires a new result-only Preview; historical placement previews cannot execute")
    try:
        current = observe_conversion(call_args, read=read_call, version=version)
    except ConversionPluginError as exc:
        raise OperationContractError("STALE_CONVERSION_PLUGIN", str(exc)) from exc
    if current != plan["before"]:
        raise OperationContractError("STALE_CONVERSION_PLUGIN", "Conversion, platform catalog or installed class changed after Preview")
