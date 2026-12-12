"""Bind source owners and preserve existing SFX and localized media across reimports."""

from __future__ import annotations

import hashlib
from pathlib import Path, PureWindowsPath
from typing import Any, Mapping, Sequence

from . import operation_limits
from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .host_paths import HostPathError, parse_absolute_host_path
from .operation_contracts import OperationContractError, ReadCall
from .operation_field_metadata import _read_property_info
from .operation_field_values import _native_snapshot_equal
from .operation_identity import IDENTITY_RETURN_FIELDS
from .operation_import import (
    ImportContractError,
    normalize_originals_subfolder,
    regular_file_proof as import_regular_file_proof,
)
from .operation_import_originals import (
    _import_language_name,
    _import_originals_root_from_context,
    _localized_import_read_language,
)
from .operation_import_paths import _secure_import_filesystem_path
from .operation_languages import _localize_waapi_file_path
from .operation_object_reads import (
    _PLUGIN_GUID,
    _object_class_matches,
    _object_type_token,
    _read_object_path_rows,
    _valid_object_id,
)
from .operation_readbacks import (
    field_value as _field_value,
    object_rows as _rows,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)
from .operation_replacement import (
    _capture_replace_subtree_snapshot,
    _reject_protected_replace_boundary,
)
from .versions import SUPPORTED_WWISE_VERSION_KEYS


def _localized_source_snapshot(owner_id: str, *, read: ReadCall,
                               preserve_media_version: str | None = None) -> dict[str, Any]:
    """Bound language-specific source identity without language-ambiguous paths."""
    if not isinstance(owner_id, str) or not _PLUGIN_GUID.fullmatch(owner_id):
        raise OperationContractError("INVALID_READBACK", "Voice source owner must be a canonical GUID.")
    fields = ["id", "name", "type", "classId", "path", "parent", "audioSource:language"]
    if preserve_media_version is not None:
        if preserve_media_version not in SUPPORTED_WWISE_VERSION_KEYS:
            raise OperationContractError("INVALID_PREVIEW", "Owner-only TSV Source media preservation requires a supported version.")
        fields.extend(["notes", "originalWavFilePath" if preserve_media_version == "2021.1" else "originalFilePath"])
    rows = _rows(read(
        OBJECT_GET_URI,
        {"waql": f'from object "{owner_id}" select children take {operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES + 1}'},
        {"return": fields},
    ))
    if len(rows) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES:
        raise OperationContractError("LOCALIZED_SOURCE_LIMIT_EXCEEDED", "Voice source discovery exceeded its bounded child limit.")
    seen: set[str] = set()
    for row in rows:
        object_id = row.get("id")
        if (
            not isinstance(object_id, str)
            or not _PLUGIN_GUID.fullmatch(object_id)
            or str(object_id).casefold() in seen
            or not _same_identity(_reference_identity(row.get("parent")), owner_id)
            or not isinstance(row.get("path"), str)
            or not isinstance(row.get("name"), str)
            or not isinstance(row.get("type"), str)
            or not row["type"]
        ):
            raise OperationContractError("INVALID_READBACK", "Voice source discovery returned malformed or unrelated children.")
        if _object_type_token(row.get("type")) == "audiofilesource":
            language = row.get("audioSource:language")
            if not isinstance(language, Mapping) or not isinstance(language.get("name"), str) or not language["name"]:
                raise OperationContractError("INVALID_READBACK", "An AudioFileSource must disclose its exact language.")
        seen.add(str(object_id).casefold())
    snapshot = {"owner_id": owner_id, "rows": sorted(rows, key=lambda row: row["id"].casefold())}
    if preserve_media_version is not None:
        media_proofs = []
        for source in snapshot["rows"]:
            if _object_type_token(source.get("type")) != "audiofilesource":
                continue
            if not isinstance(source.get("notes"), str):
                raise OperationContractError("INVALID_READBACK", "Owner-only TSV Source preservation requires exact Notes.")
            try:
                file_field = "originalWavFilePath" if preserve_media_version == "2021.1" else "originalFilePath"
                proof = import_regular_file_proof(_localize_waapi_file_path(source.get(file_field)),
                    field=f"existing localized Source {file_field}")
            except ImportContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
            media_proofs.append({"source_id": source["id"], **proof})
        snapshot.update({"preserve_media_version": preserve_media_version, "media_proofs": media_proofs})
    return snapshot


