"""Decode object rows and compare canonical identities across operation families."""

from __future__ import annotations

from typing import Any, Mapping

from .operation_contracts import OperationContractError


def object_rows(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    values = result.get("return")
    if not isinstance(values, list):
        raise OperationContractError(
            "INVALID_READBACK",
            "object.get result must contain a return array.",
            details={"result": dict(result)},
        )
    if not all(isinstance(row, Mapping) for row in values):
        raise OperationContractError(
            "INVALID_READBACK",
            "object.get return must contain only object rows.",
            details={"result": dict(result)},
        )
    return [dict(row) for row in values]


def parent_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return value.get("id") or value.get("path") or value.get("name")
    return value


def field_value(row: Mapping[str, Any], field_name: str) -> Any:
    for key in (field_name, f"@{field_name}", f"@@{field_name}"):
        if key in row:
            return row[key]
    return None


def reference_identity(value: Any) -> Any:
    if isinstance(value, Mapping):
        return value.get("id") or value.get("object") or value.get("path")
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return value
    return None


def identity_key(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)) or value == "":
        raise OperationContractError("INVALID_READBACK", "A canonical object identity is required.", details={"value": value})
    return str(value).casefold()


def same_identity(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return left is right
    return str(left).casefold() == str(right).casefold()
