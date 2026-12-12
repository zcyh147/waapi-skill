"""Resolve import anchors, allowed result paths, object classes and readback fields."""

from __future__ import annotations

from typing import Any, Mapping

from .builders.identity import ObjectIdentity, ResolvedObject
from .operation_contracts import OperationContractError, ReadCall
from .operation_identity import IDENTITY_RETURN_FIELDS
from .operation_object_reads import (
    _dedupe_fields,
    _object_type_token,
    _read_object_path_rows,
    _valid_object_id,
)
from .versions import SUPPORTED_WWISE_VERSION_KEYS


IMPORT_WRITABLE_PARENT_TYPES = frozenset(
    {
        "WorkUnit",
        "Folder",
        "ActorMixer",
        "RandomSequenceContainer",
        "SwitchContainer",
        "BlendContainer",
        "MusicSwitchContainer",
        "MusicPlaylistContainer",
        "MusicSegment",
    }
)
IMPORT_REFLECTED_WRITABLE_PARENT_TYPES_BY_VERSION: Mapping[
    str,
    frozenset[str],
] = {
    "2025.1": frozenset({"PropertyContainer"}),
}


# ``audio.import`` exposes an Event string, but the useful postcondition is the
# Action object created below that Event.  Keep both the reflected return fields
# and enum values pinned by Wwise lane even though the reviewed five versions
# currently share the same Action object contract.
_IMPORT_EVENT_ACTION_FIELDS_BY_VERSION: Mapping[str, tuple[str, ...]] = {
    version: (*IDENTITY_RETURN_FIELDS, "ActionType", "Target")
    for version in SUPPORTED_WWISE_VERSION_KEYS
}
_IMPORT_EVENT_ACTION_TYPES_BY_VERSION: Mapping[str, Mapping[str, int]] = {
    version: {
        "Play": 1,
        "Stop": 2,
        "Pause": 7,
        "Resume": 9,
        "Break": 34,
        "Seek": 36,
    }
    for version in SUPPORTED_WWISE_VERSION_KEYS
}


def _require_import_parent(
    parent: ResolvedObject,
    *,
    index: int,
    version: str,
) -> None:
    parent_type = parent.row.get("type")
    parent_path = parent.row.get("path")
    allowed_types = (
        IMPORT_WRITABLE_PARENT_TYPES
        | IMPORT_REFLECTED_WRITABLE_PARENT_TYPES_BY_VERSION.get(
            version,
            frozenset(),
        )
    )
    if parent_type not in allowed_types or not isinstance(parent_path, str):
        raise OperationContractError(
            "INVALID_TARGET_TYPE",
            "audio.import requires a live writable audio hierarchy parent container.",
            details={
                "index": index,
                "version": version,
                "allowed_types": sorted(allowed_types),
                "parent": parent.as_dict(),
            },
        )


def _resolve_import_anchor(
    target_path: str,
    *,
    role: str,
    read: ReadCall,
    version: str,
    audio_file_source_parent: bool = False,
) -> tuple[ResolvedObject, list[dict[str, Any]]]:
    segments = target_path[1:].split("\\") if target_path.startswith("\\") else []
    if len(segments) < 3:
        raise OperationContractError("INVALID_TARGET", "Import target path is too shallow.")
    empty_snapshots: list[dict[str, Any]] = []
    for end in range(len(segments) - 1, 1, -1):
        candidate = "\\" + "\\".join(segments[:end])
        rows = _read_object_path_rows(candidate, fields=IDENTITY_RETURN_FIELDS, read=read)
        if not rows:
            empty_snapshots.append(
                {
                    "path": candidate,
                    "fields": list(IDENTITY_RETURN_FIELDS),
                    "rows": [],
                }
            )
            continue
        if len(rows) != 1:
            raise OperationContractError("AMBIGUOUS_IDENTITY", "Import anchor path is ambiguous.", details={"path": candidate})
        row = rows[0]
        if row.get("path") != candidate:
            raise OperationContractError(
                "IDENTITY_MISMATCH",
                "Import anchor query returned an object at a different path.",
                details={"requested_path": candidate, "actual_row": row},
            )
        object_id = row.get("id")
        if not _valid_object_id(object_id):
            raise OperationContractError("INVALID_READBACK", "Import anchor lacks a canonical GUID.")
        resolved = ResolvedObject(
            identity=ObjectIdentity(path=candidate),
            object=object_id,
            resolution="live-path",
            row=row,
        )
        if not (audio_file_source_parent and end == len(segments) - 1
                and _object_type_token(row.get("type")) == "sound"):
            _require_import_parent(resolved, index=0, version=version)
        return resolved, empty_snapshots
    raise OperationContractError(
        "IMPORT_ANCHOR_NOT_FOUND",
        "No writable existing ancestor was found for the import target.",
        details={"target_path": target_path, "role": role},
    )