def _localized_import_source_preservation(before: Mapping[str, Any], after: Mapping[str, Any],
                                          targets: Sequence[Mapping[str, Any]]) -> tuple[bool, dict[str, Any]]:
    """Preserve the complete owner collection around exact table-owned writes.

    Media/hash and requested Source Notes/placement outcomes are independently
    checked by each media target's verifier. All other Source fields and files
    retain their sealed prestate, including when another row owns that write.
    """
    owner_id = before["owner_id"]
    before_rows = {row["id"].casefold(): row for row in before["rows"]}
    after_rows = {row["id"].casefold(): row for row in after["rows"]}
    planned: dict[str, set[str]] = {}
    retired_ids: set[str] = set()
    planned_after_ids: set[str] = set()
    replaced_owner_paths = {target["explicit_source_owner_path"] for target in targets
        if _same_identity(target.get("replaced_source_owner_id"), owner_id)}
    if replaced_owner_paths:
        retired_ids.update(before_rows)
    for target in targets:
        if target.get("media_expected") is not True:
            continue
        snapshot = target.get("localized_source_snapshot", {})
        if (not _same_identity(snapshot.get("owner_id"), owner_id)
                and str(target.get("expected_audio_file_source_result_path", "")).rpartition("\\")[0] not in replaced_owner_paths):
            continue
        if target.get("ordinary_source_replaces_existing") is True or target.get("table_source_replaces_existing") is True:
            retired_ids.add(str(target["preexisting_id"]).casefold())
        source_id = target.get("localized_audio_file_source_id")
        for key, row in {**before_rows, **after_rows}.items():
            if source_id is not None:
                matches = _same_identity(row["id"], source_id)
            else:
                matches = (row.get("path") == target.get("expected_audio_file_source_result_path")
                    and _import_language_name(row.get("audioSource:language")) == target.get("requested_language"))
            if not matches:
                continue
            fields = planned.setdefault(key, set())
            if key in after_rows:
                planned_after_ids.add(key)
            fields.update(("originalFilePath", "originalWavFilePath"))
            if ("requested_audio_source_notes" in target
                    or target.get("requested_notes_destination") == "audio_file_source" and "requested_notes" in target
                    or "explicit_source_owner" in target and "requested_notes" in target):
                fields.add("notes")
    rows_ok = set(after_rows) == ((set(before_rows) - retired_ids) | planned_after_ids)
    for key, row in before_rows.items():
        if key in retired_ids:
            continue
        ignored = planned.get(key, set())
        expected = {field: value for field, value in row.items() if field not in ignored}
        actual = {field: value for field, value in after_rows.get(key, {}).items() if field not in ignored}
        rows_ok = rows_ok and actual == expected
    before_proofs = {row["source_id"].casefold(): row for row in before.get("media_proofs", [])
        if row["source_id"].casefold() not in planned and row["source_id"].casefold() not in retired_ids}
    after_proofs = {row["source_id"].casefold(): row for row in after.get("media_proofs", []) if row["source_id"].casefold() not in planned}
    return rows_ok and before_proofs == after_proofs, {"planned_source_ids": sorted(planned),
        "before": before, "after": after}


def _seal_tab_owner_field_metadata(target: dict[str, Any], *, read: ReadCall) -> None:
    metadata_fields = []
    for expected in target.get("localized_owner_field_metadata", []):
        observed = _read_property_info(read, object_id=target["preexisting_id"], name=expected["name"]).as_dict()
        if not _native_snapshot_equal(observed, expected):
            raise OperationContractError("INVALID_METADATA", "Localized owner field metadata differs from its validated class metadata.",
                details={"field": expected["name"], "expected": expected, "actual": observed})
        metadata_fields.append(observed)
    if metadata_fields:
        target["condition_metadata_guard"] = {"object_id": target["preexisting_id"], "fields": metadata_fields}


