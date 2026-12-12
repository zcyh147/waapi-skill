"""Attest version-specific SoundBank project context and localize its output roots."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .builders.common import SemanticValidationError
from .builders.identity import OBJECT_GET_URI, ResolvedObject
from .builders.schema import validate_semantic_result
from .host_paths import HostPathError, parse_absolute_host_path, parse_relative_host_path
from .operation_contracts import OperationContractError, ReadCall
from .operation_import_originals import _path_is_within
from .operation_languages import GET_PROJECT_INFO_URI, _localize_waapi_file_path
from .operation_readbacks import object_rows as _rows
from .operation_soundbank import SoundBankContractError, parse_wwise_2021_project_file
from .operation_soundbank_evidence import _resolved_waql_row


def _soundbank_project_info(
    version: str,
    *,
    io_root: str,
    roles: dict[str, ResolvedObject],
    read: ReadCall,
) -> tuple[dict[str, Any], str, Mapping[str, Any]]:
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
        if len(rows) != 1:
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "Wwise 2021.1 must expose exactly one live Project row with file evidence.",
                details={"query": query, "rows": rows},
            )
        row = rows[0]
        if row.get("type") != "Project" or row.get("path") != "\\":
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "The Wwise 2021.1 Project query must return the unique Project root at path \\.",
                details={"row": row},
            )
        project_file = _localize_waapi_file_path(row.get("filePath"))
        try:
            project_info = parse_wwise_2021_project_file(
                project_file,
                io_root=io_root,
                live_project_id=row.get("id"),
                live_project_name=row.get("name"),
                workunit_is_dirty=row.get("workunitIsDirty"),
            )
        except SoundBankContractError as exc:
            raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        roles["active_project"] = _resolved_waql_row(query, row)
        source = project_info.get("wwiseProjectFile")
        return project_info, "waapi_object_get_filePath_plus_hashed_wproj", {
            "strategy": "live_object_get_filePath_plus_hashed_strict_wproj",
            "query": query,
            "options": options,
            "active_project_id": row.get("id"),
            "file_proof_sha256": (
                source.get("file_proof", {}).get("proof_sha256")
                if isinstance(source, Mapping)
                and isinstance(source.get("file_proof"), Mapping)
                else None
            ),
        }

    result = read(GET_PROJECT_INFO_URI, {}, {})
    try:
        validation = validate_semantic_result(GET_PROJECT_INFO_URI, result, version=version)
    except SemanticValidationError as exc:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "core.getProjectInfo did not match the packaged versioned result schema.",
            details=exc.as_dict(),
        ) from exc
    localized = _localize_soundbank_project_info(result, io_root=io_root)
    return localized, "waapi_getProjectInfo", validation.as_dict()


def _localize_soundbank_project_info(
    value: Mapping[str, Any],
    *,
    io_root: str,
) -> dict[str, Any]:
    """Bind live ``getProjectInfo`` paths to the selected project.

    Wwise running through Wine reports absolute host paths with ``Y:``/``Z:``
    spellings.  Some builds also report project-setting directories relative to
    the project root.  Neither form may be interpreted relative to this
    process' current working directory: the live project file is the authority
    for the relative base, and every localized path must remain under the
    already explicit transaction ``io_root``.
    """

    normalized = dict(value)
    project_file = Path(
        _localize_waapi_file_path(
            value.get("path"),
            field="project_info.path",
        )
    )
    io_path = Path(
        _localize_waapi_file_path(
            io_root,
            field="io_root",
        )
    )
    project_file_resolved = project_file.resolve(strict=False)
    io_resolved = io_path.resolve(strict=False)
    if not _path_is_within(project_file_resolved, io_resolved):
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "The active project file is outside the explicit SoundBank I/O root.",
            details={
                "project_info.path": str(project_file),
                "localized_project_path": str(project_file_resolved),
                "io_root": str(io_resolved),
            },
        )
    project_root = project_file.parent

    raw_directories = value.get("directories")
    if not isinstance(raw_directories, Mapping):
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "project_info.directories must be a JSON object.",
        )
    directories = dict(raw_directories)
    localized_root = _localize_soundbank_project_directory(
        raw_directories.get("root"),
        field="project_info.directories.root",
        project_root=project_root,
        io_root=io_path,
        allow_parent_segments=False,
    )
    if localized_root.resolve(strict=False) != project_root.resolve(strict=False):
        raise OperationContractError(
            "PROJECT_PATH_MISMATCH",
            "project_info.directories.root does not identify the directory containing the active project file.",
            details={
                "project_info.path": str(project_file),
                "reported_root": raw_directories.get("root"),
                "localized_root": str(localized_root),
                "expected_root": str(project_root),
            },
        )
    directories["root"] = str(localized_root)
    for field_name in (
        "cache",
        "originals",
        "soundBankOutputRoot",
        "commands",
        "properties",
    ):
        if field_name not in raw_directories:
            continue
        directories[field_name] = str(
            _localize_soundbank_project_directory(
                raw_directories[field_name],
                field=f"project_info.directories.{field_name}",
                project_root=localized_root,
                io_root=io_path,
            )
        )

    raw_platforms = value.get("platforms")
    if not isinstance(raw_platforms, list):
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "project_info.platforms must be a JSON array.",
        )
    platforms: list[dict[str, Any]] = []
    for index, raw_platform in enumerate(raw_platforms):
        if not isinstance(raw_platform, Mapping):
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "project_info.platforms entries must be JSON objects.",
                details={"index": index},
            )
        platform = dict(raw_platform)
        for field_name in ("soundBankPath", "copiedMediaPath"):
            if field_name not in raw_platform:
                continue
            platform[field_name] = str(
                _localize_soundbank_project_directory(
                    raw_platform[field_name],
                    field=f"project_info.platforms[{index}].{field_name}",
                    project_root=localized_root,
                    io_root=io_path,
                )
            )
        platforms.append(platform)

    normalized["path"] = str(project_file)
    normalized["directories"] = directories
    normalized["platforms"] = platforms
    return normalized


def _localize_soundbank_project_directory(
    value: Any,
    *,
    field: str,
    project_root: Path,
    io_root: Path,
    allow_parent_segments: bool = True,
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
                allow_parent_segments=allow_parent_segments,
            )
        except HostPathError as exc:
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                f"{field} contains an unsafe relative path.",
                details={field: value, "path_error": str(exc)},
            ) from exc
        candidate = project_root.joinpath(*relative.components)
    else:
        candidate = Path(_localize_waapi_file_path(value, field=field))
    try:
        resolved = candidate.resolve(strict=False)
        io_resolved = io_root.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            f"{field} could not be resolved safely.",
            details={field: value, "localized": str(candidate), "error": str(exc)},
        ) from exc
    if not _path_is_within(resolved, io_resolved):
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            f"{field} resolves outside the explicit SoundBank I/O root.",
            details={
                field: value,
                "localized": str(candidate),
                "resolved": str(resolved),
                "io_root": str(io_resolved),
            },
        )
    return resolved
