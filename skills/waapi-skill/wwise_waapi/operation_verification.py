"""Verification receipts and reduction of ordered operation assertions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .operation_contracts import json_mapping as _json_mapping


VERIFICATION_RESULT_CONTRACT = "waapi-skill.operation-verification/v1"


@dataclass(frozen=True, slots=True)
class VerificationResult:
    operation: str
    status: str
    assertions: tuple[Mapping[str, Any], ...]
    readbacks: tuple[Mapping[str, Any], ...] = ()
    message: str = ""
    verification_strength: str = "operation_specific_readback"
    business_state_verified: bool = True
    verification_scope: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        # Verifier strength is not a claim that a failed check verified state.
        if self.status != "verified":
            object.__setattr__(self, "business_state_verified", False)

    @property
    def ok(self) -> bool:
        return self.status in {"verified", "result_schema_checked"}

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract": VERIFICATION_RESULT_CONTRACT,
            "operation": self.operation,
            "status": self.status,
            "ok": self.ok,
            "assertions": [_json_mapping(item) for item in self.assertions],
            "readbacks": [_json_mapping(item) for item in self.readbacks],
            "message": self.message,
            "verification_strength": self.verification_strength,
            "business_state_verified": self.business_state_verified,
            **({"verification_scope": _json_mapping(self.verification_scope)} if self.verification_scope is not None else {}),
        }


def _verification(
    operation: str,
    assertions: Sequence[Mapping[str, Any]],
    readbacks: Sequence[Mapping[str, Any]],
    *,
    success_status: str = "verified",
    verification_strength: str = "operation_specific_readback",
    business_state_verified: bool = True,
    verification_scope: Mapping[str, Any] | None = None,
) -> VerificationResult:
    passed = bool(assertions) and all(item.get("passed") is True for item in assertions)
    status = success_status if passed else "verification_failed"
    if operation == "waapi.call" and business_state_verified and readbacks:
        message = (
            "The WAAPI result schema and operation-specific business-state readbacks passed."
            if passed
            else "The WAAPI result schema or an operation-specific business-state readback failed."
        )
    elif operation in {"waapi.call", "waapi.undoGroup"} and not business_state_verified:
        message = (
            "The returned WAAPI payload matches the packaged reflected result schema."
            if passed
            else "The WAAPI result schema or an operation-specific verification assertion failed."
        )
    elif readbacks:
        message = (
            "All operation-specific readbacks passed."
            if passed
            else "One or more operation-specific readbacks failed."
        )
    else:
        message = (
            "All operation-specific verification assertions passed."
            if passed
            else "One or more operation-specific verification assertions failed."
        )
    return VerificationResult(
        operation,
        status,
        tuple(assertions),
        tuple(readbacks),
        message,
        verification_strength,
        business_state_verified,
        verification_scope,
    )


def _execution_payload(result: Mapping[str, Any]) -> Mapping[str, Any]:
    current: Mapping[str, Any] = result
    for _ in range(3):
        nested = current.get("result")
        if isinstance(nested, Mapping):
            current = nested
            continue
        break
    return current


def _execution_result_id(result: Mapping[str, Any]) -> Any:
    current: Any = result
    for _ in range(3):
        if isinstance(current, Mapping) and current.get("id") is not None:
            return current.get("id")
        if isinstance(current, Mapping) and isinstance(current.get("return"), list):
            rows = current["return"]
            if len(rows) == 1 and isinstance(rows[0], Mapping):
                return rows[0].get("id")
            return None
        if isinstance(current, Mapping) and isinstance(current.get("result"), Mapping):
            current = current["result"]
            continue
        break
    return None


def _log_entry_is_error(row: Mapping[str, Any]) -> bool:
    severity = row.get("severity")
    return isinstance(severity, str) and ("error" in severity.casefold() or "fatal" in severity.casefold())