def _localized_generated_source_path(target: Mapping[str, Any], filename_path: str | None) -> str | None:
    """Disambiguate only a Gateway-owned ordinary explicit Source child name.

    Native explicit objectPath lookup is not scoped by importLanguage. Reuse
    an existing deterministic language child first, even if an earlier filename
    collision has disappeared. Otherwise keep the filename child when free or
    already selected-language, or use the safe deterministic language suffix.
    The new exact path is still required absent (or bound to its existing
    selected-language GUID) by the normal snapshot and drift guards.
    """
    snapshot = target.get("localized_source_snapshot")
    language = _localized_import_read_language(target.get("requested_language"))
    if not isinstance(filename_path, str) or language is None or not isinstance(snapshot, Mapping):
        return filename_path
    rows = snapshot.get("rows", [])
    generated_path = filename_path + "__" + hashlib.sha256(language.encode("utf-8")).hexdigest()[:12]
    existing = [row for row in rows if row.get("path") == generated_path
        and _object_type_token(row.get("type")) == "audiofilesource"
        and _import_language_name(row.get("audioSource:language")) == language]
    if len(existing) > 1:
        raise OperationContractError("AMBIGUOUS_LOCALIZED_SOURCE", "The generated language Source binding is ambiguous.",
            details={"path": generated_path, "language": language, "candidate_count": len(existing)})
    if existing:
        source = existing[0]
        if (not _same_identity(_reference_identity(source.get("parent")), target.get("preexisting_id"))
                or not _object_class_matches(source.get("classId"), target.get("audio_source_class_id"))
                or source.get("name") != generated_path.rpartition("\\")[2]):
            raise OperationContractError("INVALID_READBACK", "The generated language Source must retain its exact owner, class, path and name.")
        return generated_path
    collisions = [row for row in rows if str(row.get("path", "")).casefold() == filename_path.casefold()]
    if not collisions or any(_object_type_token(row.get("type")) == "audiofilesource"
            and _import_language_name(row.get("audioSource:language")) == language for row in collisions):
        return filename_path
    return generated_path


def _bind_localized_import_source(target: dict[str, Any], *, read: ReadCall, derive_source_name: bool = False, preserve_media_version: str | None = None) -> str | None:
    """Bind exact language/filename identity independently of native import form."""
    language = target.get("requested_language")
    snapshot = _localized_source_snapshot(str(target["preexisting_id"]), read=read, preserve_media_version=preserve_media_version)
    target["localized_source_snapshot"] = snapshot
    if derive_source_name:
        target["expected_audio_file_source_result_path"] = _localized_generated_source_path(
            target, target.get("expected_audio_file_source_result_path"))
    matching_sources = [source for source in snapshot["rows"]
                        if source.get("path") == target.get("expected_audio_file_source_result_path")
                        and _object_type_token(source.get("type")) == "audiofilesource"
                        and source["audioSource:language"]["name"] == language]
    if len(matching_sources) > 1:
        raise OperationContractError(
            "AMBIGUOUS_LOCALIZED_SOURCE", "More than one AudioFileSource matches this Voice filename and language.",
            details={"object_id": target["preexisting_id"], "language": language,
                     "source_path": target.get("expected_audio_file_source_result_path"),
                     "candidate_count": len(matching_sources)},
        )
    localized_active_source = matching_sources[0]["id"] if matching_sources else None
    if any(_object_type_token(source.get("type")) == "audiofilesource"
            and not _object_class_matches(source.get("classId"), target.get("audio_source_class_id"))
            for source in snapshot["rows"]):
        raise OperationContractError("INVALID_READBACK", "Existing localized source class differs from live semantic metadata.")
    target["localized_source_snapshot"] = snapshot
    target["localized_audio_file_source_id"] = localized_active_source
    return localized_active_source


