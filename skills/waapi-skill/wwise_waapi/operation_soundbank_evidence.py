"""Bind SoundBank input proofs and bounded typed-name observations."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .operation_contracts import OperationContractError, ReadCall
from .operation_identity import IDENTITY_RETURN_FIELDS
from .operation_object_reads import _valid_object_id
from .operation_readbacks import object_rows as _rows


def _read_named_type_rows(
    object_type: str,
    name: str,
    *,
    read: ReadCall,
    take: int,
) -> tuple[str, list[dict[str, Any]]]:
    allowed_types = {"Project", "SoundBank", "Conversion", "Event", "DialogueEvent", "AuxBus", "Effect"}
    if object_type not in allowed_types or not isinstance(take, int) or take < 1 or take > 257:
        raise OperationContractError("INVALID_PREVIEW", "Closed typed-name query parameters are invalid.")
    encoded_name = json.dumps(name, ensure_ascii=False)
    query = f"from type {object_type} where name = {encoded_name} take {take}"
    result = read(OBJECT_GET_URI, {"waql": query}, {"return": list(IDENTITY_RETURN_FIELDS)})
    return query, _rows(result)


def _resolved_waql_row(query: str, row: Mapping[str, Any]) -> ResolvedObject:
    object_id = row.get("id")
    if not _valid_object_id(object_id):
        raise OperationContractError("INVALID_READBACK", "A typed-name readback row lacks a canonical GUID.")
    return ResolvedObject(
        identity=ObjectIdentity(waql=query),
        object=object_id,
        resolution="live-waql",
        row=dict(row),
    )


def _soundbank_input_file_proofs(
    plan: Mapping[str, Any],
    *,
    include_project: bool,
) -> list[Mapping[str, Any]]:
    project_context = plan.get("project_context")
    project_proof = project_context.get("project_file_proof") if isinstance(project_context, Mapping) else None
    project_seal = project_proof.get("proof_sha256") if isinstance(project_proof, Mapping) else None
    found: list[Mapping[str, Any]] = []
    seen: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, Mapping):
            if value.get("contract") == "waapi-skill.regular-file-proof/v1":
                seal = value.get("proof_sha256")
                if not isinstance(seal, str):
                    raise OperationContractError("INVALID_PREVIEW", "A SoundBank file proof lacks its SHA-256 seal.")
                if seal not in seen and (include_project or seal != project_seal):
                    seen.add(seal)
                    found.append(value)
                return
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(plan)
    return found


def _artifact_candidate_evidence(
    value: Any,
    before_snapshots: Sequence[Mapping[str, Any]],
    after_snapshots: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    if not isinstance(value, str):
        return {"path": value, "after_nonempty": False, "created_or_modified": False, "error": "candidate path is not a string"}
    candidate = Path(value).resolve(strict=False)
    matches: list[tuple[int, Path, Mapping[str, Any], Mapping[str, Any]]] = []
    for index, before in enumerate(before_snapshots):
        if index >= len(after_snapshots):
            continue
        after = after_snapshots[index]
        if not isinstance(after, Mapping):
            continue
        root_value = before.get("resolved_root", before.get("root"))
        if not isinstance(root_value, str):
            continue
        root = Path(root_value).resolve(strict=False)
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        matches.append((len(root.parts), root, before, after))
    if not matches:
        return {
            "path": str(candidate),
            "after_nonempty": False,
            "created_or_modified": False,
            "error": "candidate is not represented by a reviewed artifact snapshot",
        }
    _, root, before, after = max(matches, key=lambda item: item[0])
    relative = candidate.relative_to(root).as_posix()

    def row(snapshot: Mapping[str, Any]) -> Mapping[str, Any] | None:
        files = snapshot.get("files")
        if not isinstance(files, list):
            return None
        for item in files:
            if isinstance(item, Mapping) and item.get("path") == relative:
                return item
        return None

    before_row = row(before)
    after_row = row(after)
    nonempty = bool(after_row and isinstance(after_row.get("size"), int) and after_row["size"] > 0)
    changed = bool(
        after_row
        and (
            before_row is None
            or before_row.get("size") != after_row.get("size")
            or before_row.get("sha256") != after_row.get("sha256")
        )
    )
    return {
        "path": str(candidate),
        "snapshot_root": str(root),
        "relative_path": relative,
        "before": None if before_row is None else dict(before_row),
        "after": None if after_row is None else dict(after_row),
        "after_nonempty": nonempty,
        "created_or_modified": changed,
    }
