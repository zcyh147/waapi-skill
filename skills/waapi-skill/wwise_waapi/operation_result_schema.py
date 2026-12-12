"""Verify reflected results and readbacks without upgrading a schema check into an observed effect."""

from __future__ import annotations

from typing import Any, Mapping

from .builders.common import SemanticValidationError
from .builders.schema import SchemaValidationResult, validate_semantic_result
from .operation_contracts import OperationContractError, ReadCall


def check_result(uri: str, version: str, *, execution_result, check) -> SchemaValidationResult | None:
    try:
        validation = validate_semantic_result(
            uri,
            execution_result.get("result"),
            version=version,
        )
    except SemanticValidationError as exc:
        check("WAAPI result matches the packaged reflected schema", False, exc.as_dict())
        return None
    else:
        check("WAAPI result matches the packaged reflected schema", True, validation.as_dict())
        return validation


def verify_only(*, plan, execution_result, check) -> tuple[str, str, bool]:
    uri = plan.get("uri")
    version = plan.get("version")
    if not isinstance(uri, str) or not isinstance(version, str):
        raise OperationContractError("INVALID_PREVIEW", "result-schema verification lacks uri/version.")
    validation = check_result(uri, version, execution_result=execution_result, check=check)
    # Preserve the legacy failure strength when no schema validation was returned.
    strength = "operation_specific_readback"
    if validation is not None:
        strength = "partial_reflected_schema" if validation.unresolved_refs else "complete_reflected_schema"
    return "result_schema_checked", strength, False


def verified_readback(
    uri: str, args: Mapping[str, Any], *, version: str, read_call: ReadCall, readbacks, check,
) -> Mapping[str, Any]:
    result = read_call(uri, args, {})
    if not isinstance(result, Mapping):
        raise OperationContractError(
            "INVALID_READBACK",
            f"{uri} verification result must be an object.",
            details={"actual_type": type(result).__name__},
        )
    normalized = dict(result)
    readbacks.append({"uri": uri, "args": dict(args), "options": {}, "result": normalized})
    try:
        validation = validate_semantic_result(uri, normalized, version=version)
    except SemanticValidationError as exc:
        check(f"{uri} readback matches the packaged reflected schema", False, exc.as_dict())
    else:
        check(
            f"{uri} readback matches the packaged reflected schema",
            True,
            validation.as_dict(),
        )
    return normalized