def _existing_sfx_source_snapshot(owner_id: str, *, version: str, read: ReadCall) -> dict[str, Any]:
    """Seal bounded Sound children with version-pinned source placement accessors."""
    if not isinstance(owner_id, str) or not _PLUGIN_GUID.fullmatch(owner_id) or version not in SUPPORTED_WWISE_VERSION_KEYS:
        raise OperationContractError("INVALID_PREVIEW", "Existing SFX source snapshot lacks a canonical owner and supported version.")
    rows = _rows(read(
        OBJECT_GET_URI,
        {"waql": f'from object "{owner_id}" select children take {operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES + 1}'},
        {"return": ["id", "name", "type", "classId", "path", "parent",
                    "originalWavFilePath" if version == "2021.1" else "originalFilePath", "audioSource:language"]},
    ))
    if len(rows) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES:
        raise OperationContractError("SFX_SOURCE_LIMIT_EXCEEDED", "SFX source discovery exceeded its bounded child limit.")
    seen: set[str] = set()
    for row in rows:
        object_id = row.get("id")
        if (not isinstance(object_id, str) or not _PLUGIN_GUID.fullmatch(object_id) or str(object_id).casefold() in seen
                or not _same_identity(_reference_identity(row.get("parent")), owner_id)
                or not isinstance(row.get("path"), str)
                or not isinstance(row.get("name"), str)
                or not isinstance(row.get("type"), str) or not row["type"]):
            raise OperationContractError("INVALID_READBACK", "SFX source discovery returned malformed or unrelated children.")
        seen.add(str(object_id).casefold())
    return {"owner_id": owner_id, "version": version, "rows": sorted(rows, key=lambda row: row["id"].casefold())}


def _legacy_sfx_active_source(
    sound: Mapping[str, Any], snapshot: Mapping[str, Any], *, source_class: Any,
) -> str:
    """Join the current SFX read view by complete native file paths, never filename."""
    field = "sound:originalWavFilePath"
    if field not in sound:
        raise OperationContractError("INVALID_READBACK", "The SFX Sound omitted its current original-file path.")
    if sound[field] is None:
        raise OperationContractError("AMBIGUOUS_SFX_SOURCE", "The SFX Sound has no observable active original-file path.")
    try:
        selected = parse_absolute_host_path(sound[field]).comparison_key()
        matches = []
        for source in snapshot["rows"]:
            if _object_type_token(source.get("type")) != "audiofilesource":
                continue
            language = source.get("audioSource:language")
            if (not _object_class_matches(source.get("classId"), source_class)
                    or not isinstance(language, Mapping) or language.get("name") != "SFX"):
                raise OperationContractError("INVALID_READBACK", "The SFX source collection has an invalid file-source class or language.")
            key = parse_absolute_host_path(source.get("originalWavFilePath")).comparison_key()
            if key == selected:
                matches.append(source["id"])
    except HostPathError as exc:
        raise OperationContractError("INVALID_PROJECT_CONTEXT", "The current SFX file-path join requires complete canonical absolute paths.") from exc
    if len(matches) != 1:
        raise OperationContractError("AMBIGUOUS_SFX_SOURCE", "The current SFX original-file path must identify exactly one direct AudioFileSource.",
                                     details={"matching_source_count": len(matches)})
    return matches[0]


