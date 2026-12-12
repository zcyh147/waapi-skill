"""Process-wide debug mode changes and terminal host controls."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from .builders.common import SemanticPreview
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    object_contract as _object_contract,
)
from .operation_preview import _closed_operation_preview


DEBUG_ENABLE_ASSERTS_URI = "ak.wwise.debug.enableAsserts"
DEBUG_ENABLE_AUTOMATION_MODE_URI = "ak.wwise.debug.enableAutomationMode"
DEBUG_RESTART_WAAPI_SERVERS_URI = "ak.wwise.debug.restartWaapiServers"
DEBUG_TEST_ASSERT_URI = "ak.wwise.debug.testAssert"
DEBUG_TEST_CRASH_URI = "ak.wwise.debug.testCrash"


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "debug.setAsserts": spec(
            "debug.setAsserts",
            DEBUG_ENABLE_ASSERTS_URI,
            "debug-runtime",
            "Apply one policy-gated process-wide debug-assert ref-count change.",
            ("enable",),
            argument_contract=_object_contract(
                ("enable",),
                {"enable": {"type": "boolean"}},
            ),
            constraints=(
                "the endpoint has no state getter; verification proves only the reflected result schema",
                "Wwise implements a process-wide ref-count, so this operation is never retried or described as idempotent",
            ),
        ),
        "debug.setAutomationMode": spec(
            "debug.setAutomationMode",
            DEBUG_ENABLE_AUTOMATION_MODE_URI,
            "debug-runtime",
            "Enable or disable Wwise automation mode through an immutable policy-gated preview.",
            ("enable",),
            argument_contract=_object_contract(
                ("enable",),
                {"enable": {"type": "boolean"}},
            ),
            constraints=(
                "automation mode affects process-wide dialog and popup handling",
                "the endpoint has no state getter; verification proves only the reflected result schema",
                "the operation is never retried automatically",
            ),
        ),
        "debug.restartWaapiServers": spec(
            "debug.restartWaapiServers",
            DEBUG_RESTART_WAAPI_SERVERS_URI,
            "dangerous-host-control",
            "Request a WAAPI server restart and terminate the transaction without reconnecting.",
            (),
            argument_contract=_object_contract((), {}),
            constraints=(
                "the Gateway-owned business route distinguishes this from an ordinary WAAPI call",
                "disconnect is expected; delivery and server restart completion may remain indeterminate",
                "the Wwise process is expected to remain running, but this gateway does not claim lifecycle observation",
                "there is no automatic retry, reconnect, or generic verify phase",
            ),
            supported_versions=("2023.1", "2024.1", "2025.1"),
        ),
        "debug.testAssert": spec(
            "debug.testAssert",
            DEBUG_TEST_ASSERT_URI,
            "dangerous-host-control",
            "Deliberately trigger Wwise's private test assertion after explicit confirmation.",
            (),
            argument_contract=_object_contract((), {}),
            constraints=(
                "the Gateway-owned business route distinguishes this deliberate failure from an ordinary call",
                "an assertion dialog, assertFailed event, disconnect, or continued process are host-build dependent",
                "there is no automatic retry, cleanup promise, or business-state verification",
            ),
        ),
        "debug.testCrash": spec(
            "debug.testCrash",
            DEBUG_TEST_CRASH_URI,
            "dangerous-host-control",
            "Deliberately request Wwise process termination after explicit confirmation.",
            (),
            argument_contract=_object_contract((), {}),
            constraints=(
                "the Gateway-owned business route distinguishes this deliberate crash from an ordinary call",
                "disconnect and process termination are expected, but delivery and lifecycle completion may remain indeterminate",
                "there is no automatic retry, reconnect, cleanup promise, or generic verify phase",
            ),
        ),
    }


def prepare_mode_change(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any], dict[str, Any]]:
    enable = arguments.get("enable")
    if not isinstance(enable, bool):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"{request.operation} enable must be a JSON boolean.",
        )
    uri = (
        DEBUG_ENABLE_ASSERTS_URI
        if request.operation == "debug.setAsserts"
        else DEBUG_ENABLE_AUTOMATION_MODE_URI
    )
    preview = _closed_operation_preview(
        uri=uri,
        args={"enable": enable},
        options={},
        version=request.version,
        family="debug-runtime",
        metadata={
            "process_wide_mode_change": True,
            "state_readback_available": False,
            "automatic_retry": False,
        },
    )
    state = {
        "debug_mode_request": {
            "uri": uri,
            "enable": enable,
            "pre_state": "unavailable",
        }
    }
    verification = {
        "kind": "result-schema",
        "uri": uri,
        "version": request.version,
        "strategy": "debug-mode-result-schema-only",
        "business_state_verified": False,
    }
    cleanup = {
        "kind": "manual-only",
        "automatic": False,
        "automatic_retry": False,
        "inverse_call_promised": False,
        "note": (
            "The endpoint exposes no state getter. enableAsserts is ref-counted, "
            "so an inverse call is not treated as verified rollback."
        ),
    }
    return preview, state, verification, cleanup


def prepare_host_control(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any], dict[str, Any]]:
    contract = {
        "debug.restartWaapiServers": {
            "uri": DEBUG_RESTART_WAAPI_SERVERS_URI,
            "acknowledge": "restart_waapi_servers",
            "expected_disconnect": True,
            "process_expectation": "wwise_process_remains_running_waapi_servers_restart",
        },
        "debug.testAssert": {
            "uri": DEBUG_TEST_ASSERT_URI,
            "acknowledge": "trigger_debug_assert",
            "expected_disconnect": False,
            "process_expectation": "assert_handler_or_dialog_is_host_build_dependent",
        },
        "debug.testCrash": {
            "uri": DEBUG_TEST_CRASH_URI,
            "acknowledge": "crash_wwise_process",
            "expected_disconnect": True,
            "process_expectation": "wwise_process_termination",
        },
    }[request.operation]
    if arguments:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"{request.operation} accepts no caller-authored native fields.",
        )
    preview = _closed_operation_preview(
        uri=str(contract["uri"]),
        args={},
        options={},
        version=request.version,
        family="dangerous-host-control",
        metadata={
            "dangerous_host_control": True,
            "acknowledgement": contract["acknowledge"],
            "expected_disconnect": contract["expected_disconnect"],
            "process_expectation": contract["process_expectation"],
            "automatic_retry": False,
        },
    )
    state = {
        "host_control": {
            "operation": request.operation,
            **contract,
            "process_observation": "not_performed_by_gateway",
        }
    }
    verification = {
        "kind": "host-control-terminal",
        "uri": contract["uri"],
        "version": request.version,
        "expected_disconnect": contract["expected_disconnect"],
        "process_expectation": contract["process_expectation"],
        "generic_verify_allowed": False,
        "business_state_verified": False,
    }
    cleanup = {
        "kind": "none",
        "automatic": False,
        "automatic_retry": False,
        "reconnect": False,
        "process_cleanup": False,
    }
    return preview, state, verification, cleanup