def _import_result_paths_from_anchor(anchor_path: str, target_path: str) -> list[str]:
    """Return the only result paths one import row may legitimately create.

    The anchor is the deepest live ancestor found during preflight, so every
    intermediate path below it was absent before dispatch.  This derives a
    closed allowlist without accepting arbitrary extra result objects.
    """

    if not anchor_path.startswith("\\") or not target_path.startswith("\\"):
        raise OperationContractError(
            "INVALID_READBACK",
            "Import anchor and target paths must be absolute Wwise paths.",
        )
    anchor = anchor_path.rstrip("\\")
    if not target_path.casefold().startswith((anchor + "\\").casefold()):
        raise OperationContractError(
            "IDENTITY_MISMATCH",
            "Import target is not a strict descendant of its live anchor.",
            details={"anchor_path": anchor_path, "target_path": target_path},
        )
    suffix = target_path[len(anchor) + 1 :]
    segments = suffix.split("\\")
    if not segments or any(not segment for segment in segments):
        raise OperationContractError(
            "INVALID_TARGET",
            "Import target contains an invalid path segment below its anchor.",
            details={"anchor_path": anchor_path, "target_path": target_path},
        )
    paths: list[str] = []
    current = anchor
    for segment in segments:
        current += "\\" + segment
        paths.append(current)
    return paths


def _import_target_return_fields(
    target: Mapping[str, Any],
    *,
    version: str,
) -> list[str]:
    fields = [*IDENTITY_RETURN_FIELDS, "classId"]
    if _object_type_token(target.get("requested_object_type")) == "audiofilesource":
        fields.extend(["audioSource:language", "originalWavFilePath" if version == "2021.1" else "originalFilePath"])
    # Wwise 2021.1 rejects the otherwise useful ``activeSource`` and
    # ``originalFilePath`` accessors on the imported Sound object.  Its import
    # result still returns the created AudioFileSource, so the verifier binds
    # that child directly and uses the older Sound accessors for language/path.
    if _object_type_token(target.get("requested_object_type")) != "audiofilesource":
        fields.extend(
            ("sound:originalWavFilePath", "audioSource:language")
            if version == "2021.1"
            else ("activeSource", "originalFilePath", "sound:originalWavFilePath", "audioSource:language")
        )
    if (
        _object_type_token(target.get("requested_object_type")) == "musictrack"
        and target.get("media_expected") is True
    ):
        fields.append("@Sequences")
    for key in ("validated_properties", "validated_references"):
        descriptors = target.get(key)
        if not isinstance(descriptors, list):
            continue
        for descriptor in descriptors:
            name = descriptor.get("name") if isinstance(descriptor, Mapping) else None
            if isinstance(name, str) and name:
                fields.append(f"@{name}")
    # Wwise 2022.1 rejects ``originalRelativeFilePath``, and the manifests do
    # not establish dynamic object.get accessor support in the other lanes.
    # Every lane therefore derives the relative path from an authoritative
    # Project Originals root plus the absolute copied-file accessor.
    return _dedupe_fields(fields)


def _import_audio_source_return_fields(*, version: str) -> list[str]:
    fields = [
        "id",
        "classId",
        "name",
        "type",
        "path",
        "notes",
        "audioSource:language",
    ]
    if version != "2021.1":
        fields.insert(-1, "originalFilePath")
    return fields


def _import_object_type_matches(actual: Any, requested: Any) -> bool:
    actual_token = _object_type_token(actual)
    requested_token = _object_type_token(requested)
    aliases: Mapping[str, frozenset[str]] = {
        "actormixer": frozenset({"actormixer", "propertycontainer"}),
        "propertycontainer": frozenset({"actormixer", "propertycontainer"}),
        "blendcontainer": frozenset({"blendcontainer"}),
        "folder": frozenset({"folder"}),
        "musicplaylistcontainer": frozenset({"musicranseqcntr", "musicplaylistcontainer"}),
        "musicranseqcntr": frozenset({"musicranseqcntr", "musicplaylistcontainer"}),
        "musicsegment": frozenset({"musicsegment"}),
        "musicswitchcontainer": frozenset({"musicswitchcontainer"}),
        "musictrack": frozenset({"musictrack"}),
        "randomcontainer": frozenset({"randomsequencecontainer"}),
        "sequencecontainer": frozenset({"randomsequencecontainer"}),
        "randomsequencecontainer": frozenset({"randomsequencecontainer"}),
        "sound": frozenset({"sound"}),
        "soundsfx": frozenset({"sound"}),
        "soundvoice": frozenset({"sound"}),
        "switchcontainer": frozenset({"switchcontainer"}),
        "virtualfolder": frozenset({"folder", "virtualfolder"}),
    }
    return actual_token in aliases.get(requested_token, frozenset({requested_token}))