def _normalize_existing_sfx_imports(
    targets: list[dict[str, Any]], dispatch_args: Mapping[str, Any],
    originals_context: Mapping[str, Any], *, version: str, read: ReadCall,
) -> dict[str, Any]:
    rows = [dict(row) for row in dispatch_args["imports"]]
    originals = Path(_import_originals_root_from_context(originals_context, version=version))
    for target, row in zip(targets, rows, strict=True):
        before = target.get("pre_state_rows", [])
        if (target.get("requested_language") != "SFX" or not target.get("media_expected")
                or len(before) != 1 or _object_type_token(before[0].get("type")) != "sound"):
            continue
        active = before[0].get("activeSource")
        snapshot = None
        if version == "2021.1":
            snapshot = _existing_sfx_source_snapshot(target["preexisting_id"], version=version, read=read)
        if active is None and not before[0].get("sound:originalWavFilePath") and not (snapshot and snapshot["rows"]):
            if snapshot is not None:
                target["empty_sfx_source_snapshot"] = snapshot
            continue  # An existing empty Sound has no source placement to preserve.
        source_id = _reference_identity(active)
        if version != "2021.1" and (not isinstance(source_id, str) or not _PLUGIN_GUID.fullmatch(source_id)):
            raise OperationContractError("INVALID_READBACK", "An existing SFX Sound has a malformed active Source identity.")
        if snapshot is None:
            snapshot = _existing_sfx_source_snapshot(target["preexisting_id"], version=version, read=read)
        matching = [source for source in snapshot["rows"]
                    if source.get("path") == target.get("expected_audio_file_source_result_path")
                    and _object_type_token(source.get("type")) == "audiofilesource"]
        if len(matching) != 1 or (source_id is not None and not _same_identity(matching[0].get("id"), source_id)):
            raise OperationContractError("AMBIGUOUS_SFX_SOURCE", "Existing SFX media must resolve to its one exact active AudioFileSource.")
        source = matching[0]
        if not _object_class_matches(source.get("classId"), target.get("audio_source_class_id")):
            raise OperationContractError("INVALID_READBACK", "Existing SFX source class differs from its sealed live semantic class.")
        source_id = source["id"]
        language = source.get("audioSource:language")
        if not isinstance(language, Mapping) or language.get("name") != "SFX":
            raise OperationContractError("INVALID_READBACK", "The existing AudioFileSource must belong to SFX.")
        original = _secure_import_filesystem_path(
            Path(_localize_waapi_file_path(source.get("originalWavFilePath" if version == "2021.1" else "originalFilePath"))),
            field="existing SFX originalFilePath", require_directory=False,
        )
        try:
            relative = original.relative_to(originals / "SFX")
        except ValueError as exc:
            raise OperationContractError("UNSAFE_ORIGINALS_PATH", "Existing SFX media must remain inside the live Originals/SFX root.") from exc
        source_proof = target["source_file"]
        requested_filename = (PureWindowsPath(source_proof.get("relative_path", "")).name
            if source_proof.get("kind") == "inline_base64" else Path(source_proof.get("path", "")).name)
        if original.name != requested_filename:
            raise OperationContractError("SFX_SOURCE_FILENAME_MISMATCH", "Existing SFX replacement must retain its attested source filename.")
        if version == "2021.1":
            active_id = _legacy_sfx_active_source(before[0], snapshot, source_class=target.get("audio_source_class_id"))
            if not _same_identity(source_id, active_id):
                raise OperationContractError("AMBIGUOUS_SFX_SOURCE", "Existing SFX media must resolve to its one exact active AudioFileSource.")
        subfolder = "\\".join(relative.parent.parts)
        if subfolder:
            subfolder = normalize_originals_subfolder(subfolder, field="existing SFX Originals subfolder")
        supplied = row.get("originalsSubFolder")
        if supplied is not None and supplied != subfolder:
            raise OperationContractError("SFX_SOURCE_PLACEMENT_CONFLICT", "Existing SFX replacement cannot change its attested Originals subfolder.")
        if subfolder:
            row["originalsSubFolder"] = subfolder
            target["requested_originals_subfolder"] = subfolder
        target["existing_sfx_source_id"] = source_id
        target["existing_sfx_source_snapshot"] = snapshot
        if version == "2021.1":
            try:
                target["existing_sfx_source_file_proof"] = import_regular_file_proof(str(original), field="existing SFX active original")
            except ImportContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    return {**dict(dispatch_args), "imports": rows}


def _import_requires_explicit_source(target: Mapping[str, Any]) -> bool:
    if _object_type_token(target.get("requested_object_type")) == "audiofilesource":
        return False  # The terminal native target already is the exact Source.
    return target.get("media_expected") is True and (
        bool(target.get("validated_properties") or target.get("validated_references"))
        or isinstance(target.get("switch_assignment_binding"), Mapping)
        or isinstance(target.get("dialogue_association_binding"), Mapping)
        or (bool(target.get("pre_state_rows"))
            and _localized_import_read_language(target.get("requested_language")) is not None
            and "requested_audio_source_notes" in target)
        or (
            _object_type_token(target.get("metadata_object_type")) == "musictrack"
            and isinstance(target.get("expected_audio_file_source_result_path"), str)
        )
    )


def _is_tab_audio_file_source_target(target: Mapping[str, Any], source_operation: Any) -> bool:
    return (source_operation == "audio.importTabDelimited"
            and target.get("media_expected") is True
            and _object_type_token(target.get("requested_object_type")) == "audiofilesource")


