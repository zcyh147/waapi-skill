"""Live Originals context and copied media evidence for imports and object.set."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Mapping, Sequence
from xml.etree import ElementTree as ET

from .builders.common import SemanticValidationError
from .builders.identity import OBJECT_GET_URI
from .builders.schema import validate_semantic_result
from .host_paths import (
    HostPathError,
    HostPathKey,
    host_path_comparison_key,
    parse_absolute_host_path,
    parse_relative_host_path,
)
from .operation_contracts import OperationContractError, ReadCall
from .operation_import_paths import _secure_import_filesystem_path
from .operation_languages import GET_PROJECT_INFO_URI, _localize_waapi_file_path
from .operation_object_reads import _valid_object_id
from .operation_readbacks import (
    identity_key as _identity_key,
    parent_value as _parent_value,
    object_rows as _rows,
    same_identity as _same_identity,
)
from .operation_soundbank import SoundBankContractError, parse_wwise_2021_language_inventory
from .versions import SUPPORTED_WWISE_VERSION_KEYS


def _import_project_directory_candidate(
    value: Any,
    *,
    field: str,
    base: Path,
) -> Path:
    if not isinstance(value, str) or not value or value != value.strip() or "\x00" in value:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            f"{field} must be a non-empty path string.",
            details={field: value},
        )
    try:
        parse_absolute_host_path(value, allow_trailing_separator=True)
    except HostPathError:
        try:
            relative = parse_relative_host_path(
                value,
                allow_current_directory=True,
            )
        except HostPathError as exc:
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                f"{field} contains an unsafe relative path.",
                details={field: value, "path_error": str(exc)},
            ) from exc
        candidate = base.joinpath(*relative.components)
    else:
        candidate = Path(_localize_waapi_file_path(value, field=field))
    if not candidate.is_absolute():
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            f"{field} did not resolve to an absolute path.",
            details={field: value, "candidate": str(candidate)},
        )
    return candidate


def _wwise_2021_originals_setting(
    project_file: Path,
    *,
    expected_sha256: str,
) -> str:
    try:
        data = project_file.read_bytes()
    except OSError as exc:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "The Wwise 2021.1 Project file could not be read for its Originals setting.",
            details={"path": str(project_file), "error": str(exc)},
        ) from exc
    actual_sha256 = hashlib.sha256(data).hexdigest()
    if actual_sha256 != expected_sha256:
        raise OperationContractError(
            "FILE_CHANGED",
            "The Wwise 2021.1 Project file changed while its Originals setting was read.",
            details={
                "path": str(project_file),
                "expected_sha256": expected_sha256,
                "actual_sha256": actual_sha256,
            },
        )
    try:
        text = data.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "The Wwise 2021.1 Project file must be UTF-8.",
            details={"path": str(project_file), "start": exc.start},
        ) from exc
    upper = text.upper()
    if "\x00" in text or "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "The Wwise 2021.1 Project file contains unsafe XML constructs.",
            details={"path": str(project_file)},
        )
    try:
        document = ET.fromstring(text)
    except ET.ParseError as exc:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "The Wwise 2021.1 Project file is not well-formed XML.",
            details={"path": str(project_file), "error": str(exc)},
        ) from exc
    project_infos = [child for child in document if child.tag == "ProjectInfo"]
    projects = (
        [child for child in project_infos[0] if child.tag == "Project"]
        if len(project_infos) == 1
        else []
    )
    misc_settings = (
        [child for child in projects[0] if child.tag == "MiscSettings"]
        if len(projects) == 1
        else []
    )
    originals = (
        [
            child
            for child in misc_settings[0]
            if child.tag == "MiscSettingEntry" and child.attrib.get("Name") == "Originals"
        ]
        if len(misc_settings) == 1
        else []
    )
    if len(originals) != 1 or set(originals[0].attrib) != {"Name"}:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "The Wwise 2021.1 Project must declare exactly one closed Originals setting.",
            details={"path": str(project_file), "count": len(originals)},
        )
    setting = originals[0].text
    if not isinstance(setting, str) or not setting or setting != setting.strip():
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "The Wwise 2021.1 Originals setting must be a non-empty path.",
            details={"path": str(project_file), "value": setting},
        )
    return setting


def _read_import_originals_context(version: str, *, read: ReadCall) -> dict[str, Any]:
    if version == "2021.1":
        query = "from type Project take 2"
        options = {
            "return": [
                "id",
                "name",
                "type",
                "path",
                "filePath",
                "workunitIsDirty",
            ]
        }
        result = read(OBJECT_GET_URI, {"waql": query}, options)
        rows = _rows(result)
        if len(rows) != 1 or rows[0].get("type") != "Project" or rows[0].get("path") != "\\":
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "Wwise 2021.1 import Originals validation requires the unique live Project root.",
                details={"query": query, "rows": rows},
            )
        row = rows[0]
        project_file = Path(_localize_waapi_file_path(row.get("filePath")))
        try:
            inventory = parse_wwise_2021_language_inventory(
                project_file,
                live_project_id=row.get("id"),
                live_project_name=row.get("name"),
                workunit_is_dirty=row.get("workunitIsDirty"),
            )
        except SoundBankContractError as exc:
            raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        file_proof = inventory.get("file_proof")
        expected_sha256 = file_proof.get("sha256") if isinstance(file_proof, Mapping) else None
        if not isinstance(expected_sha256, str):
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "The Wwise 2021.1 Project inventory lacks a file digest.",
            )
        secure_project_file = _secure_import_filesystem_path(
            project_file,
            field="live Project filePath",
            require_directory=False,
        )
        project_root = _secure_import_filesystem_path(
            secure_project_file.parent,
            field="live Project root",
            require_directory=True,
        )
        originals_setting = _wwise_2021_originals_setting(
            secure_project_file,
            expected_sha256=expected_sha256,
        )
        originals_root = _secure_import_filesystem_path(
            _import_project_directory_candidate(
                originals_setting,
                field="Project.MiscSettings.Originals",
                base=project_root,
            ),
            field="Project.MiscSettings.Originals",
            require_directory=True,
        )
        return {
            "authority": "waapi_object_get_filePath_plus_hashed_wproj",
            "version": version,
            "project": {
                "id": row.get("id"),
                "name": row.get("name"),
                "path": str(secure_project_file),
            },
            "project_root": str(project_root),
            "originals_root": str(originals_root),
            "source_proof_sha256": inventory.get("inventory_sha256"),
        }
    if version not in {"2022.1", "2023.1", "2024.1", "2025.1"}:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "The derived Originals-root import oracle lacks a supported Wwise lane.",
            details={"version": version},
        )
    result = read(GET_PROJECT_INFO_URI, {}, {})
    try:
        validate_semantic_result(GET_PROJECT_INFO_URI, result, version=version)
    except SemanticValidationError as exc:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "core.getProjectInfo did not match the packaged versioned result schema.",
            details=exc.as_dict(),
        ) from exc
    project_file = Path(
        _localize_waapi_file_path(
            result.get("path"),
            field="project_info.path",
        )
    )
    raw_directories = result.get("directories")
    if not isinstance(raw_directories, Mapping):
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "project_info.directories must be a JSON object.",
        )
    project_root = _secure_import_filesystem_path(
        _import_project_directory_candidate(
            raw_directories.get("root"),
            field="project_info.directories.root",
            base=project_file.parent,
        ),
        field="project_info.directories.root",
        require_directory=True,
    )
    project_parent = _secure_import_filesystem_path(
        project_file.parent,
        field="project_info.path parent",
        require_directory=True,
    )
    if project_root != project_parent:
        raise OperationContractError(
            "PROJECT_PATH_MISMATCH",
            "project_info.directories.root does not identify the directory containing the active project file.",
            details={
                "project_info.path": str(project_file),
                "project_root": str(project_root),
                "project_parent": str(project_parent),
            },
        )
    originals_root = _secure_import_filesystem_path(
        _import_project_directory_candidate(
            raw_directories.get("originals"),
            field="project_info.directories.originals",
            base=project_root,
        ),
        field="project_info.directories.originals",
        require_directory=True,
    )
    return {
        "authority": "waapi_getProjectInfo",
        "version": version,
        "project": {
            "id": result.get("id"),
            "name": result.get("name"),
            "path": str(project_file),
        },
        "project_root": str(project_root),
        "originals_root": str(originals_root),
        "source_proof_sha256": None,
    }


def _import_originals_root_from_context(value: Any, *, version: str) -> str:
    expected_authority = (
        "waapi_object_get_filePath_plus_hashed_wproj"
        if version == "2021.1"
        else "waapi_getProjectInfo"
    )
    project = value.get("project") if isinstance(value, Mapping) else None
    if (
        not isinstance(value, Mapping)
        or set(value)
        != {
            "authority",
            "version",
            "project",
            "project_root",
            "originals_root",
            "source_proof_sha256",
        }
        or value.get("authority") != expected_authority
        or value.get("version") != version
        or version not in SUPPORTED_WWISE_VERSION_KEYS
        or not isinstance(project, Mapping)
        or set(project) != {"id", "name", "path"}
        or not all(isinstance(project.get(key), str) and project.get(key) for key in ("id", "name", "path"))
        or not Path(str(project.get("path"))).is_absolute()
        or not isinstance(value.get("project_root"), str)
        or not isinstance(value.get("originals_root"), str)
        or not Path(str(value.get("project_root"))).is_absolute()
        or not Path(str(value.get("originals_root"))).is_absolute()
        or (
            version == "2021.1"
            and not isinstance(value.get("source_proof_sha256"), str)
        )
        or (
            version != "2021.1"
            and value.get("source_proof_sha256") is not None
        )
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "The import Originals-root Project context is malformed.",
            details={"version": version, "context": value},
        )
    return str(value["originals_root"])


def _path_is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _localized_import_read_language(value: Any) -> str | None:
    """Return the explicit non-SFX language that selects localized accessors."""

    if isinstance(value, str) and value.casefold() != "sfx":
        return value
    return None


def _import_language_name(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        for key in ("name", "displayName", "shortName"):
            candidate = value.get(key)
            if isinstance(candidate, str):
                return candidate
    return None


def _import_path_segments(value: Any) -> list[str]:
    if not isinstance(value, str):
        return []
    try:
        relative = parse_relative_host_path(value)
    except HostPathError:
        return []
    return [segment.casefold() for segment in relative.components]


def _import_path_leaf_name(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    try:
        absolute = parse_absolute_host_path(value)
    except HostPathError:
        try:
            relative = parse_relative_host_path(value)
        except HostPathError:
            return ""
        return relative.pure_path.name
    return absolute.pure_path.name


def _import_candidate_ancestor_chain(
    candidate: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
    *,
    target_id: Any,
) -> list[Mapping[str, Any]] | None:
    """Return the source-to-direct-child chain below one import target.

    ``[]`` means the copied-media evidence is the target object itself.  ``None``
    means the reflected parent graph is incomplete, cyclic, or escapes the
    sealed import target.
    """

    candidate_id = candidate.get("id")
    if not _valid_object_id(candidate_id) or not _valid_object_id(target_id):
        return None
    if _same_identity(candidate_id, target_id):
        return []
    by_id: dict[str, Mapping[str, Any]] = {}
    for row in candidates:
        row_id = row.get("id")
        if _valid_object_id(row_id):
            by_id.setdefault(_identity_key(row_id), row)
    chain: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    current: Mapping[str, Any] = candidate
    while True:
        current_id = current.get("id")
        if not _valid_object_id(current_id):
            return None
        current_key = _identity_key(current_id)
        if current_key in seen:
            return None
        seen.add(current_key)
        chain.append(current)
        parent_id = _parent_value(current.get("parent"))
        if _same_identity(parent_id, target_id):
            return chain
        if not _valid_object_id(parent_id):
            return None
        parent = by_id.get(_identity_key(parent_id))
        if parent is None:
            return None
        current = parent


def _import_created_name_matches(
    actual: Any,
    expected: Any,
    *,
    on_name_conflict: Any,
) -> bool:
    if not isinstance(actual, str) or not isinstance(expected, str):
        return False
    if on_name_conflict == "rename":
        return actual == expected or actual.startswith(expected)
    return actual == expected


def _import_originals_subfolder_matches(relative_path: Any, requested: Any) -> bool:
    actual_segments = _import_path_segments(relative_path)
    requested_segments = _import_path_segments(requested)
    if not actual_segments or not requested_segments:
        return False
    parent_segments = actual_segments[:-1]
    width = len(requested_segments)
    return len(parent_segments) >= width and parent_segments[-width:] == requested_segments


def _import_relative_original_path(
    copied_path: Any,
    *,
    originals_root: str,
) -> dict[str, str]:
    try:
        localized_copied = Path(
            _localize_waapi_file_path(
                copied_path,
                field="copied original WAV path",
            )
        )
    except OperationContractError as exc:
        raise OperationContractError(
            "UNSAFE_ORIGINALS_PATH",
            "The copied original WAV path is not an authoritative absolute path.",
            details=exc.as_dict(),
        ) from exc
    root = _secure_import_filesystem_path(
        Path(originals_root),
        field="prepared Originals root",
        require_directory=True,
    )
    copied = _secure_import_filesystem_path(
        localized_copied,
        field="copied original WAV path",
        require_directory=False,
    )
    if not _path_is_within(copied, root) or copied == root:
        raise OperationContractError(
            "ORIGINALS_PATH_ESCAPE",
            "The copied original WAV is outside the authoritative live Project Originals root.",
            details={"originals_root": str(root), "copied_path": str(copied)},
        )
    relative = copied.relative_to(root)
    if not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        raise OperationContractError(
            "UNSAFE_ORIGINALS_PATH",
            "The copied original WAV did not produce a safe relative Originals path.",
            details={"originals_root": str(root), "copied_path": str(copied)},
        )
    return {
        "originals_root": str(root),
        "copied_path": str(copied),
        "relative_path": "/".join(relative.parts),
    }


def _import_file_path_key(value: Any) -> HostPathKey | None:
    try:
        return host_path_comparison_key(value)
    except HostPathError:
        return None
