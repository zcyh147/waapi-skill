"""Bounded identity evidence for named operations and reviewed manifest calls."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .builders.identity import OBJECT_GET_URI
from .operation_contracts import OperationContractError, ReadCall
from .operation_identity import IDENTITY_RETURN_FIELDS
from .operation_object_reads import _bounded_multi_identity_read
from .operation_readbacks import (
    identity_key as _identity_key,
    parent_value as _parent_value,
    same_identity as _same_identity,
)


def snapshots(roles: Mapping[str, Any]) -> list[tuple[str, Any, Mapping[str, Any]]]:
    """Validate every role and identity before issuing the single bounded read."""
    role_snapshots: list[tuple[str, Any, Mapping[str, Any]]] = []
    for role, snapshot_value in roles.items():
        if not isinstance(snapshot_value, Mapping):
            raise OperationContractError("INVALID_PREVIEW", f"Resolved role {role!r} is malformed.")
        object_id = snapshot_value.get("object")
        expected_row = snapshot_value.get("row")
        if object_id is None or not isinstance(expected_row, Mapping):
            raise OperationContractError("INVALID_PREVIEW", f"Resolved role {role!r} lacks object/row evidence.")
        _identity_key(object_id)
        role_snapshots.append((str(role), object_id, expected_row))
    return role_snapshots


def read_batch(
    role_snapshots, *, fields: Sequence[str], read_call: ReadCall, assertions, readbacks,
    context: str, assertion_name: str,
) -> dict[str, Any]:
    role_batch = _bounded_multi_identity_read(
        [object_id for _, object_id, _ in role_snapshots],
        fields=fields,
        read=read_call,
        context=context,
    )
    readbacks.append(
        {
            "role": "resolved-roles",
            "roles": [role for role, _, _ in role_snapshots],
            "uri": OBJECT_GET_URI,
            "args": role_batch["args"],
            "options": role_batch["options"],
            "result": role_batch["result"],
        }
    )
    assertions.append(
        {
            "name": assertion_name,
            "passed": role_batch["exact"],
            "evidence": {
                "requested_unique_ids": role_batch["args"]["from"]["id"],
                "missing_ids": role_batch["missing_ids"],
                "duplicate_ids": role_batch["duplicate_ids"],
                "extra_rows": role_batch["extra_rows"],
                "malformed_rows": role_batch["malformed_rows"],
            },
        }
    )
    return role_batch


def guard(roles, *, pre_state, read_call: ReadCall, assertions, readbacks) -> bool:
    """Only an exact batch permits per-role comparisons and dependent checks."""
    role_snapshots = snapshots(roles)
    if not role_snapshots:
        return True
    check_class = isinstance(pre_state, Mapping) and "source_transfer_parent_guard" in pre_state
    short_id_roles = {str(role) for role, snapshot in roles.items() if snapshot.get("resolution") == "live-short-id"}
    role_fields = list(IDENTITY_RETURN_FIELDS)
    if check_class:
        role_fields.append("classId")
    if short_id_roles:
        role_fields.append("shortId")
    role_batch = read_batch(
        role_snapshots, fields=role_fields, read_call=read_call, assertions=assertions,
        readbacks=readbacks, context="Prepared role validation",
        assertion_name="resolved role GUID batch is exact",
    )
    if not role_batch["exact"]:
        return False

    for role, object_id, expected_row in role_snapshots:
        rows = role_batch["rows_by_key"].get(_identity_key(object_id), [])
        assertions.append(
            {
                "name": f"{role} resolves exactly once",
                "passed": len(rows) == 1,
                "evidence": rows,
            }
        )
        if len(rows) != 1:
            continue
        actual = rows[0]
        comparison_fields = (*IDENTITY_RETURN_FIELDS, "shortId") if role in short_id_roles else IDENTITY_RETURN_FIELDS
        if check_class:
            comparison_fields = (*comparison_fields, "classId")
        for field_name in comparison_fields:
            if field_name not in expected_row:
                continue
            expected = _parent_value(expected_row.get(field_name)) if field_name == "parent" else expected_row.get(field_name)
            observed = _parent_value(actual.get(field_name)) if field_name == "parent" else actual.get(field_name)
            unchanged = observed == expected
            if field_name in {"id", "parent"}:
                unchanged = _same_identity(observed, expected)
            elif field_name in {"shortId", "classId"}:
                unchanged = type(observed) is int and observed == expected
            assertions.append(
                {
                    "name": f"{role}.{field_name} unchanged",
                    "passed": unchanged,
                    "evidence": {"expected": expected, "actual": observed},
                }
            )
    return True