def _is_ordinary_audio_file_source_target(target: Mapping[str, Any], source_operation: Any) -> bool:
    return (source_operation == "audio.import" and target.get("media_expected") is True
            and _object_type_token(target.get("requested_object_type")) == "audiofilesource")


def _is_explicit_import_source_target(target: Mapping[str, Any], source_operation: Any) -> bool:
    return (_is_tab_audio_file_source_target(target, source_operation)
            or _is_ordinary_audio_file_source_target(target, source_operation))


def _prepare_sound_import_source(target: dict[str, Any], *, index: int, version: str,
                                    source_operation: str,
                                    replace_owner: bool = False,
                                    roles: dict[str, ResolvedObject], path_snapshots: list[dict[str, Any]],
                                    read: ReadCall) -> None:
    """Bind the exact named Source and its Sound without replacing the owner."""
    owner_path = target["canonical_parent_path"]
    fields = [*IDENTITY_RETURN_FIELDS, "classId", "@IsVoice"]
    owners = _read_object_path_rows(owner_path, fields=fields, read=read)
    if len(owners) > 1:
        raise OperationContractError("AMBIGUOUS_IDENTITY", "A named Source requires one exact Sound owner.")
    owner_type = _object_type_token(target.get("requested_source_owner_type", "Sound"))
    if owner_type not in {"sound", "soundsfx", "soundvoice"}:
        raise OperationContractError("INVALID_TARGET_TYPE", "Explicit media Sources require a Sound SFX or Sound Voice owner.")
    expected_voice = target.get("requested_language") != "SFX"
    if owner_type == "soundvoice" and not expected_voice or owner_type == "soundsfx" and expected_voice:
        raise OperationContractError("INVALID_TARGET_TYPE", "The named Source language must match its typed Sound owner.")
    target["explicit_source_owner_path"] = owner_path
    if source_operation == "audio.import":
        target["ordinary_source_owner_path"] = owner_path
        target["ordinary_source_replaces_existing"] = False
    else:
        target["table_source_binding"] = True
    if not owners:
        if target["pre_state_rows"] or owner_type == "sound":
            raise OperationContractError("INVALID_TARGET_TYPE", "A missing Source owner requires its explicit typed Sound kind.")
        # Its exact absence was already sealed by anchor discovery.
        return
    owner = owners[0]
    if (not _valid_object_id(owner.get("id")) or owner.get("path") != owner_path
            or owner.get("name") != owner_path.rpartition("\\")[2]
            or _object_type_token(owner.get("type")) != "sound"
            or not _object_class_matches(owner.get("classId"), target.get("source_owner_class_id"))
            or (not replace_owner and _field_value(owner, "@IsVoice") is not expected_voice)
            or type(_field_value(owner, "@IsVoice")) is not bool
            or owner_type == "soundvoice" and not expected_voice
            or owner_type == "soundsfx" and expected_voice):
        raise OperationContractError("INVALID_TARGET_TYPE", "The named Source requires its exact Sound parent and matching Voice kind.")
    snapshot = _localized_source_snapshot(owner["id"], read=read, preserve_media_version=version)
    candidates = [row for row in snapshot["rows"]
        if str(row.get("path", "")).casefold() == target["canonical_target_path"].casefold()]
    if source_operation == "audio.importTabDelimited" and target.get("requested_target_id") is not None:
        candidates = [row for row in candidates if _same_identity(row.get("id"), target["requested_target_id"])]
    before = target["pre_state_rows"]
    if before and (not _same_identity(_reference_identity(before[0].get("parent")), owner["id"])
            or before[0].get("name") != target["canonical_target_path"].rpartition("\\")[2]):
        raise OperationContractError("INVALID_TARGET_TYPE", "The selected Source must retain its exact name and Sound parent.")
    if not replace_owner and (len(candidates) != len(before) or any(
            not _same_identity(row.get("id"), before[0].get("id"))
            or not _object_class_matches(row.get("classId"), target.get("audio_source_class_id"))
            or _import_language_name(row.get("audioSource:language")) != target.get("requested_language")
            for row in candidates)):
        raise OperationContractError("AMBIGUOUS_SOURCE_WIRE_PATH", "The named Source path must be absent or identify its exact GUID, class, owner and language across all languages.")
    target["explicit_source_owner"] = owner
    target["localized_source_snapshot"] = snapshot
    if replace_owner:
        target["replaced_source_owner_id"] = owner["id"]
        collision = ResolvedObject(identity=ObjectIdentity(path=owner_path), object=owner["id"], resolution="live-path", row=owner)
        _reject_protected_replace_boundary(collision)
        target["source_owner_replace_subtree"] = _capture_replace_subtree_snapshot(collision, read=read)
    roles[f"targets[{index}].source_owner"] = ResolvedObject(
        identity=ObjectIdentity(path=owner_path), object=owner["id"], resolution="live-path", row=owner)
    path_snapshots.append({"path": owner_path, "fields": fields, "rows": owners})


