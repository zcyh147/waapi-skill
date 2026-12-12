"""Subtree replacement boundaries shared by copies, graph writes and media import."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from . import operation_limits
from .builders.identity import OBJECT_GET_URI, ResolvedObject
from .operation_contracts import OperationContractError, ReadCall
from .operation_object_reads import (
    OBJECT_LIST_SNAPSHOT_FIELDS,
    _absolute_live_object_path,
    _is_strict_descendant_object_path,
    _valid_object_id,
)
from .operation_readbacks import (
    identity_key as _identity_key,
)
from .operation_readbacks import (
    object_rows as _rows,
)
from .operation_readbacks import (
    parent_value as _parent_value,
)
from .operation_readbacks import (
    reference_identity as _reference_identity,
)
from .operation_readbacks import (
    same_identity as _same_identity,
)

OBJECT_REPLACE_SNAPSHOT_FIELDS = ("id", "path")
OBJECT_REPLACE_MAX_SUBTREE_NODES = 128


def _capture_replace_subtree_snapshot(
    collision: ResolvedObject,
    *,
    read: ReadCall,
) -> list[dict[str, Any]]:
    result = read(
        OBJECT_GET_URI,
        {"from": {"id": [collision.object]}, "transform": [{"select": ["descendants"]}]},
        {"return": list(OBJECT_REPLACE_SNAPSHOT_FIELDS)},
    )
    descendants = _rows(result)
    return _normalize_replace_subtree_snapshot(
        [collision.row],
        descendants,
        expected_root_id=collision.object,
        expected_root_path=collision.row.get("path"),
    )


def _normalize_replace_subtree_snapshot(
    root_rows: Sequence[Mapping[str, Any]],
    descendant_rows: Sequence[Mapping[str, Any]],
    *,
    expected_root_id: Any,
    expected_root_path: Any,
) -> list[dict[str, Any]]:
    if len(root_rows) != 1:
        raise OperationContractError(
            "INVALID_READBACK",
            "The replace subtree root must resolve exactly once.",
            details={"root_rows": [dict(row) for row in root_rows]},
        )
    root_path = _absolute_live_object_path(expected_root_path, field="replace collision path")
    root_row = root_rows[0]
    if not _same_identity(root_row.get("id"), expected_root_id) or root_row.get("path") != root_path:
        raise OperationContractError(
            "IDENTITY_MISMATCH",
            "The replace subtree root changed identity while its snapshot was being captured.",
            details={
                "expected": {"id": expected_root_id, "path": root_path},
                "actual": {"id": root_row.get("id"), "path": root_row.get("path")},
            },
        )
    if len(descendant_rows) + 1 > OBJECT_REPLACE_MAX_SUBTREE_NODES:
        raise OperationContractError(
            "REPLACE_SNAPSHOT_LIMIT_EXCEEDED",
            "The existing replace subtree exceeds the complete GUID/path snapshot limit.",
            details={
                "count": len(descendant_rows) + 1,
                "limit": OBJECT_REPLACE_MAX_SUBTREE_NODES,
                "root_path": root_path,
            },
        )
    normalized = [{"id": expected_root_id, "path": root_path}]
    for index, row in enumerate(descendant_rows):
        object_id = row.get("id")
        path = row.get("path")
        if not _valid_object_id(object_id) or not isinstance(path, str):
            raise OperationContractError(
                "INVALID_READBACK",
                "Every replace subtree descendant must contain a canonical GUID and path.",
                details={"index": index, "row": dict(row)},
            )
        _absolute_live_object_path(path, field=f"replace descendant[{index}].path")
        if not _is_strict_descendant_object_path(path, root_path):
            raise OperationContractError(
                "INVALID_READBACK",
                "A replace subtree descendant was returned outside the collided root.",
                details={"index": index, "root_path": root_path, "row": dict(row)},
            )
        normalized.append({"id": object_id, "path": path})
    identity_keys = [_identity_key(row["id"]) for row in normalized]
    paths = [row["path"] for row in normalized]
    if len(identity_keys) != len(set(identity_keys)) or len(paths) != len(set(paths)):
        raise OperationContractError(
            "INVALID_READBACK",
            "The replace subtree snapshot contains duplicate GUIDs or paths.",
            details={"rows": normalized},
        )
    return [normalized[0], *sorted(normalized[1:], key=lambda row: (str(row["path"]), _identity_key(row["id"])))]


def _reject_protected_replace_boundary(target: ResolvedObject) -> None:
    row = target.row
    path = row.get("path")
    name = row.get("name")
    object_type = row.get("type")
    protected = object_type == "Project" or path in {"\\", ""} or (
        isinstance(path, str) and path.count("\\") <= 1
    ) or (
        name == "Default Work Unit" and isinstance(path, str) and path.count("\\") <= 2
    )
    if protected:
        raise OperationContractError(
            "PROTECTED_REPLACE_ROOT",
            "Project, management, and default-work-unit roots cannot bound or be removed by replacement.",
            details={"target": target.as_dict()},
        )


def _normalize_object_list_snapshot(
    rows: Sequence[Mapping[str, Any]],
    *,
    owner_id: Any,
    list_name: str,
) -> list[dict[str, Any]]:
    if len(rows) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES:
        raise OperationContractError(
            "LIST_SNAPSHOT_LIMIT_EXCEEDED",
            "The existing object list exceeds the complete snapshot limit.",
            details={
                "list": list_name,
                "count": len(rows),
                "limit": operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES,
            },
        )
    normalized: list[dict[str, Any]] = []
    identity_keys: set[str] = set()
    for index, raw_row in enumerate(rows):
        row = dict(raw_row)
        object_id = row.get("id")
        object_type = row.get("type")
        name = row.get("name")
        if (
            not _valid_object_id(object_id)
            or not isinstance(object_type, str)
            or not object_type
            or not isinstance(name, str)
        ):
            raise OperationContractError(
                "INVALID_READBACK",
                "Every object-list snapshot row must expose canonical id/name/type fields.",
                details={"list": list_name, "index": index, "row": row},
            )
        owner = _reference_identity(row.get("owner"))
        parent = _parent_value(row.get("parent"))
        if not (
            _same_identity(owner, owner_id)
            or _same_identity(parent, owner_id)
        ):
            raise OperationContractError(
                "LIST_OWNER_MISMATCH",
                "An object-list snapshot row is not owned by the reviewed target.",
                details={
                    "list": list_name,
                    "index": index,
                    "expected_owner": owner_id,
                    "owner": owner,
                    "parent": parent,
                    "row": row,
                },
            )
        identity_key = _identity_key(object_id)
        if identity_key in identity_keys:
            raise OperationContractError(
                "INVALID_READBACK",
                "An object-list snapshot contains duplicate GUIDs.",
                details={"list": list_name, "object_id": object_id},
            )
        identity_keys.add(identity_key)
        normalized.append(row)
    return sorted(normalized, key=lambda row: _identity_key(row["id"]))


def _normalize_object_identity_subtree(
    root_rows: Sequence[Mapping[str, Any]],
    descendant_rows: Sequence[Mapping[str, Any]],
    *,
    expected_root_id: Any,
) -> list[dict[str, Any]]:
    if (
        len(root_rows) != 1
        or not _same_identity(root_rows[0].get("id"), expected_root_id)
    ):
        raise OperationContractError(
            "IDENTITY_MISMATCH",
            "The object-list replacement subtree root changed during snapshot capture.",
            details={
                "expected_root_id": expected_root_id,
                "root_rows": [dict(row) for row in root_rows],
            },
        )
    rows = [dict(root_rows[0]), *(dict(row) for row in descendant_rows)]
    if len(rows) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES:
        raise OperationContractError(
            "LIST_SUBTREE_LIMIT_EXCEEDED",
            "An existing object-list member subtree exceeds the complete GUID snapshot limit.",
            details={
                "root_id": expected_root_id,
                "count": len(rows),
                "limit": operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES,
            },
        )
    identity_keys: list[str] = []
    for index, row in enumerate(rows):
        object_id = row.get("id")
        if not _valid_object_id(object_id):
            raise OperationContractError(
                "INVALID_READBACK",
                "Every object-list replacement subtree row must expose a canonical GUID.",
                details={"root_id": expected_root_id, "index": index, "row": row},
            )
        identity_keys.append(_identity_key(object_id))
    if len(identity_keys) != len(set(identity_keys)):
        raise OperationContractError(
            "INVALID_READBACK",
            "An object-list replacement subtree snapshot contains duplicate GUIDs.",
            details={"root_id": expected_root_id, "rows": rows},
        )
    return [rows[0], *sorted(rows[1:], key=lambda row: _identity_key(row["id"]))]


def _capture_object_list_replace_subtrees(
    rows: Sequence[Mapping[str, Any]],
    *,
    read: ReadCall,
) -> list[dict[str, Any]]:
    snapshots: list[dict[str, Any]] = []
    total_nodes = 0
    for index, row in enumerate(rows):
        root_id = row.get("id")
        root_result = read(
            OBJECT_GET_URI,
            {"from": {"id": [root_id]}},
            {"return": list(OBJECT_LIST_SNAPSHOT_FIELDS)},
        )
        descendants_result = read(
            OBJECT_GET_URI,
            {
                "from": {"id": [root_id]},
                "transform": [{"select": ["descendants"]}],
            },
            {"return": list(OBJECT_LIST_SNAPSHOT_FIELDS)},
        )
        subtree = _normalize_object_identity_subtree(
            _rows(root_result),
            _rows(descendants_result),
            expected_root_id=root_id,
        )
        total_nodes += len(subtree)
        if total_nodes > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES:
            raise OperationContractError(
                "LIST_SUBTREE_LIMIT_EXCEEDED",
                "The combined object-list replacement forest exceeds the complete GUID snapshot limit.",
                details={
                    "member_index": index,
                    "count": total_nodes,
                    "limit": operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES,
                },
            )
        snapshots.append(
            {
                "root_id": root_id,
                "fields": list(OBJECT_LIST_SNAPSHOT_FIELDS),
                "rows": subtree,
            }
        )
    return snapshots
