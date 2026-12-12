"""Shared values and declaration helpers for closed operation families."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence


ROLE_VALIDATION_CONTRACT = "waapi-skill.role-validation/v1"
GET_INFO_URI = "ak.wwise.core.getInfo"
ReadCall = Callable[[str, Mapping[str, Any], Mapping[str, Any]], Mapping[str, Any]]


class OperationContractError(ValueError):
    """A closed operation request cannot be accepted safely."""

    def __init__(self, error_code: str, message: str, *, details: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.details = dict(details or {})

    def as_dict(self) -> dict[str, Any]:
        return {"error_code": self.error_code, "message": str(self), "details": dict(self.details)}


@dataclass(frozen=True, slots=True)
class OperationRequest:
    contract: str
    version: str
    operation: str
    arguments: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "version": self.version,
            "operation": self.operation,
            "arguments": dict(self.arguments),
        }


def json_mapping(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): json_mapping(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [json_mapping(item) for item in value]
    if isinstance(value, list):
        return [json_mapping(item) for item in value]
    return value


def object_contract(
    required: Sequence[str],
    properties: Mapping[str, Any],
    *,
    optional: Sequence[str] = (),
) -> Mapping[str, Any]:
    return {
        "type": "object",
        "required": list(required),
        "optional": list(optional),
        "additionalProperties": False,
        "properties": dict(properties),
    }


def selection_guidance(
    *,
    use_when: Sequence[str],
    avoid_when: Sequence[str] = (),
    preferred_over: Sequence[tuple[str, str]] = (),
    choose_instead: Sequence[tuple[str, str]] = (),
) -> Mapping[str, Any]:
    """Describe business-intent routing without changing execution authority."""

    return {
        "principle": (
            "Choose from the user's intended business outcome, not merely from "
            "whether this native API can encode the request."
        ),
        "use_when": tuple(use_when),
        "avoid_when": tuple(avoid_when),
        "preferred_over": tuple(
            {"target": target, "when": condition}
            for target, condition in preferred_over
        ),
        "choose_instead": tuple(
            {"target": target, "when": condition}
            for target, condition in choose_instead
        ),
    }


def _mapping_sequence(value: Any, *, field: str) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        raise OperationContractError("INVALID_ARGUMENT", f"{field} must be a JSON array.")
    if not all(isinstance(item, Mapping) for item in value):
        raise OperationContractError("INVALID_ARGUMENT", f"Every {field} item must be a JSON object.")
    return [dict(item) for item in value]