def _require_unique_import_source_wire_path(target: Mapping[str, Any], snapshot: Mapping[str, Any]) -> None:
    """An unchanged path-spelled TSV must select its exact Source globally.

    Import language scopes the observation, not the native objectPath lookup.
    Reuse the complete owned child snapshot without filtering its languages.
    """
    path = target.get("canonical_target_path")
    candidates = [row for row in snapshot["rows"]
        if isinstance(path, str) and str(row.get("path", "")).casefold() == path.casefold()]
    if not target.get("pre_state_rows"):
        if candidates:
            raise OperationContractError("AMBIGUOUS_SOURCE_WIRE_PATH", "A new exact-table Source wire path must remain absent across all languages.",
                details={"path": path, "candidate_ids": [row.get("id") for row in candidates]})
        return
    if len(candidates) != 1:
        raise OperationContractError("AMBIGUOUS_SOURCE_WIRE_PATH", "The unchanged TSV Source path must identify one child across all languages.",
            details={"path": path, "candidate_count": len(candidates), "candidate_ids": [row.get("id") for row in candidates]})
    source = candidates[0]
    if (not _same_identity(source.get("id"), target.get("preexisting_id"))
            or _object_type_token(source.get("type")) != "audiofilesource"
            or not _object_class_matches(source.get("classId"), target.get("audio_source_class_id"))
            or not _same_identity(_reference_identity(source.get("parent")), snapshot.get("owner_id"))):
        raise OperationContractError("SOURCE_WIRE_IDENTITY_MISMATCH", "The unique TSV Source path must match its exact selected GUID, class and parent.",
            details={"path": path, "selected_id": target.get("preexisting_id"), "actual": source})


def _reconcile_import_media_ownership(targets: Sequence[Mapping[str, Any]]) -> None:
    """One logical row owns each actual language-scoped media Source."""
    claims: dict[tuple[str, ...], tuple[int, Mapping[str, Any]]] = {}
    for index, target in enumerate(targets):
        source_path = target.get("expected_audio_file_source_result_path")
        if target.get("media_expected") is not True or not isinstance(source_path, str):
            continue
        language = target.get("requested_language")
        if not isinstance(language, str):
            raise OperationContractError("INVALID_PREVIEW", "A media Source ownership claim lacks its requested language.")
        source_id = target.get("localized_audio_file_source_id") or target.get("existing_sfx_source_id")
        explicit_rows = target.get("explicit_audio_file_source_pre_state_rows")
        if source_id is None and isinstance(explicit_rows, list) and len(explicit_rows) == 1:
            source_id = explicit_rows[0].get("id")
        keys = [("path", source_path.casefold(), language.casefold())]
        if _valid_object_id(source_id):
            keys.append(("id", source_id.casefold()))
        for key in keys:
            prior = claims.get(key)
            if prior is not None:
                prior_index, prior_target = prior
                raise OperationContractError(
                    "DUPLICATE_TARGET",
                    "Only one import row may own media for each language-scoped AudioFileSource.",
                    details={
                        "source_path": source_path,
                        "source_id": source_id,
                        "language": language,
                        "rows": [prior_target.get("row_number", prior_index), target.get("row_number", index)],
                        "target_paths": [prior_target.get("canonical_target_path"), target.get("canonical_target_path")],
                    },
                )
        for key in keys:
            claims[key] = (index, target)
