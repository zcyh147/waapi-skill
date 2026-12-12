"""Bounded project language inventory and construction language selection."""

from __future__ import annotations

from typing import Any, Mapping

from .builders.common import SemanticValidationError
from .builders.identity import OBJECT_GET_URI
from .builders.schema import validate_semantic_result
from .canonical import canonical_json_bytes
from .host_paths import HostPathError, localize_waapi_host_path
from .operation_contracts import json_mapping as _json_mapping, OperationContractError, ReadCall
from . import operation_limits
from .operation_object_reads import _valid_object_id
from .operation_readbacks import object_rows as _rows, same_identity as _same_identity
from .operation_soundbank import parse_wwise_2021_language_inventory, SoundBankContractError


GET_PROJECT_INFO_URI = "ak.wwise.core.getProjectInfo"


def _normalize_import_language_rows(value: Any, *, authority: str) -> list[dict[str, str]]:
    if not isinstance(value, list) or not value or len(value) > 64:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "The live Project language inventory must be a non-empty bounded array.",
            details={"authority": authority, "count": len(value) if isinstance(value, list) else None},
        )
    rows: list[dict[str, str]] = []
    seen_names: set[str] = set()
    seen_ids: set[str] = set()
    for index, raw in enumerate(value):
        if not isinstance(raw, Mapping):
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "Every live Project language row must be an object.",
                details={"authority": authority, "index": index},
            )
        name = raw.get("name")
        language_id = raw.get("id")
        if (
            not isinstance(name, str)
            or not name
            or name != name.strip()
            or not isinstance(language_id, str)
            or not language_id
        ):
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "Every live Project language row requires an exact non-empty name and ID.",
                details={"authority": authority, "index": index, "row": dict(raw)},
            )
        name_key = name.casefold()
        id_key = language_id.casefold()
        if name_key in seen_names or id_key in seen_ids:
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "Live Project language names and IDs must be unique.",
                details={"authority": authority, "index": index, "row": dict(raw)},
            )
        seen_names.add(name_key)
        seen_ids.add(id_key)
        rows.append({"id": language_id, "name": name})
    return sorted(rows, key=lambda row: (row["name"].casefold(), row["id"].casefold()))


def _bounded_language_choice_details(details, *, byte_budget):
    bounded = {**details, "available": list(details["available"])}
    while True:
        bounded["available_returned"] = len(bounded["available"])
        bounded["available_truncated"] = bounded["available_returned"] < bounded["available_total"]
        if bounded["available_truncated"]:
            # Exact live Language type selections disclose bounded query/result
            # continuations; status deliberately omits this inventory.
            bounded["language_discovery"] = {"available": True, "source": "metadata_types_exact_Language", "membership_bound": 1000, "follow": "query_command_then_result_detail_next_command"}
        if len(canonical_json_bytes(bounded)) <= byte_budget:
            return bounded
        if not bounded["available"]:
            return None
        bounded["available"].pop()


def _select_construction_language(inventory, requested):
    rows = [row for row in inventory["languages"]
            if row["name"] == requested or (_valid_object_id(requested) and _same_identity(row["id"], requested))]
    if len(rows) != 1 or not _valid_object_id(rows[0]["id"]):
        details = _bounded_language_choice_details({"field": "language", "requested": requested, "matches": rows,
            "available": inventory["languages"], "available_total": len(inventory["languages"])},
            byte_budget=operation_limits.MAX_OBJECT_SET_BATCH_CHECK_REPAIR_BYTES)
        raise OperationContractError("UNKNOWN_PROJECT_LANGUAGE", "Requested language must select one live Project Language by exact name or GUID.",
            details=details)
    return dict(rows[0])


def _read_import_language_inventory(version: str, *, read: ReadCall) -> dict[str, Any]:
    if version == "2021.1":
        query = "from type Project take 2"
        options = {"return": ["id", "name", "type", "path", "filePath", "workunitIsDirty"]}
        result = read(OBJECT_GET_URI, {"waql": query}, options)
        rows = _rows(result)
        if len(rows) != 1 or rows[0].get("type") != "Project" or rows[0].get("path") != "\\":
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "Wwise 2021.1 import language validation requires the unique live Project root.",
                details={"query": query, "rows": rows},
            )
        row = rows[0]
        project_file = _localize_waapi_file_path(row.get("filePath"))
        try:
            inventory = parse_wwise_2021_language_inventory(
                project_file,
                live_project_id=row.get("id"),
                live_project_name=row.get("name"),
                workunit_is_dirty=row.get("workunitIsDirty"),
            )
        except SoundBankContractError as exc:
            raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        languages = _normalize_import_language_rows(
            inventory.get("languages"),
            authority="waapi_object_get_filePath_plus_hashed_wproj_language_list",
        )
        return {
            "authority": "waapi_object_get_filePath_plus_hashed_wproj_language_list",
            "project": {"id": row.get("id"), "name": row.get("name"), "path": row.get("path")},
            "languages": languages,
            "wproj_inventory": _json_mapping(inventory),
        }

    result = read(GET_PROJECT_INFO_URI, {}, {})
    try:
        validate_semantic_result(GET_PROJECT_INFO_URI, result, version=version)
    except SemanticValidationError as exc:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "core.getProjectInfo did not match the packaged versioned result schema.",
            details=exc.as_dict(),
        ) from exc
    languages = _normalize_import_language_rows(result.get("languages"), authority="waapi_getProjectInfo")
    project = {
        key: result.get(key)
        for key in ("id", "name", "path")
        if result.get(key) is not None
    }
    return {
        "authority": "waapi_getProjectInfo",
        "project": project,
        "languages": languages,
    }


def _localize_waapi_file_path(
    value: Any,
    *,
    field: str = "live Project filePath",
) -> str:
    try:
        return localize_waapi_host_path(value)
    except HostPathError as exc:
        details: dict[str, Any] = {field: value, "reason": str(exc)}
        details.update(exc.details)
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            f"{field} is not a safe local filesystem path: {exc}",
            details=details,
        ) from exc
