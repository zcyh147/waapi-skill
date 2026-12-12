"""Project file and Originals path checks shared by imports and saved Source proofs."""

from __future__ import annotations

import stat
from pathlib import Path

from .filesystem_security import path_is_link_or_reparse
from .operation_contracts import OperationContractError


def _secure_import_filesystem_path(
    path: Path,
    *,
    field: str,
    require_directory: bool,
) -> Path:
    """Resolve one import proof path without accepting symlink components."""

    if not path.is_absolute() or any(part in {".", ".."} for part in path.parts):
        raise OperationContractError(
            "UNSAFE_ORIGINALS_PATH",
            f"{field} must be an absolute path without dot segments.",
            details={field: str(path)},
        )
    current = Path(path.anchor)
    components = path.parts[1:]
    if not components:
        raise OperationContractError(
            "UNSAFE_ORIGINALS_PATH",
            f"{field} must not identify a filesystem anchor.",
            details={field: str(path)},
        )
    for index, component in enumerate(components):
        current = current / component
        try:
            path_stat = current.lstat()
        except OSError as exc:
            raise OperationContractError(
                "UNSAFE_ORIGINALS_PATH",
                f"{field} contains an inaccessible path component.",
                details={field: str(path), "component": str(current), "error": str(exc)},
            ) from exc
        if path_is_link_or_reparse(current, metadata=path_stat):
            raise OperationContractError(
                "UNSAFE_ORIGINALS_PATH",
                f"{field} must not contain links, junctions, or reparse points.",
                details={field: str(path), "component": str(current)},
            )
        is_final = index == len(components) - 1
        if not is_final and not stat.S_ISDIR(path_stat.st_mode):
            raise OperationContractError(
                "UNSAFE_ORIGINALS_PATH",
                f"{field} contains a non-directory parent component.",
                details={field: str(path), "component": str(current)},
            )
        if is_final:
            expected_mode = stat.S_ISDIR if require_directory else stat.S_ISREG
            if not expected_mode(path_stat.st_mode):
                expected = "directory" if require_directory else "regular file"
                raise OperationContractError(
                    "UNSAFE_ORIGINALS_PATH",
                    f"{field} must identify a {expected}.",
                    details={field: str(path), "component": str(current)},
                )
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise OperationContractError(
            "UNSAFE_ORIGINALS_PATH",
            f"{field} could not be resolved safely.",
            details={field: str(path), "error": str(exc)},
        ) from exc
    return resolved
