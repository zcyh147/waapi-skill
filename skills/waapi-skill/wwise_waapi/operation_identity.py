"""Closed mutation selectors and exact, preview-local identity resolution."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from .builders.identity import (
    OBJECT_GET_URI,
    ObjectIdentity,
    plan_object_resolution,
    ResolvedObject,
)
from .canonical import canonical_json_bytes
from .operation_contracts import OperationContractError, ReadCall
from .operation_readbacks import object_rows as _rows, same_identity as _same_identity
from .waql import quote_waql_literal


IDENTITY_RETURN_FIELDS = ("id", "name", "type", "path", "parent", "notes")
DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH = 4096
DIRECT_CHILD_MAX_TYPE_LENGTH = 128
EXACT_TYPE_NAME_MAX_NAME_LENGTH = 255
_EXACT_TYPE_NAME_TYPE_TOKEN = re.compile(r"^[A-Za-z0-9_.]+$")
_ID_IDENTITY_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["kind", "value"],
    "additionalProperties": False,
    "properties": {"kind": {"const": "id"}, "value": {"type": ["string", "integer"]}},
}
_PATH_IDENTITY_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["kind", "value"],
    "additionalProperties": False,
    "properties": {"kind": {"const": "path"}, "value": {"type": "string", "pattern": r"^\\"}},
}
_EXACT_TYPE_NAME_IDENTITY_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["kind", "type", "name"],
    "additionalProperties": False,
    "properties": {
        "kind": {"const": "exact-type-name"},
        "type": {
            "type": "string",
            "minLength": 1,
            "maxLength": DIRECT_CHILD_MAX_TYPE_LENGTH,
            "pattern": _EXACT_TYPE_NAME_TYPE_TOKEN.pattern,
            "description": "Exact Wwise type token used in a Gateway-owned WAQL source.",
        },
        "name": {
            "type": "string",
            "minLength": 1,
            "maxLength": EXACT_TYPE_NAME_MAX_NAME_LENGTH,
            "description": "Exact global object name; live resolution must return exactly one row.",
        },
    },
    "description": (
        "Resolve exactly one globally named object of one exact type. "
        "The Gateway constructs the bounded WAQL selector; caller-authored WAQL is not accepted."
    ),
}
_DIRECT_CHILD_PARENT_ID_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["kind", "value"],
    "additionalProperties": False,
    "properties": {
        "kind": {"const": "id"},
        "value": {
            "oneOf": [
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH,
                },
                {"type": "integer"},
            ]
        },
    },
}
_DIRECT_CHILD_PARENT_PATH_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["kind", "value"],
    "additionalProperties": False,
    "properties": {
        "kind": {"const": "path"},
        "value": {
            "type": "string",
            "pattern": r"^\\",
            "maxLength": DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH,
        },
    },
}
_DIRECT_CHILD_IDENTITY_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["kind", "parent", "type"],
    "additionalProperties": False,
    "properties": {
        "kind": {"const": "direct-child"},
        "parent": {
            "description": (
                "Closed id or path identity. The Gateway resolves it live, "
                "then constructs the bounded direct-child selector."
            ),
            "oneOf": [
                _DIRECT_CHILD_PARENT_ID_SCHEMA,
                _DIRECT_CHILD_PARENT_PATH_SCHEMA,
            ],
        },
        "type": {
            "type": "string",
            "minLength": 1,
            "maxLength": DIRECT_CHILD_MAX_TYPE_LENGTH,
            "description": "Exact Wwise type token for the one required direct child.",
        },
    },
    "description": (
        "Resolve exactly one direct child of the closed parent by exact type. "
        "No caller-authored WAQL is accepted by this identity kind."
    ),
}
IDENTITY_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "oneOf": [
        _ID_IDENTITY_SCHEMA,
        _PATH_IDENTITY_SCHEMA,
        _EXACT_TYPE_NAME_IDENTITY_SCHEMA,
        _DIRECT_CHILD_IDENTITY_SCHEMA,
        {
            "type": "object",
            "required": ["kind", "name", "type", "parent"],
            "additionalProperties": False,
            "properties": {
                "kind": {"const": "scoped-name"},
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": EXACT_TYPE_NAME_MAX_NAME_LENGTH,
                    "description": "Exact object name below the one closed parent.",
                },
                "type": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": DIRECT_CHILD_MAX_TYPE_LENGTH,
                    "pattern": _EXACT_TYPE_NAME_TYPE_TOKEN.pattern,
                    "description": "Exact Wwise type token below the one closed parent.",
                },
                "parent": {
                    "description": "Closed id or path identity; live-resolved before preview.",
                    "oneOf": [
                        _DIRECT_CHILD_PARENT_ID_SCHEMA,
                        _DIRECT_CHILD_PARENT_PATH_SCHEMA,
                    ],
                },
            },
            "description": (
                "Resolve exactly one direct child by exact type and name below one closed parent. "
                "The Gateway constructs the bounded selector; caller-authored WAQL is not accepted."
            ),
        },
    ]
}


def _resolve_identity(
    payload: Any,
    *,
    role: str,
    read: ReadCall,
    identity_cache: dict[bytes, ResolvedObject] | None = None,
) -> ResolvedObject:
    if not isinstance(payload, Mapping):
        raise OperationContractError("INVALID_IDENTITY", f"{role} identity must be a JSON object.")
    cache_key: bytes | None = None
    if identity_cache is not None:
        try:
            cache_key = canonical_json_bytes(dict(payload))
        except (TypeError, ValueError) as exc:
            raise OperationContractError(
                "INVALID_IDENTITY",
                f"{role} identity is not canonical JSON.",
            ) from exc
        cached = identity_cache.get(cache_key)
        if cached is not None:
            return cached
    kind = payload.get("kind")
    direct_child_parent: ResolvedObject | None = None
    direct_child_type: str | None = None
    scoped_name_parent: ResolvedObject | None = None
    if kind == "id":
        _require_exact_keys(payload, required=("kind", "value"), context=f"{role} identity")
        value = payload.get("value")
        if isinstance(value, bool) or not isinstance(value, (str, int)) or (isinstance(value, str) and not value.strip()):
            raise OperationContractError("INVALID_IDENTITY", f"{role} id value must be a non-empty string or integer.")
        identity = ObjectIdentity(id=value)
        args = {"from": {"id": [value]}}
    elif kind == "path":
        _require_exact_keys(payload, required=("kind", "value"), context=f"{role} identity")
        value = payload.get("value")
        if not isinstance(value, str) or not value.startswith("\\"):
            raise OperationContractError("INVALID_IDENTITY", f"{role} path must start with a backslash.")
        identity = ObjectIdentity(path=value)
        args = {"from": {"path": [value]}}
    elif kind == "exact-type-name":
        _validate_exact_type_name_identity_payload(payload, role=role)
        object_type = str(payload["type"])
        name = str(payload["name"])
        query = (
            f"from type {object_type} where name = "
            f"{quote_waql_literal(name)} take 2"
        )
        identity = ObjectIdentity(waql=query)
        args = {"waql": query}
    elif kind == "direct-child":
        _validate_direct_child_identity_payload(payload, role=role)
        parent_payload = payload["parent"]
        assert isinstance(parent_payload, Mapping)
        direct_child_parent = _resolve_identity(
            parent_payload,
            role=f"{role}.parent",
            read=read,
            identity_cache=identity_cache,
        )
        direct_child_type = str(payload["type"])
        parent_literal = str(parent_payload["value"])
        try:
            query = (
                f"from object {quote_waql_literal(parent_literal)} "
                f"select children where type = "
                f"{quote_waql_literal(direct_child_type)} take 2"
            )
        except ValueError as exc:
            raise OperationContractError(
                "INVALID_IDENTITY",
                f"{role} direct-child identity contains an unsupported WAQL literal.",
                details={
                    "role": role,
                    "boundary": "packaged-waql-literal-evidence",
                },
            ) from exc
        identity = ObjectIdentity(waql=query)
        args = {"waql": query}
    elif kind == "scoped-name":
        _validate_scoped_name_identity_payload(payload, role=role)
        parent_payload = payload["parent"]
        assert isinstance(parent_payload, Mapping)
        scoped_name_parent = _resolve_identity(
            parent_payload,
            role=f"{role}.parent",
            read=read,
            identity_cache=identity_cache,
        )
        name = str(payload["name"])
        object_type = str(payload["type"])
        identity = ObjectIdentity(
            name=name,
            type=object_type,
            parent=str(scoped_name_parent.object),
        )
        planned = plan_object_resolution(identity, destructive_use=True)
        args = dict(planned.readback_plan.args)  # type: ignore[union-attr]
        scoped_query = args.get("waql")
        if not isinstance(scoped_query, str) or not scoped_query:
            raise OperationContractError(
                "INVALID_IDENTITY",
                f"{role} scoped-name identity did not produce a bounded selector.",
            )
        args["waql"] = f"{scoped_query} take 2"
    else:
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} identity kind must be id, path, exact-type-name, direct-child, or scoped-name.",
            details={"kind": kind},
        )
    result = read(OBJECT_GET_URI, args, {"return": list(IDENTITY_RETURN_FIELDS)})
    rows = _rows(result)
    if len(rows) != 1:
        raise OperationContractError(
            "AMBIGUOUS_IDENTITY",
            f"{role} identity must resolve live to exactly one object.",
            details={"role": role, "identity": dict(payload), "row_count": len(rows), "rows": rows},
        )
    row = rows[0]
    object_id = row.get("id")
    if isinstance(object_id, bool) or not isinstance(object_id, (str, int)):
        raise OperationContractError("INVALID_READBACK", f"{role} live row must contain a canonical id.", details={"row": row})
    if kind == "id" and not _same_identity(object_id, payload.get("value")):
        raise OperationContractError("IDENTITY_MISMATCH", f"{role} live GUID does not match the request.", details={"row": row})
    if kind == "path" and row.get("path") != payload.get("value"):
        raise OperationContractError("IDENTITY_MISMATCH", f"{role} live path does not match the request.", details={"row": row})
    if kind == "exact-type-name" and (
        row.get("name") != payload.get("name")
        or row.get("type") != payload.get("type")
    ):
        raise OperationContractError(
            "IDENTITY_MISMATCH",
            f"{role} live name/type does not exactly match the request.",
            details={
                "expected_name": payload.get("name"),
                "expected_type": payload.get("type"),
                "actual_name": row.get("name"),
                "actual_type": row.get("type"),
                "row": row,
            },
        )
    if kind == "scoped-name":
        assert scoped_name_parent is not None
        if (
            row.get("name") != payload.get("name")
            or row.get("type") != payload.get("type")
        ):
            raise OperationContractError(
                "IDENTITY_MISMATCH",
                f"{role} live scoped name/type does not exactly match the request.",
                details={
                    "expected_name": payload.get("name"),
                    "expected_type": payload.get("type"),
                    "actual_name": row.get("name"),
                    "actual_type": row.get("type"),
                    "row": row,
                },
            )
        parent_match = _direct_child_parent_relationship_matches(
            row,
            scoped_name_parent,
        )
        if parent_match is not True:
            raise OperationContractError(
                "IDENTITY_MISMATCH",
                f"{role} live scoped object is not proven to be a direct child of the resolved parent.",
                details={
                    "expected_parent": scoped_name_parent.as_dict(),
                    "actual_parent": row.get("parent"),
                    "row": row,
                },
            )
    if kind == "direct-child":
        assert direct_child_type is not None and direct_child_parent is not None
        if row.get("type") != direct_child_type:
            raise OperationContractError(
                "IDENTITY_MISMATCH",
                f"{role} live direct child type does not exactly match the request.",
                details={
                    "expected_type": direct_child_type,
                    "actual_type": row.get("type"),
                    "row": row,
                },
            )
        parent_match = _direct_child_parent_relationship_matches(
            row,
            direct_child_parent,
        )
        if parent_match is False:
            raise OperationContractError(
                "IDENTITY_MISMATCH",
                f"{role} live object is not a direct child of the resolved parent.",
                details={
                    "expected_parent": direct_child_parent.as_dict(),
                    "actual_parent": row.get("parent"),
                    "row": row,
                },
            )
    resolved = ResolvedObject(
        identity=identity,
        object=object_id,
        resolution=f"live-{kind}",
        row=row,
    )
    if identity_cache is not None and cache_key is not None:
        identity_cache[cache_key] = resolved
    return resolved


def _validate_identity_payload_shape(payload: Any, *, role: str) -> None:
    if not isinstance(payload, Mapping):
        raise OperationContractError("INVALID_IDENTITY", f"{role} identity must be a JSON object.")
    kind = payload.get("kind")
    if kind in {"id", "path"}:
        _require_exact_keys(payload, required=("kind", "value"), context=f"{role} identity")
        return
    if kind == "exact-type-name":
        _validate_exact_type_name_identity_payload(payload, role=role)
        return
    if kind == "direct-child":
        _validate_direct_child_identity_payload(payload, role=role)
        return
    if kind == "scoped-name":
        _validate_scoped_name_identity_payload(payload, role=role)
        return
    raise OperationContractError(
        "INVALID_IDENTITY",
        f"{role} identity kind must be id, path, exact-type-name, direct-child, or scoped-name.",
        details={"kind": kind},
    )


def _validate_exact_type_name_identity_payload(
    payload: Mapping[str, Any],
    *,
    role: str,
) -> None:
    _require_exact_keys(
        payload,
        required=("kind", "type", "name"),
        context=f"{role} identity",
    )
    object_type = payload.get("type")
    if (
        not isinstance(object_type, str)
        or not object_type
        or object_type != object_type.strip()
        or len(object_type) > DIRECT_CHILD_MAX_TYPE_LENGTH
        or _EXACT_TYPE_NAME_TYPE_TOKEN.fullmatch(object_type) is None
    ):
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} exact-type-name type must be one bounded Wwise type token.",
            details={
                "role": role,
                "limit": DIRECT_CHILD_MAX_TYPE_LENGTH,
                "accepted": _EXACT_TYPE_NAME_TYPE_TOKEN.pattern,
            },
        )
    name = payload.get("name")
    if (
        not isinstance(name, str)
        or not name
        or name != name.strip()
        or len(name) > EXACT_TYPE_NAME_MAX_NAME_LENGTH
        or "\\" in name
    ):
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} exact-type-name name must be one bounded exact object name.",
            details={
                "role": role,
                "limit": EXACT_TYPE_NAME_MAX_NAME_LENGTH,
            },
        )
    try:
        quote_waql_literal(name)
    except ValueError as exc:
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} exact-type-name name is outside the packaged WAQL literal boundary.",
            details={
                "role": role,
                "boundary": "packaged-waql-literal-evidence",
            },
        ) from exc


def _validate_scoped_name_identity_payload(
    payload: Mapping[str, Any],
    *,
    role: str,
) -> None:
    _require_exact_keys(
        payload,
        required=("kind", "name", "type", "parent"),
        context=f"{role} identity",
    )
    object_type = payload.get("type")
    if (
        not isinstance(object_type, str)
        or not object_type
        or object_type != object_type.strip()
        or len(object_type) > DIRECT_CHILD_MAX_TYPE_LENGTH
        or _EXACT_TYPE_NAME_TYPE_TOKEN.fullmatch(object_type) is None
    ):
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} scoped-name type must be one bounded Wwise type token.",
            details={
                "role": role,
                "limit": DIRECT_CHILD_MAX_TYPE_LENGTH,
                "accepted": _EXACT_TYPE_NAME_TYPE_TOKEN.pattern,
            },
        )
    name = payload.get("name")
    if (
        not isinstance(name, str)
        or not name
        or name != name.strip()
        or len(name) > EXACT_TYPE_NAME_MAX_NAME_LENGTH
        or "\\" in name
    ):
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} scoped-name name must be one bounded exact object name.",
            details={
                "role": role,
                "limit": EXACT_TYPE_NAME_MAX_NAME_LENGTH,
            },
        )
    parent = payload.get("parent")
    if not isinstance(parent, Mapping) or parent.get("kind") not in {"id", "path"}:
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} scoped-name parent must be an id or path identity.",
        )
    _require_exact_keys(
        parent,
        required=("kind", "value"),
        context=f"{role}.parent identity",
    )
    parent_value = parent.get("value")
    if parent.get("kind") == "id":
        if (
            isinstance(parent_value, bool)
            or not isinstance(parent_value, (str, int))
            or (
                isinstance(parent_value, str)
                and (
                    not parent_value.strip()
                    or len(parent_value) > DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH
                )
            )
        ):
            raise OperationContractError(
                "INVALID_IDENTITY",
                f"{role} scoped-name parent id must be a bounded non-empty string or integer.",
                details={"limit": DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH},
            )
    elif (
        not isinstance(parent_value, str)
        or not parent_value.startswith("\\")
        or len(parent_value) > DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH
    ):
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} scoped-name parent path must be a bounded absolute Wwise path.",
            details={"limit": DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH},
        )
    try:
        quote_waql_literal(name)
        quote_waql_literal(str(parent_value))
    except ValueError as exc:
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} scoped-name identity contains an unsupported WAQL literal.",
            details={
                "role": role,
                "boundary": "packaged-waql-literal-evidence",
            },
        ) from exc


def _validate_direct_child_identity_payload(
    payload: Mapping[str, Any],
    *,
    role: str,
) -> None:
    _require_exact_keys(
        payload,
        required=("kind", "parent", "type"),
        context=f"{role} identity",
    )
    parent = payload.get("parent")
    if not isinstance(parent, Mapping) or parent.get("kind") not in {"id", "path"}:
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} direct-child parent must be an id or path identity.",
        )
    _require_exact_keys(
        parent,
        required=("kind", "value"),
        context=f"{role}.parent identity",
    )
    parent_value = parent.get("value")
    if parent.get("kind") == "id":
        if (
            isinstance(parent_value, bool)
            or not isinstance(parent_value, (str, int))
            or (
                isinstance(parent_value, str)
                and (
                    not parent_value.strip()
                    or len(parent_value) > DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH
                )
            )
        ):
            raise OperationContractError(
                "INVALID_IDENTITY",
                f"{role} direct-child parent id must be a bounded non-empty string or integer.",
                details={
                    "limit": DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH,
                },
            )
    else:
        if (
            not isinstance(parent_value, str)
            or not parent_value.startswith("\\")
            or len(parent_value) > DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH
        ):
            raise OperationContractError(
                "INVALID_IDENTITY",
                f"{role} direct-child parent path must be a bounded absolute Wwise path.",
                details={
                    "limit": DIRECT_CHILD_MAX_PARENT_LITERAL_LENGTH,
                },
            )
    object_type = payload.get("type")
    if (
        not isinstance(object_type, str)
        or not object_type
        or object_type != object_type.strip()
        or len(object_type) > DIRECT_CHILD_MAX_TYPE_LENGTH
    ):
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} direct-child type must be one bounded exact Wwise type token.",
            details={"limit": DIRECT_CHILD_MAX_TYPE_LENGTH},
        )
    try:
        quote_waql_literal(str(parent_value))
        quote_waql_literal(object_type)
    except ValueError as exc:
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role} direct-child identity contains an unsupported WAQL literal.",
            details={
                "role": role,
                "boundary": "packaged-waql-literal-evidence",
            },
        ) from exc


def _require_exact_keys(
    payload: Mapping[str, Any],
    *,
    required: Sequence[str],
    optional: Sequence[str] = (),
    context: str,
) -> None:
    actual = set(payload)
    required_set = set(required)
    allowed = required_set | set(optional)
    missing = sorted(required_set - actual)
    unknown = sorted(actual - allowed)
    if missing or unknown:
        raise OperationContractError(
            "INVALID_REQUEST",
            f"{context} fields do not match the closed JSON contract.",
            details={"missing_fields": missing, "unknown_fields": unknown, "allowed_fields": sorted(allowed)},
        )


def _direct_child_parent_relationship_matches(
    child_row: Mapping[str, Any],
    parent: ResolvedObject,
) -> bool | None:
    """Prove a direct-child row's parent when canonical readback permits it."""

    actual = child_row.get("parent")
    if isinstance(actual, Mapping):
        checked = False
        for field_name, expected in (
            ("id", parent.object),
            ("path", parent.row.get("path")),
        ):
            value = actual.get(field_name)
            if value is None or expected is None:
                continue
            checked = True
            if not _same_identity(value, expected):
                return False
        if checked:
            return True
    elif isinstance(actual, (str, int)) and not isinstance(actual, bool):
        expected_values = (
            parent.object,
            parent.row.get("id"),
            parent.row.get("path"),
        )
        return any(
            expected is not None and _same_identity(actual, expected)
            for expected in expected_values
        )

    child_path = child_row.get("path")
    parent_path = parent.row.get("path")
    if isinstance(child_path, str) and isinstance(parent_path, str):
        separator = "" if parent_path.endswith("\\") else "\\"
        relative = child_path.removeprefix(f"{parent_path}{separator}")
        if relative != child_path:
            return bool(relative) and "\\" not in relative
    return None
