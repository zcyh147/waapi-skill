"""Structured Gateway errors and bounded exception normalization."""

from __future__ import annotations

import math
from typing import Any, Mapping

from .builders.common import SemanticValidationError
from .business_declarations import BusinessDeclarationError
from .dispatcher import (
    SUBSCRIPTION_CLEANUP_DETAILS_KEY,
    SUBSCRIPTION_CLEANUP_FAILED,
    _normalize_exception as normalize_dispatcher_exception,
    _safe_exception_attribute as safe_exception_attribute,
    _safe_type_name as safe_type_name,
)
from .gateway_contracts import GATEWAY_DEADLINE_PROVENANCE, SUBSCRIPTION_CLEANUP_AFTER_RETRY


class GatewayInputError(ValueError):
    """Raised for invalid gateway input before a WAAPI call is attempted."""


class BusinessFieldInputError(GatewayInputError):
    """Bounded diagnostics for field discovery, selection and declaration."""

    error_code = "GatewayInputError"

    def __init__(self, message: str, *, details: Mapping[str, Any],
                 error_code: str = "GatewayInputError") -> None:
        super().__init__(message)
        self.error_code = error_code
        self.details = dict(details)

    def as_dict(self) -> dict[str, Any]:
        return {"error_code": self.error_code, "message": str(self), "details": self.details}


class GatewayResultShapeError(ValueError):
    """Raised when a successful response violates one public gateway contract."""

    def __init__(
        self,
        message: str,
        *,
        details: Mapping[str, Any],
        error_code: str = "INVALID_QUERY_RESULT",
    ) -> None:
        super().__init__(message)
        self.details = dict(details)
        self.error_code = error_code

    def as_dict(self) -> dict[str, Any]:
        return {
            "error_code": self.error_code,
            "message": str(self),
            "details": dict(self.details),
        }


class GatewaySubscriptionCleanupError(RuntimeError):
    """A transport-owned subscription did not explicitly unsubscribe."""

    error_code = "SUBSCRIPTION_CLEANUP_FAILED"

    def __init__(self, token: int, *, reason: str) -> None:
        super().__init__("WAAPI subscription cleanup did not explicitly succeed")
        self.token = token
        self.reason = reason

    def as_dict(self) -> dict[str, Any]:
        return {
            "error_code": self.error_code,
            "message": str(self),
            "details": {
                "subscription_token": self.token,
                "reason": self.reason,
            },
        }


class GatewayTimeoutError(TimeoutError):
    """Structured end-to-end gateway deadline failure."""

    def __init__(
        self,
        message: str,
        *,
        phase: str,
        configured_timeout: float,
        elapsed: float,
        operation_timeout: float | None = None,
        cleanup_pending: bool = False,
        abort_requested: bool = False,
    ) -> None:
        super().__init__(message)
        self.phase = phase
        self.configured_timeout = configured_timeout
        self.elapsed = elapsed
        self.operation_timeout = operation_timeout
        self.cleanup_pending = cleanup_pending
        self.abort_requested = abort_requested

    def mark_cleanup_pending(self, *, abort_requested: bool = False) -> None:
        self.cleanup_pending = True
        self.abort_requested = self.abort_requested or abort_requested

    def as_dict(self) -> dict[str, Any]:
        unbounded = math.isinf(self.configured_timeout)
        details: dict[str, Any] = {
            "provenance": GATEWAY_DEADLINE_PROVENANCE,
            "phase": self.phase,
            "configured_timeout_seconds": (
                None if unbounded else self.configured_timeout
            ),
            "timeout_mode": "unbounded" if unbounded else "finite",
            "elapsed_seconds": self.elapsed,
            "deadline_exhausted": (
                False if unbounded else self.elapsed >= self.configured_timeout
            ),
            "cleanup_pending": self.cleanup_pending,
            "abort_requested": self.abort_requested,
        }
        if self.operation_timeout is not None:
            details["operation_timeout_seconds"] = (
                None
                if math.isinf(self.operation_timeout)
                else self.operation_timeout
            )
        return {
            "error_code": "TIMEOUT",
            "message": str(self),
            "details": details,
        }


def cleanup_failure_evidence(exc: BaseException) -> dict[str, Any]:
    """Attach cleanup failure evidence without replacing the primary failure."""

    normalized = normalize_gateway_exception(exc)
    evidence: dict[str, Any] = {
        "error_code": normalized["error_code"],
        "message": normalized["message"],
    }
    details = normalized.get("details")
    if isinstance(details, dict):
        evidence["details"] = details
    return evidence


def normalize_gateway_exception(exc: BaseException) -> dict[str, Any]:
    """Normalize one gateway exception without trusting its string or metadata hooks."""

    if isinstance(exc, BusinessDeclarationError):
        return {
            "error_code": exc.error_code,
            "message": exc.error_code,
            "details": {"repair": dict(exc.repair)},
        }
    if isinstance(exc, SemanticValidationError):
        error_code = safe_type_name(exc, "Exception")
    elif isinstance(exc, TimeoutError):
        error_code = "TIMEOUT"
    else:
        has_error_code, candidate = safe_exception_attribute(exc, "error_code")
        error_code = (
            candidate
            if has_error_code and isinstance(candidate, str) and candidate
            else None
        )
        if error_code is None:
            error_code = safe_type_name(exc, "Exception")
    try:
        return normalize_dispatcher_exception(exc, error_code=error_code)
    except BaseException:  # noqa: BLE001 - the public CLI must fail closed on hostile exceptions
        return {
            "error_code": "ERROR_NORMALIZATION_FAILED",
            "message": "The underlying error could not be normalized safely",
        }


def attach_cleanup_failure(payload: dict[str, Any], exc: BaseException) -> dict[str, Any]:
    """Preserve one completed business result and append bounded close evidence."""

    result = dict(payload)
    current_details = result.get("details")
    details = current_details.copy() if type(current_details) is dict else {}
    details["cleanup_failure"] = cleanup_failure_evidence(exc)
    result["details"] = details
    return result


def _finalize_timeout_cleanup(value: Any) -> None:
    """Mark copied timeout evidence complete after transport.close succeeds."""

    if isinstance(value, dict):
        details = value.get("details")
        if (
            value.get("error_code") == "TIMEOUT"
            and isinstance(details, dict)
            and details.get("provenance") == GATEWAY_DEADLINE_PROVENANCE
        ):
            details["cleanup_pending"] = False
        for item in value.values():
            _finalize_timeout_cleanup(item)
    elif isinstance(value, list):
        for item in value:
            _finalize_timeout_cleanup(item)


def _finalize_subscription_cleanup_after_close(value: Any) -> None:
    """Record that transport close explicitly cleaned a previously retained token."""

    if isinstance(value, dict):
        if value.get("cleanup") == SUBSCRIPTION_CLEANUP_FAILED:
            value["cleanup"] = SUBSCRIPTION_CLEANUP_AFTER_RETRY
        details = value.get("details")
        cleanup = (
            details.get(SUBSCRIPTION_CLEANUP_DETAILS_KEY)
            if isinstance(details, dict)
            else None
        )
        if (
            isinstance(cleanup, dict)
            and cleanup.get("status") == SUBSCRIPTION_CLEANUP_FAILED
        ):
            cleanup["status"] = SUBSCRIPTION_CLEANUP_AFTER_RETRY
        for item in value.values():
            _finalize_subscription_cleanup_after_close(item)
    elif isinstance(value, list):
        for item in value:
            _finalize_subscription_cleanup_after_close(item)


def require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise GatewayInputError(f"{label} must be a JSON object")
    return value
