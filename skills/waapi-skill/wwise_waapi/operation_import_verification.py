"""Reconcile the versioned import result and every bound target with live readbacks."""

from __future__ import annotations

from typing import Any, Mapping

from . import operation_switch_assignment as switch_assignment
from .builders.identity import OBJECT_GET_URI
from .builders.switchcontainer import GET_ASSIGNMENTS_URI as SWITCHCONTAINER_GET_ASSIGNMENTS_URI
from .identity_limits import MULTI_IDENTITY_READ_MAX_IDS
from .operation_contracts import OperationContractError, ReadCall
from .operation_field_values import _native_snapshot_equal, _typed_value_equal
from .operation_identity import IDENTITY_RETURN_FIELDS
from .operation_import import (
    ImportContractError,
    expected_audio_file_source_result_path,
    regular_file_proof as import_regular_file_proof,
    verify_regular_file_proof as verify_import_file_proof,
)
from .operation_import_associations import _read_import_dialogue_referrers
from .operation_import_originals import (
    _import_file_path_key,
    _import_language_name,
    _import_originals_root_from_context,
    _import_originals_subfolder_matches,
    _import_relative_original_path,
    _localized_import_read_language,
)
from .operation_import_sources import (
    _existing_sfx_source_snapshot,
    _import_requires_explicit_source,
    _is_explicit_import_source_target,
    _is_ordinary_audio_file_source_target,
    _is_tab_audio_file_source_target,
    _legacy_sfx_active_source,
    _localized_generated_source_path,
    _localized_import_source_preservation,
    _localized_source_snapshot,
)
from .operation_import_targets import (
    _IMPORT_EVENT_ACTION_FIELDS_BY_VERSION,
    _IMPORT_EVENT_ACTION_TYPES_BY_VERSION,
    _import_audio_source_return_fields,
    _import_object_type_matches,
    _import_target_return_fields,
)
from .operation_languages import _read_import_language_inventory
from .operation_object_reads import (
    _PLUGIN_GUID,
    _dedupe_fields,
    _object_class_matches,
    _object_type_token,
    _valid_object_id,
)
from .operation_readbacks import (
    field_value as _field_value,
    identity_key as _identity_key,
    object_rows as _rows,
    parent_value as _parent_value,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)
from .operation_switch_assignment import SWITCH_GROUP_REFERENCE
from .operation_verification import (
    VerificationResult,
    _execution_payload,
    _log_entry_is_error,
    _verification,
)
from .versions import SUPPORTED_WWISE_VERSION_KEYS


def _music_import_clip_media_evidence(
    track: Mapping[str, Any], *, copied_path: Any, version: str, read: ReadCall,
) -> dict[str, Any]:
    """Prove a Clip owned by this Track uses the imported media, not a source GUID link."""
    readbacks: list[dict[str, Any]] = []

    def references(value: Any) -> list[str]:
        if not isinstance(value, list) or len(value) > MULTI_IDENTITY_READ_MAX_IDS:
            raise OperationContractError("INVALID_READBACK", "Music list must be a bounded reference array.")
        ids = [row.get("id") if isinstance(row, Mapping) else None for row in value]
        if not all(_valid_object_id(item) for item in ids) or len(set(ids)) != len(ids):
            raise OperationContractError("INVALID_READBACK", "Music list has malformed or duplicate identities.")
        return ids

    def batch(ids: list[str], fields: list[str], expected_types: set[str]) -> list[dict[str, Any]]:
        if not ids:
            return []
        if len(ids) > MULTI_IDENTITY_READ_MAX_IDS or len(set(ids)) != len(ids):
            raise OperationContractError("INVALID_READBACK", "Music list read exceeds its unique identity bound.")
        args, options = {"from": {"id": ids}}, {"return": fields}
        result = read(OBJECT_GET_URI, args, options)
        if not isinstance(result, Mapping):
            raise OperationContractError("INVALID_READBACK", "Music list readback must be an object.")
        readbacks.append({"uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
        rows = _rows(result)
        actual = [row.get("id") for row in rows]
        if (len(actual) != len(ids) or not all(_valid_object_id(value) for value in actual)
                or set(actual) != set(ids)
                or any(_object_type_token(row.get("type")) not in expected_types for row in rows)):
            raise OperationContractError("INVALID_READBACK", "Music list readback changed identity or type.")
        return rows

    sequence_ids = references(track.get("@Sequences"))
    sequences = batch(sequence_ids, ["id", "type", "@Clips"], {"musictracksequence"})
    clip_ids = [clip for row in sequences for clip in references(row.get("@Clips", []))]
    field = "originalWavFilePath" if version == "2021.1" else "originalFilePath"
    # A Track may also contain MIDI/event clips. Read their exact type first;
    # only MusicClip can establish this WAV/AMB import's media postcondition.
    clips = batch(clip_ids, ["id", "type", field], {"musicclip", "musicclipmidi", "musiceventcue"})
    expected_key = _import_file_path_key(copied_path)
    matched = [row["id"] for row in clips
               if _object_type_token(row.get("type")) == "musicclip" and expected_key is not None
               and _import_file_path_key(row.get(field)) == expected_key]
    return {"ok": bool(matched), "matching_clip_ids": matched,
            "scope": "same_track_clip_media_path_not_source_guid_reference", "readbacks": readbacks}


def _normalize_import_event_action_type(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _import_event_action_target_matches(
    value: Any,
    *,
    expected_id: Any,
    expected_path: str,
) -> bool:
    if not _valid_object_id(expected_id) or not expected_path.startswith("\\"):
        return False
    if isinstance(value, Mapping):
        compared = False
        if "id" in value:
            compared = True
            if not _same_identity(value.get("id"), expected_id):
                return False
        if "path" in value:
            compared = True
            if not _same_identity(value.get("path"), expected_path):
                return False
        if "object" in value:
            compared = True
            if not _import_event_action_target_matches(
                value.get("object"),
                expected_id=expected_id,
                expected_path=expected_path,
            ):
                return False
        return compared
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return _same_identity(value, expected_id) or _same_identity(value, expected_path)
    return False


def _audio_import_log_entry_is_well_formed(row: Mapping[str, Any]) -> bool:
    severity = row.get("severity")
    message = row.get("message")
    index = row.get("index")
    recognized = {"normal", "message", "warning", "error", "fatal", "fatal error"}
    return (
        isinstance(severity, str)
        and severity.casefold() in recognized
        and isinstance(message, str)
        and (index is None or (not isinstance(index, bool) and isinstance(index, (int, float))))
    )


def verify(
    *, operation: str, plan: Mapping[str, Any], execution_result: Mapping[str, Any],
    read_call: ReadCall, assertions, readbacks, check, check_result_schema,
    read_object, read_direct_children,
) -> VerificationResult:
    success_status = "verified"
    verification_strength = "operation_specific_readback"
    business_state_verified = True
    source_operation = plan.get("source_operation")
    version = plan.get("version")
    uri = plan.get("uri")
    import_operation = plan.get("import_operation")
    result_contract = plan.get("result_contract")
    native_directive_boundaries = plan.get("native_directive_boundaries", [])
    expected_uri = (
        {
            "audio.import": "ak.wwise.core.audio.import",
            "audio.importTabDelimited": "ak.wwise.core.audio.importTabDelimited",
        }.get(source_operation)
        if isinstance(source_operation, str)
        else None
    )
    if (
        not isinstance(source_operation, str)
        or source_operation not in {"audio.import", "audio.importTabDelimited"}
        or operation != source_operation
        or uri != expected_uri
        or not isinstance(version, str)
        or version not in SUPPORTED_WWISE_VERSION_KEYS
        or not isinstance(import_operation, str)
        or import_operation not in {"createNew", "useExisting", "replaceExisting"}
        or plan.get("error_log_is_failure") is not True
        or not isinstance(native_directive_boundaries, list)
        or not all(
            boundary
            in {
                "decision_path_sequence_not_read_back",
                "dialogue_event_result_and_target_verified_side_effect_not_fully_reconstructed",
                "switch_assignment_result_and_target_verified_side_effect_not_fully_reconstructed",
            }
            for boundary in native_directive_boundaries
        )
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio import verification metadata is malformed or inconsistent.",
        )
    expected_result_contract = (
        "required_log_files_objects"
        if source_operation == "audio.import" and version in {"2023.1", "2024.1", "2025.1"}
        else "objects_only"
    )
    if result_contract != expected_result_contract:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio import result contract does not match its URI and version.",
            details={
                "source_operation": source_operation,
                "version": version,
                "expected": expected_result_contract,
                "actual": result_contract,
            },
            )
    if native_directive_boundaries:
        success_status = "result_schema_checked"
        verification_strength = "operation_specific_readback_with_explicit_native_directive_boundary"
        business_state_verified = False

    check_result_schema(str(uri), str(version))
    payload = _execution_payload(execution_result)
    expected_result_keys = (
        {"log", "files", "objects"}
        if expected_result_contract == "required_log_files_objects"
        else {"objects"}
    )
    objects_value = payload.get("objects")
    object_rows = (
        [dict(row) for row in objects_value if isinstance(row, Mapping)]
        if isinstance(objects_value, list)
        else []
    )
    shape_ok = (
        set(payload) == expected_result_keys
        and isinstance(objects_value, list)
        and len(object_rows) == len(objects_value)
    )
    log_rows: list[dict[str, Any]] = []
    result_files: list[str] = []
    if expected_result_contract == "required_log_files_objects":
        log_value = payload.get("log")
        files_value = payload.get("files")
        log_rows = (
            [dict(row) for row in log_value if isinstance(row, Mapping)]
            if isinstance(log_value, list)
            else []
        )
        result_files = [item for item in files_value if isinstance(item, str)] if isinstance(files_value, list) else []
        shape_ok = (
            shape_ok
            and isinstance(log_value, list)
            and len(log_rows) == len(log_value)
            and isinstance(files_value, list)
            and len(result_files) == len(files_value)
        )
    check(
        "closed import result has the exact versioned shape",
        shape_ok,
        {
            "source_operation": source_operation,
            "version": version,
            "expected_keys": sorted(expected_result_keys),
            "actual_keys": sorted(str(key) for key in payload),
        },
    )
    if expected_result_contract == "required_log_files_objects":
        well_formed_logs = all(_audio_import_log_entry_is_well_formed(row) for row in log_rows)
        check("closed import log entries are well formed", well_formed_logs, log_rows)
        error_logs = [row for row in log_rows if _log_entry_is_error(row)]
        check("closed import log contains no error", not error_logs, error_logs)

    raw_targets = plan.get("targets")
    if (
        not isinstance(raw_targets, list)
        or not raw_targets
        or not all(isinstance(row, Mapping) for row in raw_targets)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio import verification targets are malformed or empty.",
        )
    targets = [dict(row) for row in raw_targets]
    if isinstance(plan.get("owner_only_language_inventory"), Mapping):
        actual_languages = _read_import_language_inventory(version, read=read_call)
        check("owner-only TSV preserves the live Project language inventory",
              actual_languages == plan["owner_only_language_inventory"],
              {"expected": plan["owner_only_language_inventory"], "actual": actual_languages})
    originals_context = plan.get("originals_context")
    media_present = any(
        target.get("media_expected") is True
        or (
            target.get("media_expected") is None
            and isinstance(target.get("source_file"), Mapping)
        )
        for target in targets
    )
    if media_present:
        originals_root: str | None = _import_originals_root_from_context(
            originals_context,
            version=version,
        )
    else:
        if originals_context is not None:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "A structure-only import must not bind an Originals filesystem context.",
            )
        originals_root = None
    raw_allowed_result_paths = plan.get("allowed_result_paths")
    if (
        not isinstance(raw_allowed_result_paths, list)
        or not raw_allowed_result_paths
        or not all(isinstance(path, str) and path.startswith("\\") for path in raw_allowed_result_paths)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio import result-path allowlist is malformed or empty.",
        )
    allowed_result_paths = {path.casefold() for path in raw_allowed_result_paths}
    target_paths: list[str] = []
    expected_source_paths: list[str] = []
    expected_target_types: dict[str, str] = {}
    event_paths: list[str] = []
    event_action_fields = _IMPORT_EVENT_ACTION_FIELDS_BY_VERSION.get(version)
    event_action_types = _IMPORT_EVENT_ACTION_TYPES_BY_VERSION.get(version)
    if not isinstance(event_action_fields, tuple) or not isinstance(event_action_types, Mapping):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio import Event verification lacks a versioned readback contract.",
            details={"version": version},
        )
    for target in targets:
        target_path = target.get("canonical_target_path")
        source_proof = target.get("source_file")
        media_expected = target.get("media_expected")
        if media_expected is None:
            # Backward-compatible interpretation for sealed v1 previews
            # produced before structure-only rows were introduced.
            media_expected = isinstance(source_proof, Mapping)
        source_kind = (
            source_proof.get("kind", "regular_file")
            if isinstance(source_proof, Mapping)
            else None
        )
        pre_state_rows = target.get("pre_state_rows")
        expected_source_path = target.get(
            "expected_audio_file_source_result_path"
        )
        notes_destination = target.get("requested_notes_destination")
        if (
            not isinstance(target_path, str)
            or not target_path.startswith("\\")
            or not isinstance(media_expected, bool)
            or (
                media_expected
                and (
                    not isinstance(source_proof, Mapping)
                    or source_kind not in {"regular_file", "inline_base64"}
                    or not isinstance(source_proof.get("sha256"), str)
                )
            )
            or (not media_expected and source_proof is not None)
            or not isinstance(pre_state_rows, list)
            or len(pre_state_rows) > 1
            or not all(isinstance(row, Mapping) for row in pre_state_rows)
            or any(
                field_name in target and not isinstance(target.get(field_name), str)
                for field_name in (
                    "requested_object_type",
                    "requested_language",
                    "requested_originals_subfolder",
                    "requested_notes",
                    "requested_audio_source_notes",
                )
            )
            or notes_destination not in {"target_object", "audio_file_source"}
            or (
                "requested_event" in target
                and not isinstance(target.get("requested_event"), Mapping)
            )
            or (
                "validated_properties" in target
                and (
                    not isinstance(target.get("validated_properties"), list)
                    or not all(
                        isinstance(item, Mapping)
                        and isinstance(item.get("name"), str)
                        and isinstance(item.get("metadata_type"), str)
                        for item in target.get("validated_properties", [])
                    )
                )
            )
            or (
                "validated_references" in target
                and (
                    not isinstance(target.get("validated_references"), list)
                    or not all(
                        isinstance(item, Mapping)
                        and isinstance(item.get("name"), str)
                        and _valid_object_id(item.get("target_id"))
                        for item in target.get("validated_references", [])
                    )
                )
            )
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "A closed audio import target oracle is malformed.",
                details={"target": target},
            )
        if media_expected:
            source_name_path = (
                source_proof.get("path")
                if source_kind == "regular_file"
                else source_proof.get("relative_path")
            )
            if not isinstance(source_name_path, str):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed audio import source proof lacks its filename.",
                    details={"target_path": target_path, "source_proof": source_proof},
                )
            try:
                derived_source_path = expected_audio_file_source_result_path(
                    target_path,
                    source_name_path,
                    target_is_audio_file_source=_is_explicit_import_source_target(target, source_operation),
                )
            except ImportContractError as exc:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed audio import target has an unsafe AudioFileSource result path.",
                    details=exc.as_dict(),
                ) from exc
        else:
            derived_source_path = None
        if source_operation == "audio.import" and _import_requires_explicit_source(target):
            derived_source_path = _localized_generated_source_path(target, derived_source_path)
        if expected_source_path != derived_source_path:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "A closed audio import target has a drifted AudioFileSource result path.",
                details={
                    "target_path": target_path,
                    "expected": derived_source_path,
                    "actual": expected_source_path,
                },
            )
        explicit_source_pre_state = target.get(
            "explicit_audio_file_source_pre_state_rows"
        )
        requires_explicit_source_pre_state = (
            source_operation == "audio.import"
            and _import_requires_explicit_source({**target, "media_expected": media_expected})
        )
        if requires_explicit_source_pre_state != (
            explicit_source_pre_state is not None
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Explicit AudioFileSource pre-state evidence does not match the dynamic media topology.",
                details={
                    "target_path": target_path,
                    "required": requires_explicit_source_pre_state,
                    "present": explicit_source_pre_state is not None,
                },
            )
        if explicit_source_pre_state is not None:
            if (
                not isinstance(explicit_source_pre_state, list)
                or len(explicit_source_pre_state) > 1
                or not all(
                    isinstance(row, Mapping)
                    for row in explicit_source_pre_state
                )
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "An explicit AudioFileSource pre-state is not bound to one dynamic media target.",
                    details={"target_path": target_path},
                )
            if explicit_source_pre_state:
                explicit_source_row = explicit_source_pre_state[0]
                if (
                    not _valid_object_id(explicit_source_row.get("id"))
                    or explicit_source_row.get("path") != expected_source_path
                    or _object_type_token(explicit_source_row.get("type"))
                    != "audiofilesource"
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "An explicit AudioFileSource pre-state lacks its exact path, type, or GUID.",
                        details={
                            "target_path": target_path,
                            "source_path": expected_source_path,
                            "source_pre_state": explicit_source_row,
                        },
                    )
                if import_operation == "createNew":
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A closed createNew import cannot claim an existing explicit AudioFileSource.",
                        details={
                            "target_path": target_path,
                            "source_path": expected_source_path,
                        },
                    )
        target_paths.append(target_path.casefold())
        expected_target_types[target_path.casefold()] = str(
            target.get("requested_object_type", "Sound")
        )
        if isinstance(expected_source_path, str):
            expected_source_paths.append(expected_source_path.casefold())
        preexisting_id = target.get("preexisting_id")
        if pre_state_rows:
            pre_state_id = pre_state_rows[0].get("id")
            if (
                not _valid_object_id(pre_state_id)
                or not _valid_object_id(preexisting_id)
                or not _same_identity(pre_state_id, preexisting_id)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed audio import target has inconsistent pre-state identity evidence.",
                    details={"target_path": target_path},
                )
        elif preexisting_id is not None:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "A closed audio import target claims a pre-existing GUID without a pre-state row.",
                details={"target_path": target_path},
            )
        if import_operation == "createNew" and pre_state_rows:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "A closed createNew import target must have been absent at preview time.",
                details={"target_path": target_path},
            )
        expected_notes_destination = (
            "audio_file_source"
            if source_operation == "audio.import" and import_operation == "useExisting" and bool(pre_state_rows)
            and not _is_ordinary_audio_file_source_target(target, source_operation)
            else "target_object"
        )
        if notes_destination != expected_notes_destination:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "A closed audio import target has a drifted Notes destination.",
                details={
                    "target_path": target_path,
                    "expected": expected_notes_destination,
                    "actual": notes_destination,
                },
            )
        if (
            notes_destination == "audio_file_source"
            and "requested_notes" in target
            and "requested_audio_source_notes" in target
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "An existing useExisting target cannot bind both Notes fields to one AudioFileSource.",
                details={"target_path": target_path},
            )
        if "requested_dialogue_event" in target:
            binding = target.get("dialogue_association_binding")
            event = target["requested_dialogue_event"]
            if (not isinstance(event, Mapping) or set(event) - {"path", "existing_id", "conditions", "probability", "weight"} or not isinstance(binding, Mapping)
                    or event.get("path") != binding.get("path") or not isinstance(binding.get("before"), list)):
                raise OperationContractError("INVALID_PREVIEW", "Dialogue association must retain its closed Event and complete owner prestate binding.")
        validated_events = target.get("validated_events")
        events = (
            validated_events
            if isinstance(validated_events, list)
            else (
                [target["requested_event"]]
                if isinstance(target.get("requested_event"), Mapping)
                else []
            )
        )
        event_pre_state = target.get("event_pre_state")
        if events and not isinstance(event_pre_state, list):
            event_pre_state = [
                {
                    "path": events[0].get("path"),
                    "rows": target.get("event_pre_state_rows"),
                }
            ]
        if not isinstance(event_pre_state, list):
            event_pre_state = []
        if len(events) != len(event_pre_state):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed import Event pre-state does not match the sealed Event list.",
                details={"target_path": target_path},
            )
        for event, pre_state in zip(events, event_pre_state, strict=True):
            if not isinstance(event, Mapping) or not isinstance(pre_state, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed import Event entry is malformed.",
                )
            event_path = event.get("path")
            event_action = event.get("action")
            event_pre_state_rows = pre_state.get("rows")
            if (
                set(event) != {"path", "action"}
                or not isinstance(event_path, str)
                or not event_path.startswith("\\")
                or not isinstance(event_action, str)
                or event_action not in event_action_types
                or event_pre_state_rows != []
                or pre_state.get("path") != event_path
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed audio import Event oracle must bind one supported action to a distinct absent Event path.",
                    details={
                        "version": version,
                        "target_path": target_path,
                        "event": dict(event),
                        "event_pre_state_rows": event_pre_state_rows,
                    },
                )
            event_paths.append(event_path.casefold())
    if len(target_paths) != len(set(target_paths)):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio import verification target paths must be unique.",
        )
    if len(expected_source_paths) != len(set(expected_source_paths)):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio import AudioFileSource result paths must be unique.",
        )
    if any(path not in allowed_result_paths for path in expected_source_paths):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio import result-path allowlist omits a sealed AudioFileSource path.",
        )
    if len(event_paths) != len(set(event_paths)):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio import Event paths must be unique per import row.",
        )
    for target in targets:
        for binding in target.get("dialogue_association_bindings", []):
            expected_target_types[binding["path"].casefold()] = "DialogueEvent"
        if _is_ordinary_audio_file_source_target(target, source_operation) or target.get("table_source_binding") is True:
            owner_path = target.get("explicit_source_owner_path", target.get("ordinary_source_owner_path"))
            replacement_field = "table_source_replaces_existing" if source_operation == "audio.importTabDelimited" else "ordinary_source_replaces_existing"
            if (owner_path != target["canonical_parent_path"]
                    or target.get(replacement_field) is not (import_operation == "replaceExisting" and bool(target["pre_state_rows"]))):
                raise OperationContractError("INVALID_PREVIEW", "The named Source must retain its exact owner and replacement scope.")
            expected_target_types[owner_path.casefold()] = "Sound"
            retired_owner = target.get("replaced_source_owner_id")
            if retired_owner is not None and (source_operation != "audio.importTabDelimited"
                    or import_operation != "replaceExisting"
                    or sum(other["canonical_target_path"] == owner_path and _same_identity(other.get("preexisting_id"), retired_owner)
                           for other in targets) != 1):
                raise OperationContractError("INVALID_PREVIEW", "Source owner retirement requires the exact existing Sound declared for replacement.")
    returned_paths = [row.get("path") for row in object_rows]
    expected_source_path_set = set(expected_source_paths)
    unexpected_result_rows: list[dict[str, Any]] = []
    for row in object_rows:
        result_path = row.get("path")
        result_key = result_path.casefold() if isinstance(result_path, str) else None
        expected_target_type = (
            expected_target_types.get(result_key)
            if isinstance(result_key, str)
            else None
        )
        if (
            result_key is None
            or result_key not in allowed_result_paths
            or (
                result_key in expected_source_path_set
                and _object_type_token(row.get("type")) != "audiofilesource"
            )
            or (
                expected_target_type is not None
                and not _import_object_type_matches(
                    row.get("type"),
                    expected_target_type,
                )
            )
        ):
            unexpected_result_rows.append(row)
    normalized_returned_paths = [path.casefold() for path in returned_paths if isinstance(path, str)]
    check(
        "closed import result contains only sealed targets, AudioFileSources, or missing ancestors",
        not unexpected_result_rows
        and len(normalized_returned_paths) == len(returned_paths)
        and len(normalized_returned_paths) == len(set(normalized_returned_paths)),
        {
            "allowed_paths": sorted(allowed_result_paths),
            "returned_paths": returned_paths,
            "unexpected_rows": unexpected_result_rows,
        },
    )

    for ordinal, target in enumerate(targets):
        target_path = str(target["canonical_target_path"])
        target_number = target.get("index", target.get("row_number", ordinal))
        label = f"import target {target_number}"
        verified_switch_referrers: set[str] = set()
        source_proof = target.get("source_file")
        media_expected = target.get("media_expected")
        if media_expected is None:
            media_expected = isinstance(source_proof, Mapping)
        source_kind = (
            source_proof.get("kind", "regular_file")
            if isinstance(source_proof, Mapping)
            else None
        )
        read_language = _localized_import_read_language(
            target.get("requested_language")
        )
        if source_kind == "regular_file" and isinstance(source_proof, Mapping):
            try:
                current_source_proof = verify_import_file_proof(
                    source_proof,
                    field=f"{label} source_file",
                )
            except ImportContractError as exc:
                check(f"{label} source WAV still matches its preview proof", False, exc.as_dict())
            else:
                check(
                    f"{label} source WAV still matches its preview proof",
                    current_source_proof.get("sha256") == source_proof.get("sha256"),
                    {
                        "path": current_source_proof.get("path"),
                        "sha256": current_source_proof.get("sha256"),
                    },
                )
        elif source_kind == "inline_base64" and isinstance(source_proof, Mapping):
            check(
                f"{label} inline WAV proof is sealed",
                isinstance(source_proof.get("relative_path"), str)
                and isinstance(source_proof.get("size"), int)
                and source_proof.get("size", 0) > 0
                and isinstance(source_proof.get("sha256"), str)
                and len(str(source_proof.get("sha256"))) == 64,
                {
                    "relative_path": source_proof.get("relative_path"),
                    "size": source_proof.get("size"),
                    "sha256": source_proof.get("sha256"),
                },
            )
        elif media_expected:
            check(
                f"{label} has one supported source proof",
                False,
                {"source_proof": source_proof},
            )

        returned_matches = [
            row for row in object_rows if _same_identity(row.get("path"), target_path)
        ]
        existing_use_existing = (
            import_operation == "useExisting"
            and bool(target["pre_state_rows"])
        )
        check(
            (
                f"{label} target result is optional but unique"
                if existing_use_existing
                else f"{label} is returned exactly once"
            ),
            (
                len(returned_matches) <= 1
                if existing_use_existing
                else len(returned_matches) == 1
            ),
            {"target_path": target_path, "matches": returned_matches},
        )
        returned_id = returned_matches[0].get("id") if len(returned_matches) == 1 else None
        if len(returned_matches) == 1:
            check(
                f"{label} returned path is exact",
                returned_matches[0].get("path") == target_path,
                {"expected": target_path, "actual": returned_matches[0].get("path")},
            )
            check(
                f"{label} returned a canonical GUID",
                _valid_object_id(returned_id),
                returned_matches[0],
            )

        expected_source_path = target.get(
            "expected_audio_file_source_result_path"
        )
        explicit_source_pre_state = target.get(
            "explicit_audio_file_source_pre_state_rows"
        )
        explicit_source_preexisting_id = (
            explicit_source_pre_state[0].get("id")
            if isinstance(explicit_source_pre_state, list)
            and len(explicit_source_pre_state) == 1
            and isinstance(explicit_source_pre_state[0], Mapping)
            else None
        )
        returned_source_matches = (
            [
                row
                for row in object_rows
                if _same_identity(row.get("path"), expected_source_path)
            ]
            if isinstance(expected_source_path, str)
            else []
        )
        # An unchanged, preview-bound source may be omitted from the native
        # result only when exact live ownership/language/hash and complete
        # source collection proofs below still establish the postcondition.
        sfx_snapshot = target.get("existing_sfx_source_snapshot")
        sfx_source_id = target.get("existing_sfx_source_id")
        bound_sfx_source = (
            isinstance(sfx_source_id, str) and _PLUGIN_GUID.fullmatch(sfx_source_id) is not None
            and isinstance(sfx_snapshot, Mapping) and sfx_snapshot.get("version") == version
            and sfx_snapshot.get("owner_id") == target.get("preexisting_id")
            and target.get("requested_language") == "SFX"
            and isinstance(sfx_snapshot.get("rows"), list)
            and sum(isinstance(row, Mapping) and row.get("id") == sfx_source_id
                    and row.get("path") == expected_source_path
                    and _object_type_token(row.get("type")) == "audiofilesource"
                    and _same_identity(_reference_identity(row.get("parent")), target.get("preexisting_id"))
                    and isinstance(row.get("audioSource:language"), Mapping)
                    and row["audioSource:language"].get("name") == "SFX"
                    for row in sfx_snapshot["rows"]) == 1
        )
        omitted_sound_source = (
            existing_use_existing
            and isinstance(expected_source_path, str)
            and not returned_source_matches
            and (_valid_object_id(target.get("localized_audio_file_source_id")) or bound_sfx_source)
            and (_object_type_token(target.get("requested_object_type", "Sound")) in {"sound", "soundsfx", "soundvoice"}
                 or _is_tab_audio_file_source_target(target, source_operation))
        )
        if isinstance(expected_source_path, str):
            check(
                (
                    f"{label} AudioFileSource is returned exactly once"
                    if existing_use_existing and not omitted_sound_source
                    else f"{label} AudioFileSource result is optional but unique"
                ),
                (
                    len(returned_source_matches) == 1
                    if existing_use_existing and not omitted_sound_source
                    else len(returned_source_matches) <= 1
                ),
                {
                    "expected_path": expected_source_path,
                    "matches": returned_source_matches,
                },
            )
        returned_source_id = (
            returned_source_matches[0].get("id")
            if len(returned_source_matches) == 1
            else None
        )
        if len(returned_source_matches) == 1:
            returned_source = returned_source_matches[0]
            check(
                f"{label} AudioFileSource returned path is exact",
                returned_source.get("path") == expected_source_path,
                {
                    "expected": expected_source_path,
                    "actual": returned_source.get("path"),
                },
            )
            check(
                f"{label} AudioFileSource returned a canonical GUID",
                _valid_object_id(returned_source_id),
                returned_source,
            )
            check(
                f"{label} AudioFileSource returned the exact object type",
                _object_type_token(returned_source.get("type"))
                == "audiofilesource",
                returned_source,
            )

        target_fields = _import_target_return_fields(target, version=version)
        explicit_source_target = _is_explicit_import_source_target(target, source_operation)
        localized_tab_owner = (source_operation == "audio.importTabDelimited" and not explicit_source_target
                               and isinstance(target.get("localized_source_snapshot"), Mapping))
        if localized_tab_owner or target.get("localized_owner_fields") is True:
            target_fields = _dedupe_fields([*target_fields, "@IsVoice"])
        target_rows = read_object(
            path=target_path,
            fields=target_fields,
            language=read_language,
        )
        check(f"{label} exact path resolves once", len(target_rows) == 1, target_rows)
        live_id: Any = None
        live_row: Mapping[str, Any] | None = target_rows[0] if len(target_rows) == 1 else None
        audio_source_row: Mapping[str, Any] | None = None
        if live_row is not None:
            live_id = live_row.get("id")
            source_owner_id = live_id
            ordinary_source = (_is_ordinary_audio_file_source_target(target, source_operation)
                               or target.get("table_source_binding") is True)
            source_owner_path = target.get("explicit_source_owner_path", target.get("ordinary_source_owner_path"))
            if ordinary_source:
                owner_rows = read_object(path=source_owner_path, fields=[*IDENTITY_RETURN_FIELDS, "classId", "@IsVoice"])
                owner = owner_rows[0] if len(owner_rows) == 1 else {}
                source_owner_id = owner.get("id")
                check(f"{label} named Source has its exact Sound owner",
                    _valid_object_id(source_owner_id)
                    and owner.get("path") == source_owner_path
                    and owner.get("name") == source_owner_path.rpartition("\\")[2]
                    and _object_type_token(owner.get("type")) == "sound"
                    and _object_class_matches(owner.get("classId"), target.get("source_owner_class_id"))
                    and _field_value(owner, "@IsVoice") is (target.get("requested_language") != "SFX"), owner_rows)
                returned_owners = [row for row in object_rows if row.get("path") == source_owner_path]
                check(f"{label} returned Sound owner matches its independent live identity",
                    len(returned_owners) <= 1 and all(_same_identity(row.get("id"), source_owner_id) for row in returned_owners),
                    {"live_owner": source_owner_id, "returned_owners": returned_owners})
                check(f"{label} named Source retains its exact requested name",
                    live_row.get("name") == target_path.rpartition("\\")[2],
                    {"expected": target_path.rpartition("\\")[2], "actual": live_row.get("name")})
            elif explicit_source_target:
                source_owner_id = target["explicit_source_owner"]["id"]
            if explicit_source_target:
                owner_before = target.get("explicit_source_owner")
                replaced_owner = target.get("replaced_source_owner_id")
                if replaced_owner is not None:
                    old_owner_rows = read_object(object_id=replaced_owner, fields=IDENTITY_RETURN_FIELDS)
                    check(f"{label} explicit Sound replacement retires and rebinds its owner",
                        _valid_object_id(source_owner_id) and not _same_identity(source_owner_id, replaced_owner) and not old_owner_rows,
                        {"old_owner": replaced_owner, "new_owner": source_owner_id, "old_rows": old_owner_rows})
                elif isinstance(owner_before, Mapping):
                    owner_rows = read_object(object_id=source_owner_id, fields=[*IDENTITY_RETURN_FIELDS, "classId", "@IsVoice"])
                    expected_owner = dict(owner_before)
                    for owner_target in targets:
                        if owner_target["canonical_target_path"] == owner_before["path"] and "requested_notes" in owner_target:
                            expected_owner["notes"] = owner_target["requested_notes"]
                    check(f"{label} exact Source owner is preserved", owner_rows == [expected_owner], {"expected": expected_owner, "actual": owner_rows})
            check(f"{label} live GUID is canonical", _valid_object_id(live_id), live_row)
            check(
                f"{label} exact live path matches",
                live_row.get("path") == target_path,
                {"expected": target_path, "actual": live_row.get("path")},
            )
            if returned_id is not None:
                check(
                    f"{label} result and readback GUIDs match",
                    _same_identity(returned_id, live_id),
                    {"result": returned_id, "readback": live_id},
                )
            binding = target.get("switch_assignment_binding")
            if isinstance(binding, Mapping):
                container_rows = read_object(path=binding["container_path"],
                    fields=[*IDENTITY_RETURN_FIELDS, "classId", SWITCH_GROUP_REFERENCE])
                container_replaced = import_operation == "replaceExisting" and any(
                    replaced.get("preexisting_id") and replaced["canonical_target_path"] == binding["container_path"]
                    for replaced in targets)
                returned_containers = [row for row in object_rows if row.get("path") == binding["container_path"]]
                expected_container_id = (binding["container_id"] if binding["container_id"] is not None and not container_replaced
                    else returned_containers[0].get("id") if len(returned_containers) == 1 else None)
                container_id = container_rows[0].get("id") if len(container_rows) == 1 else None
                # A derived missing ancestor need not be returned as an
                # imported target. Its sealed absence, exact path/class
                # readback and complete group/pairs establish the outcome.
                derived_container = (binding["container_id"] is None and not returned_containers
                    and binding["container_path"] in target.get("missing_ancestor_paths", []))
                container_ok = (len(container_rows) == 1 and _valid_object_id(container_id)
                    and (derived_container or _same_identity(container_id, expected_container_id))
                    and container_rows[0].get("path") == binding["container_path"]
                    and container_rows[0].get("type") == "SwitchContainer"
                    and _object_class_matches(container_rows[0].get("classId"), binding["container_class_id"]))
                check(f"{label} Switch container exact identity and class match", container_ok,
                    {"expected_id": expected_container_id, "rows": container_rows})
                actual_group = switch_assignment.group_reference(container_rows)
                assignment_args = {"id": container_id}
                assignment_result = (read_call(SWITCHCONTAINER_GET_ASSIGNMENTS_URI, assignment_args, {})
                                     if container_ok else {"return": []})
                if container_ok:
                    readbacks.append({"uri": SWITCHCONTAINER_GET_ASSIGNMENTS_URI, "args": assignment_args, "options": {}, "result": dict(assignment_result)})
                replaced_ids = {
                    _identity_key(replaced["preexisting_id"])
                    for replaced in targets
                    if import_operation == "replaceExisting" and replaced.get("preexisting_id")
                }
                expected = ([] if container_replaced else
                            [pair for pair in binding["before"] if pair["child"] not in replaced_ids])
                for assigned_target in targets:
                    other = assigned_target.get("switch_assignment_binding", {})
                    if other.get("container_path") != binding["container_path"]:
                        continue
                    value_ids = other.get("value_ids", [other.get("value_id")])
                    if not value_ids:
                        continue
                    owner_rows = read_object(path=assigned_target["canonical_target_path"], fields=[*IDENTITY_RETURN_FIELDS, "parent"])
                    returned_owners = [row for row in object_rows if _same_identity(row.get("path"), assigned_target["canonical_target_path"])]
                    expected_owner_id = (assigned_target.get("preexisting_id") if import_operation == "useExisting"
                                         and assigned_target.get("pre_state_rows") else
                                         returned_owners[0].get("id") if len(returned_owners) == 1 else None)
                    if (len(owner_rows) != 1 or not _same_identity(owner_rows[0].get("id"), expected_owner_id)
                            or not _same_identity(_reference_identity(owner_rows[0].get("parent")), container_id)):
                        check(f"{label} Switch assignment owner is a direct container child", False, owner_rows)
                        continue
                    for value_id in value_ids:
                        pair = {"child": _identity_key(owner_rows[0]["id"]), "stateOrSwitch": _identity_key(value_id)}
                        if pair not in expected:
                            expected.append(pair)
                expected.sort(key=lambda row: (row["child"], row["stateOrSwitch"]))
                actual = switch_assignment.assignment_snapshot(assignment_result)
                switch_effect_ok = container_ok and _same_identity(actual_group, binding["group_id"]) and actual == expected
                check(f"{label} Switch assignment effect and unrelated pairs preserved", switch_effect_ok,
                    {"expected_group": binding["group_id"], "actual_group": actual_group, "expected_pairs": expected, "actual_pairs": actual})
                if switch_effect_ok:
                    verified_switch_referrers.add(_identity_key(container_id))
            expected_type = target.get("requested_object_type", "Sound")
            check(
                f"{label} reflected type matches the request",
                _import_object_type_matches(live_row.get("type"), expected_type)
                and _object_class_matches(live_row.get("classId"), target.get("metadata_class_id")),
                {"expected": expected_type, "actual": live_row.get("type"),
                    "expected_class": target.get("metadata_class_id"), "actual_class": live_row.get("classId")},
            )
            if target.get("localized_owner_only") is True and existing_use_existing:
                preserved_fields = (["sound:originalWavFilePath", "audioSource:language"] if version == "2021.1"
                    else ["activeSource", "originalFilePath", "sound:originalWavFilePath", "audioSource:language"])
                before_owner = target["pre_state_rows"][0]
                check(f"{label} owner-only TSV preserves the owner media selection and placement",
                      all(_native_snapshot_equal(_field_value(live_row, field), _field_value(before_owner, field))
                          for field in preserved_fields),
                      {"before": {field: _field_value(before_owner, field) for field in preserved_fields},
                       "after": {field: _field_value(live_row, field) for field in preserved_fields}})
            if localized_tab_owner or target.get("localized_owner_fields") is True:
                check(f"{label} localized TSV owner remains a Sound Voice",
                      _field_value(live_row, "@IsVoice") is True,
                      {"is_voice": _field_value(live_row, "@IsVoice")})
            for property_spec in target.get("validated_properties", []):
                property_name = property_spec.get("name")
                expected_value = property_spec.get("value")
                actual_value = _field_value(live_row, f"@{property_name}")
                check(
                    f"{label} property {property_name} matches exactly",
                    _typed_value_equal(
                        actual_value,
                        expected_value,
                        str(property_spec.get("metadata_type", "")),
                    ),
                    {
                        "property": property_name,
                        "expected": expected_value,
                        "actual": actual_value,
                        "metadata_type": property_spec.get("metadata_type"),
                    },
                )
            for reference_spec in target.get("validated_references", []):
                reference_name = reference_spec.get("name")
                expected_reference = reference_spec.get("target_id")
                actual_reference = _reference_identity(
                    _field_value(live_row, f"@{reference_name}")
                )
                check(
                    f"{label} reference {reference_name} matches exactly",
                    _same_identity(actual_reference, expected_reference),
                    {
                        "reference": reference_name,
                        "expected": expected_reference,
                        "actual": actual_reference,
                    },
                )
            notes_destination = target["requested_notes_destination"]
            if (
                "requested_notes" in target
                and notes_destination == "target_object"
            ):
                check(
                    f"{label} notes match exactly",
                    live_row.get("notes") == target.get("requested_notes"),
                    {"expected": target.get("requested_notes"), "actual": live_row.get("notes")},
                )
            elif target["pre_state_rows"] and "owner_only_replace_subtree" not in target:
                before_notes = target["pre_state_rows"][0].get("notes")
                check(
                    f"{label} untouched notes remain unchanged",
                    live_row.get("notes") == before_notes,
                    {"expected": before_notes, "actual": live_row.get("notes")},
                )

            music_media = (
                _object_type_token(expected_type) == "musictrack"
                and media_expected and isinstance(expected_source_path, str)
            )
            active_source_id = _reference_identity(
                _field_value(live_row, "activeSource")
            )
            if explicit_source_target:
                active_source_id = live_id
            elif localized_tab_owner:
                # TSV rows bind the imported filename/language, even when
                # Wwise keeps another Source active. An absent pre-source
                # must instead be established by the unique native result.
                active_source_id = target.get("localized_audio_file_source_id") or returned_source_id
            legacy_bound_sfx = version == "2021.1" and isinstance(sfx_snapshot, Mapping)
            if legacy_bound_sfx:
                def read_sfx_sources(uri, args, options):
                    result = read_call(uri, args, options)
                    readbacks.append({"uri": uri, "args": args, "options": options, "result": result})
                    return result

                try:
                    after_sfx = _existing_sfx_source_snapshot(str(live_id), version=version, read=read_sfx_sources)
                    active_source_id = _legacy_sfx_active_source(live_row, after_sfx, source_class=target.get("audio_source_class_id"))
                except OperationContractError as exc:
                    active_source_id = None
                    check(f"{label} active SFX source has an independent file-path proof", False, exc.as_dict())
                else:
                    check(f"{label} existing SFX source identities and placement preserved",
                          after_sfx == sfx_snapshot, {"expected": sfx_snapshot, "actual": after_sfx})
                    check(f"{label} active SFX source remains the preview-bound GUID",
                          _same_identity(active_source_id, sfx_source_id), {"expected": sfx_source_id, "actual": active_source_id})
            elif music_media or (version == "2021.1" and active_source_id is None):
                active_source_id = (returned_source_id or target.get("localized_audio_file_source_id")
                                    or (sfx_source_id if omitted_sound_source and bound_sfx_source else None))
            if omitted_sound_source:
                check(
                    f"{label} omitted source result has a canonical live active source",
                    _valid_object_id(active_source_id),
                    {"activeSource": _field_value(live_row, "activeSource")},
                )
            if len(returned_source_matches) == 1:
                returned_source = returned_source_matches[0]
                returned_parent_id = _reference_identity(
                    returned_source.get("parent")
                )
                check(
                    f"{label} returned AudioFileSource parent is the live target",
                    _same_identity(returned_parent_id, source_owner_id),
                    {
                        "expected": source_owner_id,
                        "actual": returned_parent_id,
                        "parent": returned_source.get("parent"),
                    },
                )
                if not music_media:
                    check(
                        f"{label} returned AudioFileSource is the active source",
                        _same_identity(returned_source_id, active_source_id),
                        {
                            "result": returned_source_id,
                            "activeSource": active_source_id,
                        },
                    )
            if active_source_id is not None:
                source_fields = _dedupe_fields([*_import_audio_source_return_fields(version=version), "parent"])
                if music_media or omitted_sound_source or legacy_bound_sfx or localized_tab_owner or explicit_source_target:
                    if version == "2021.1":
                        source_fields.append("originalWavFilePath")
                source_rows = read_object(
                    object_id=active_source_id,
                    fields=source_fields,
                    language=read_language,
                )
                check(f"{label} active Audio Source resolves once", len(source_rows) == 1, source_rows)
                if len(source_rows) == 1:
                    audio_source_row = source_rows[0]
                    if media_expected:
                        check(f"{label} actual AudioFileSource class matches live metadata",
                            _object_class_matches(audio_source_row.get("classId"), target.get("audio_source_class_id")),
                            {"expected": target.get("audio_source_class_id"), "actual": audio_source_row.get("classId")})
                        check(f"{label} actual AudioFileSource belongs to the verified target",
                              _object_type_token(audio_source_row.get("type")) == "audiofilesource"
                              and _same_identity(_reference_identity(audio_source_row.get("parent")), source_owner_id),
                              {"target_id": live_id, "source": audio_source_row})
                    if target.get("existing_sfx_source_id") is not None:
                        check(f"{label} reimport preserves the bound SFX source GUID",
                              _same_identity(audio_source_row.get("id"), target["existing_sfx_source_id"]),
                              {"expected": target["existing_sfx_source_id"], "actual": audio_source_row.get("id")})
                    if legacy_bound_sfx:
                        expected_original = next((source.get("originalWavFilePath") for source in sfx_snapshot["rows"]
                                                  if _same_identity(source.get("id"), sfx_source_id)), None)
                        check(f"{label} active SFX original-file path remains bound",
                              expected_original is not None and audio_source_row.get("originalWavFilePath") == expected_original,
                              {"expected": expected_original, "actual": audio_source_row.get("originalWavFilePath")})
                    if target.get("localized_audio_file_source_id") is not None:
                        check(
                            f"{label} reimport preserves the bound localized source GUID",
                            _same_identity(audio_source_row.get("id"), target["localized_audio_file_source_id"]),
                            {"expected": target["localized_audio_file_source_id"], "actual": audio_source_row.get("id")},
                        )
                    if omitted_sound_source:
                        check(
                            f"{label} omitted source result is proven by exact live ownership",
                            _object_type_token(audio_source_row.get("type")) == "audiofilesource"
                            and _same_identity(_reference_identity(audio_source_row.get("parent")), source_owner_id),
                            audio_source_row,
                        )
                    if music_media:
                        check(
                            f"{label} live music source belongs to the Track",
                            _object_type_token(audio_source_row.get("type")) == "audiofilesource"
                            and _same_identity(_reference_identity(audio_source_row.get("parent")), source_owner_id),
                            audio_source_row,
                        )
                    check(
                        f"{label} active Audio Source GUID is stable",
                        _same_identity(audio_source_row.get("id"), active_source_id),
                        {"expected": active_source_id, "actual": audio_source_row.get("id")},
                    )
                    if isinstance(expected_source_path, str):
                        check(
                            f"{label} active Audio Source path matches the sealed result path",
                            audio_source_row.get("path") == expected_source_path,
                            {
                                "expected": expected_source_path,
                                "actual": audio_source_row.get("path"),
                            },
                        )
            elif (
                "requested_audio_source_notes" in target
                or (
                    "requested_notes" in target
                    and notes_destination == "audio_file_source"
                )
                or len(returned_source_matches) == 1
            ):
                check(
                    f"{label} exposes an active Audio Source for notes verification",
                    False,
                    {"activeSource": _field_value(live_row, "activeSource")},
                )

            sfx_snapshot = target.get("existing_sfx_source_snapshot")
            if isinstance(sfx_snapshot, Mapping) and not legacy_bound_sfx:
                def read_sfx_sources(uri, args, options):
                    result = read_call(uri, args, options)
                    readbacks.append({"uri": uri, "args": args, "options": options, "result": result})
                    return result

                try:
                    after_sfx = _existing_sfx_source_snapshot(str(live_id), version=version, read=read_sfx_sources)
                except OperationContractError as exc:
                    check(f"{label} existing SFX source collection remains valid", False, exc.as_dict())
                else:
                    check(f"{label} existing SFX source identities and placement preserved",
                          after_sfx == sfx_snapshot, {"expected": sfx_snapshot, "actual": after_sfx})

            localized_snapshot = target.get("localized_source_snapshot")
            if isinstance(localized_snapshot, Mapping):
                if target.get("replaced_source_owner_id") is not None:
                    retired_ids = [row["id"] for row in target["source_owner_replace_subtree"]]
                    retirement_args = {"from": {"id": retired_ids}}
                    retirement_options = {"return": list(IDENTITY_RETURN_FIELDS)}
                    retirement = read_call(OBJECT_GET_URI, retirement_args, retirement_options) if retired_ids else {"return": []}
                    if retired_ids:
                        readbacks.append({"uri": OBJECT_GET_URI, "args": retirement_args, "options": retirement_options, "result": retirement})
                    check(f"{label} replaced Sound retires its complete old subtree", not _rows(retirement), retirement)
                def read_localized_sources(uri, args, options):
                    result = read_call(uri, args, options)
                    readbacks.append({"uri": uri, "args": args, "options": options, "result": result})
                    return result

                try:
                    after_sources = _localized_source_snapshot(str(source_owner_id), read=read_localized_sources,
                        preserve_media_version=localized_snapshot.get("preserve_media_version"))
                except OperationContractError as exc:
                    check(f"{label} localized source collection remains valid", False, exc.as_dict())
                else:
                    after_rows = after_sources["rows"]
                    selected = [row for row in after_rows
                                if row.get("path") == expected_source_path
                                and _object_type_token(row.get("type")) == "audiofilesource"
                                and row["audioSource:language"]["name"] == target.get("requested_language")]
                    if "preserve_media_version" in localized_snapshot:
                        preserved, preservation_evidence = _localized_import_source_preservation(localized_snapshot, after_sources, targets)
                        check(f"{label} TSV preserves Sources and media outside planned table changes", preserved, preservation_evidence)
                    if target.get("localized_owner_only") is not True:
                        check(f"{label} localized source is unique after import", len(selected) == 1, selected)
                    before_by_id = {row["id"].casefold(): row for row in localized_snapshot["rows"]}
                    after_by_id = {row["id"].casefold(): row for row in after_rows}
                    expected_ids = set(before_by_id) | {row["id"].casefold() for row in selected}
                    check(
                        f"{label} localized import preserves existing source identities and other languages",
                        preserved if "preserve_media_version" in localized_snapshot else (
                            set(after_by_id) == expected_ids
                            and all(after_by_id.get(key) == row for key, row in before_by_id.items())),
                        {"before": localized_snapshot["rows"], "after": after_rows},
                    )

            if ordinary_source and not isinstance(localized_snapshot, Mapping) and _valid_object_id(source_owner_id):
                def read_new_owner_sources(uri, args, options):
                    result = read_call(uri, args, options)
                    readbacks.append({"uri": uri, "args": args, "options": options, "result": result})
                    return result
                after = _localized_source_snapshot(source_owner_id, read=read_new_owner_sources)
                planned_sources = {(other["canonical_target_path"], other.get("requested_language"))
                    for other in targets if _is_explicit_import_source_target(other, source_operation)
                    and other.get("explicit_source_owner_path", other.get("ordinary_source_owner_path")) == source_owner_path}
                actual_sources = {(row["path"], _import_language_name(row.get("audioSource:language"))) for row in after["rows"]}
                check(f"{label} new Sound contains exactly its declared named Sources",
                    len(after["rows"]) == len(planned_sources) and actual_sources == planned_sources,
                    {"expected": sorted(planned_sources), "actual": after["rows"]})

            if explicit_source_preexisting_id is not None:
                live_source_id = (
                    audio_source_row.get("id")
                    if isinstance(audio_source_row, Mapping)
                    else None
                )
                if import_operation == "useExisting":
                    check(
                        f"{label} useExisting preserved the explicit AudioFileSource GUID",
                        _same_identity(
                            live_source_id,
                            explicit_source_preexisting_id,
                        )
                        and (
                            returned_source_id is None
                            or _same_identity(
                                returned_source_id,
                                explicit_source_preexisting_id,
                            )
                        ),
                        {
                            "expected": explicit_source_preexisting_id,
                            "readback": live_source_id,
                            "result": returned_source_id,
                        },
                    )
                elif import_operation == "replaceExisting":
                    check(
                        f"{label} replaceExisting returned a distinct AudioFileSource GUID",
                        _valid_object_id(live_source_id)
                        and not _same_identity(
                            live_source_id,
                            explicit_source_preexisting_id,
                        ),
                        {
                            "old": explicit_source_preexisting_id,
                            "new": live_source_id,
                        },
                    )
                    old_source_rows = read_object(
                        object_id=explicit_source_preexisting_id,
                        fields=IDENTITY_RETURN_FIELDS,
                    )
                    check(
                        f"{label} replaceExisting removed the old AudioFileSource GUID",
                        len(old_source_rows) == 0,
                        old_source_rows,
                    )

            expected_audio_source_notes: Any = None
            verify_audio_source_notes = False
            if "requested_audio_source_notes" in target:
                expected_audio_source_notes = target.get(
                    "requested_audio_source_notes"
                )
                verify_audio_source_notes = True
            elif (
                "requested_notes" in target
                and notes_destination == "audio_file_source"
            ):
                expected_audio_source_notes = target.get("requested_notes")
                verify_audio_source_notes = True
            if verify_audio_source_notes and audio_source_row is not None:
                check(
                    f"{label} Audio Source notes match exactly",
                    audio_source_row.get("notes")
                    == expected_audio_source_notes,
                    {
                        "expected": expected_audio_source_notes,
                        "actual": audio_source_row.get("notes"),
                        "source_field": (
                            "audio_source_notes"
                            if "requested_audio_source_notes" in target
                            else "notes"
                        ),
                    },
                )

            source_state = audio_source_row if audio_source_row is not None else live_row
            if media_expected and "requested_language" in target and target.get("localized_owner_only") is not True:
                language_value = _field_value(source_state, "audioSource:language")
                if language_value is None and source_state is not live_row:
                    language_value = _field_value(live_row, "audioSource:language")
                actual_language = _import_language_name(language_value)
                check(
                    f"{label} language matches exactly",
                    actual_language == target.get("requested_language"),
                    {"expected": target.get("requested_language"), "actual": actual_language},
                )

            if media_expected:
                copied_path = _field_value(source_state, "originalFilePath")
                if (music_media or legacy_bound_sfx or localized_tab_owner or explicit_source_target) and version == "2021.1":
                    copied_path = _field_value(source_state, "originalWavFilePath")
                if music_media:
                    try:
                        music_evidence = _music_import_clip_media_evidence(
                            live_row, copied_path=copied_path, version=version, read=read_call,
                        )
                    except OperationContractError as exc:
                        check(f"{label} Track Clip uses the imported media", False, exc.as_dict())
                    else:
                        readbacks.extend(music_evidence.pop("readbacks"))
                        check(f"{label} Track Clip uses the imported media", music_evidence["ok"], music_evidence)
                if copied_path is None and source_state is not live_row and not legacy_bound_sfx:
                    copied_path = _field_value(live_row, "originalFilePath")
                if copied_path is None and not legacy_bound_sfx:
                    copied_path = _field_value(
                        live_row,
                        "sound:originalWavFilePath",
                    )
                derived_original: dict[str, str] | None = None
                try:
                    derived_original = _import_relative_original_path(
                        copied_path,
                        originals_root=originals_root,
                    )
                except OperationContractError as exc:
                    check(
                        f"{label} copied original WAV is inside the sealed Project Originals root",
                        False,
                        {
                            "reported_path": copied_path,
                            "originals_root": originals_root,
                            "error": exc.as_dict(),
                        },
                    )
                    if "requested_originals_subfolder" in target:
                        check(
                            f"{label} Originals subfolder matches",
                            False,
                            {
                                "requested": target.get("requested_originals_subfolder"),
                                "error": exc.as_dict(),
                            },
                        )
                    copied_path = None
                else:
                    copied_path = derived_original["copied_path"]
                    check(
                        f"{label} copied original WAV is inside the sealed Project Originals root",
                        True,
                        derived_original,
                    )
                    if "requested_originals_subfolder" in target:
                        check(
                            f"{label} Originals subfolder matches",
                            _import_originals_subfolder_matches(
                                derived_original["relative_path"],
                                target.get("requested_originals_subfolder"),
                            ),
                            {
                                "requested": target.get("requested_originals_subfolder"),
                                "originals_root": derived_original["originals_root"],
                                "copied_path": derived_original["copied_path"],
                                "derived_relative_path": derived_original["relative_path"],
                            },
                        )
                if copied_path is not None:
                    try:
                        copied_proof = import_regular_file_proof(
                            copied_path,
                            field=f"{label} original WAV",
                        )
                    except ImportContractError as exc:
                        check(
                            f"{label} copied original WAV is readable and regular",
                            False,
                            exc.as_dict(),
                        )
                    else:
                        check(
                            f"{label} copied original WAV hash matches the source",
                            copied_proof.get("sha256")
                            == source_proof.get("sha256"),
                            {
                                "source_path": source_proof.get(
                                    "path",
                                    source_proof.get("relative_path"),
                                ),
                                "source_sha256": source_proof.get("sha256"),
                                "copied_path": copied_proof.get("path"),
                                "copied_sha256": copied_proof.get("sha256"),
                            },
                        )
                        if expected_result_contract == "required_log_files_objects":
                            file_matches: list[str] = []
                            for item in result_files:
                                try:
                                    result_file = _import_relative_original_path(
                                        item,
                                        originals_root=originals_root,
                                    )
                                except OperationContractError:
                                    continue
                                if _import_file_path_key(
                                    result_file["copied_path"]
                                ) == _import_file_path_key(
                                    copied_proof.get("path")
                                ):
                                    file_matches.append(item)
                            check(
                                f"{label} copied original WAV is reported exactly once",
                                len(file_matches) == 1,
                                {
                                    "copied_path": copied_proof.get("path"),
                                    "matches": file_matches,
                                },
                            )

        preexisting_id = target.get("preexisting_id")
        if import_operation == "createNew":
            check(
                f"{label} createNew produced a new GUID",
                not target["pre_state_rows"] and _valid_object_id(live_id),
                {"pre_state_rows": target["pre_state_rows"], "live_id": live_id},
            )
        elif import_operation == "useExisting":
            if preexisting_id is not None:
                check(
                    f"{label} useExisting preserved the GUID",
                    _same_identity(live_id, preexisting_id),
                    {"expected": preexisting_id, "actual": live_id},
                )
            else:
                check(
                    f"{label} useExisting created a GUID for an absent target",
                    _valid_object_id(live_id),
                    {"live_id": live_id},
                )
        elif preexisting_id is not None:
            check(
                f"{label} replaceExisting returned a distinct GUID",
                _valid_object_id(live_id) and not _same_identity(live_id, preexisting_id),
                {"old": preexisting_id, "new": live_id},
            )
            old_rows = read_object(object_id=preexisting_id, fields=IDENTITY_RETURN_FIELDS)
            check(f"{label} replaceExisting removed the old GUID", len(old_rows) == 0, old_rows)
        else:
            check(
                f"{label} replaceExisting created a GUID for an absent target",
                _valid_object_id(live_id),
                {"live_id": live_id},
            )

        if "owner_only_replace_subtree" in target:
            retired_ids = [row["id"] for row in target["owner_only_replace_subtree"]["rows"]]
            retirement_args = {"from": {"id": retired_ids}}
            retirement_options = {"return": list(IDENTITY_RETURN_FIELDS)}
            retirement = read_call(OBJECT_GET_URI, retirement_args, retirement_options)
            readbacks.append({"uri": OBJECT_GET_URI, "args": retirement_args, "options": retirement_options, "result": retirement})
            check(f"{label} owner-only replacement retires its complete old subtree", not _rows(retirement), retirement)

        verified_event_action_ids: set[str] = set()
        events = target.get("validated_events")
        if not isinstance(events, list):
            events = (
                [target["requested_event"]]
                if isinstance(target.get("requested_event"), Mapping)
                else []
            )
        for event_index, event in enumerate(events):
            event_assertion_start = len(assertions)
            if not isinstance(event, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed audio import Event oracle entry is malformed.",
                )
            event_path = event.get("path")
            if not isinstance(event_path, str) or not event_path.startswith("\\"):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed audio import Event oracle lacks an absolute path.",
                    details={"target_path": target_path, "event": dict(event)},
                )
            event_rows = read_object(path=event_path, fields=IDENTITY_RETURN_FIELDS)
            event_label = (
                f"{label} Event"
                if len(events) == 1
                else f"{label} Event {event_index}"
            )
            check(f"{event_label} exact path resolves once", len(event_rows) == 1, event_rows)
            if len(event_rows) == 1:
                event_row = event_rows[0]
                event_id = event_row.get("id")
                check(
                    f"{event_label} path matches exactly",
                    event_row.get("path") == event_path,
                    {"expected": event_path, "actual": event_row.get("path")},
                )
                check(
                    f"{event_label} type is Event",
                    _object_type_token(event_row.get("type")) == "event",
                    event_row.get("type"),
                )
                check(f"{event_label} GUID is canonical", _valid_object_id(event_id), event_id)
                if _valid_object_id(event_id):
                    action_rows = read_direct_children(
                        object_id=event_id,
                        fields=event_action_fields,
                    )
                    check(
                        f"{event_label} contains exactly one direct Action",
                        len(action_rows) == 1,
                        action_rows,
                    )
                    if len(action_rows) == 1:
                        action_row = action_rows[0]
                        action_id = action_row.get("id")
                        expected_action = event.get("action")
                        expected_action_type = event_action_types.get(expected_action)
                        actual_action_type = _normalize_import_event_action_type(
                            _field_value(action_row, "ActionType")
                        )
                        actual_target = _field_value(action_row, "Target")
                        check(
                            f"{event_label} child type is Action",
                            _object_type_token(action_row.get("type")) == "action",
                            action_row.get("type"),
                        )
                        check(
                            f"{event_label} Action GUID is canonical",
                            _valid_object_id(action_id),
                            action_id,
                        )
                        check(
                            f"{event_label} Action parent is the exact Event",
                            _same_identity(_reference_identity(action_row.get("parent")), event_id),
                            {
                                "expected_event_id": event_id,
                                "actual_parent": action_row.get("parent"),
                            },
                        )
                        check(
                            f"{event_label} Action type matches exactly",
                            actual_action_type == expected_action_type,
                            {
                                "requested_action": expected_action,
                                "expected_action_type": expected_action_type,
                                "actual_action_type": actual_action_type,
                                "raw": _field_value(action_row, "ActionType"),
                            },
                        )
                        check(
                            f"{event_label} Action target is the imported object",
                            _import_event_action_target_matches(
                                actual_target,
                                expected_id=live_id,
                                expected_path=target_path,
                            ),
                            {
                                "expected_id": live_id,
                                "expected_path": target_path,
                                "actual_target": actual_target,
                            },
                        )
                        if all(assertion["passed"] for assertion in assertions[event_assertion_start:]):
                            verified_event_action_ids.add(_identity_key(action_id))
        dialogue = target.get("dialogue_association_binding")
        if live_row is not None and isinstance(dialogue, Mapping):
            def dialogue_read(uri, args, options):
                result = read_call(uri, args, options)
                readbacks.append({"uri": uri, "args": args, "options": options, "result": dict(result)})
                return result
            bindings = target.get("dialogue_association_bindings", [dialogue])
            events_by_id = {}
            all_events_ok = True
            for binding in bindings:
                rows = read_object(path=binding["path"], fields=[*IDENTITY_RETURN_FIELDS, "classId", "parent"])
                valid = (len(rows) == 1 and _valid_object_id(rows[0].get("id")) and rows[0].get("type") == "DialogueEvent"
                    and rows[0].get("classId") == binding["event_class_id"] and rows[0].get("path") == binding["path"]
                    and rows[0].get("name") == binding["path"].rpartition("\\")[2]
                    and (not isinstance(binding.get("event_before"), Mapping) or "notes" not in binding["event_before"]
                        or rows[0].get("notes") == binding["event_before"]["notes"])
                    and (binding.get("event_id") is None or _same_identity(rows[0]["id"], binding["event_id"]))
                    and _same_identity(_parent_value(rows[0].get("parent")), binding["parent_id"]))
                all_events_ok = all_events_ok and valid
                if valid: events_by_id[_identity_key(rows[0]["id"])] = binding
                check(f"{label} exact requested DialogueEvent identity and parent", valid, rows)
            referrers = _read_import_dialogue_referrers(live_id, read=dialogue_read)
            old = {_identity_key(row["id"]): row for row in dialogue["before"]}
            added = [row for row in referrers if _identity_key(row["id"]) not in old]
            owner_replaced = import_operation == "replaceExisting" and dialogue.get("owner_id") is not None
            requested_events = {identity for identity,binding in events_by_id.items() if binding.get("requested_effect") == "associate_explicit_path"}
            after_referrers = {_identity_key(row["id"]):row for row in referrers}
            preserved = True
            for identity,before in old.items():
                requested_entry = before.get("type") == "MultiSwitchEntry" and _identity_key(_reference_identity(before.get("owner"))) in requested_events
                # Entry.path is a diagnostic display, not a condition oracle.
                # An explicitly requested path update may change that display.
                ignored = {"path"} if requested_entry else set()
                after = after_referrers.get(identity, {})
                preserved = preserved and {k:v for k,v in before.items() if k not in ignored} == {k:v for k,v in after.items() if k not in ignored}
            if owner_replaced:
                # replaceExisting deletes the old Sound. Only captured
                # referrer facts are checked; its old AudioNode links must
                # clear or follow an explicitly requested Event association.
                fields = _dedupe_fields([field for row in old.values() for field in row])
                old_rows = _rows(dialogue_read(OBJECT_GET_URI, {"from":{"id":[row["id"] for row in old.values()]}}, {"return":fields})) if old else []
                after_old = {_identity_key(row["id"]):row for row in old_rows if _valid_object_id(row.get("id"))}
                preserved = len(after_old) == len(old_rows) and set(after_old) <= set(old)
                for identity,before in old.items():
                    after = after_old.get(identity)
                    requested_entry = before.get("type") == "MultiSwitchEntry" and _identity_key(_reference_identity(before.get("owner"))) in requested_events
                    if requested_entry and after is None:
                        continue  # The requested path may materialize a new Entry.
                    if after is None:
                        preserved = False
                        continue
                    ignored = ({"AudioNode", "path"} if requested_entry else {"AudioNode"}) if before.get("type") == "MultiSwitchEntry" else set()
                    preserved = preserved and {k:v for k,v in before.items() if k not in ignored} == {k:v for k,v in after.items() if k not in ignored}
                    if "AudioNode" in ignored:
                        audio_node = _reference_identity(after.get("AudioNode"))
                        preserved = preserved and (audio_node is None or requested_entry and _same_identity(audio_node, live_id))
                check(f"{label} replacement preserves captured referrer identities and reconciles retired-owner links", preserved,
                    {"before":list(old.values()),"after":old_rows})
            planned = [row for row in added if _identity_key(row["id"]) in verified_event_action_ids]
            switch_members = [row for row in added if _identity_key(row["id"]) in verified_switch_referrers]
            entries = [row for row in referrers if row.get("type") == "MultiSwitchEntry"
                and _identity_key(_reference_identity(row.get("owner"))) in events_by_id]
            unplanned = [row for row in (referrers if owner_replaced else added) if row not in planned and row not in switch_members and row not in entries]
            planned_ok = ({_identity_key(row["id"]) for row in planned} == verified_event_action_ids
                and all(row.get("type") == "Action" for row in planned)
                and all(row.get("type") == "SwitchContainer" for row in switch_members))
            # Preserve old links and reject foreign effects, but do not
            # require an unrequested default Entry or inspect path internals.
            optional_entries_ok = all(row.get("type") == "MultiSwitchEntry"
                and row.get("classId") == dialogue["entry_class_id"]
                and _identity_key(_reference_identity(row.get("owner"))) in events_by_id
                and _same_identity(_reference_identity(row.get("AudioNode")), live_id) for row in entries)
            for binding in bindings:
                numeric = binding.get("numeric_properties", {})
                if numeric:
                    candidates = [entry for entry in entries if events_by_id.get(_identity_key(_reference_identity(entry.get("owner"))), {}).get("path") == binding["path"]]
                    numeric_rows = [row for entry in candidates for row in read_object(object_id=entry["id"], fields=["id", *numeric])]
                    check(f"{label} requested Dialogue Probability/Weight", any(all(_field_value(row, key) == value for key,value in numeric.items()) for row in numeric_rows), numeric_rows)
            requested_entries_present = all(
                binding.get("requested_effect") != "associate_explicit_path" or any(
                    events_by_id.get(_identity_key(_reference_identity(entry.get("owner"))), {}).get("path") == binding["path"]
                    for entry in entries)
                for binding in bindings)
            check(f"{label} Dialogue creation has only planned effects and preserves referrers",
                all_events_ok and planned_ok and optional_entries_ok and not unplanned and preserved and requested_entries_present,
                {"events": events_by_id, "owner_id": live_id, "before": dialogue["before"], "actual": referrers, "verified_event_actions": sorted(verified_event_action_ids),
                    "verified_switch_containers": sorted(verified_switch_referrers)})

    return _verification(
        operation,
        assertions,
        readbacks,
        success_status=success_status,
        verification_strength=verification_strength,
        business_state_verified=business_state_verified,
        verification_scope=plan.get("verification_scope") if plan.get("source_copy_live_fields") is True else None,
    )


def verify_legacy(*, plan, execution_result, check, read_object) -> None:
    """Check a historical preview without producing new plans in this format."""
    payload = _execution_payload(execution_result)
    objects_value = payload.get("objects")
    object_rows = [dict(row) for row in objects_value if isinstance(row, Mapping)] if isinstance(objects_value, list) else []
    version = plan.get("version")
    if version in {"2023.1", "2024.1", "2025.1"}:
        log_value = payload.get("log")
        files_value = payload.get("files")
        log_rows = [dict(row) for row in log_value if isinstance(row, Mapping)] if isinstance(log_value, list) else []
        well_formed_log_rows = all(_audio_import_log_entry_is_well_formed(row) for row in log_rows)
        shape_ok = (
            isinstance(log_value, list)
            and len(log_rows) == len(log_value)
            and all(
                isinstance(row.get("severity"), str)
                and isinstance(row.get("message"), str)
                and (
                    "index" not in row
                    or (not isinstance(row.get("index"), bool) and isinstance(row.get("index"), (int, float)))
                )
                for row in log_rows
            )
            and isinstance(files_value, list)
            and all(isinstance(item, str) for item in files_value)
            and isinstance(objects_value, list)
            and len(object_rows) == len(objects_value)
        )
        check(
            "import result shape matches version",
            shape_ok,
            {"version": version, "keys": sorted(payload), "log": log_value, "files": files_value},
        )
        check("audio import log entries are well formed", well_formed_log_rows, log_rows)
        error_logs = [row for row in log_rows if _log_entry_is_error(row)]
        check("audio import log has no errors", not error_logs, error_logs)
    else:
        check(
            "import result shape matches version",
            isinstance(objects_value, list) and len(object_rows) == len(objects_value),
            {"version": version, "keys": sorted(payload)},
        )
    targets = plan.get("targets")
    if not isinstance(targets, list):
        raise OperationContractError("INVALID_PREVIEW", "audio.import verification targets are malformed.")
    for target in targets:
        if not isinstance(target, Mapping):
            raise OperationContractError("INVALID_PREVIEW", "audio.import verification target is malformed.")
        target_path = target.get("canonical_target_path")
        matches = [row for row in object_rows if _same_identity(row.get("path"), target_path)]
        check(
            "import target returned exactly once",
            len(matches) == 1,
            {"index": target.get("index"), "target_path": target_path, "matches": matches},
        )
        if len(matches) != 1:
            continue
        returned = matches[0]
        object_id = returned.get("id")
        check("import target returned canonical GUID", _valid_object_id(object_id), returned)
        if not _valid_object_id(object_id):
            continue
        rows = read_object(object_id=object_id, fields=("id", "name", "type", "path", "parent", "notes"))
        check("imported GUID resolves exactly once", len(rows) == 1, {"id": object_id, "rows": rows})
        if len(rows) == 1:
            row = rows[0]
            check("imported GUID remains stable", _same_identity(row.get("id"), object_id), {"expected": object_id, "actual": row.get("id")})
            check(
                "imported path matches returned target",
                _same_identity(row.get("path"), target_path),
                {"expected": target_path, "actual": row.get("path")},
            )
            if target.get("requested_type") is not None:
                check(
                    "imported type matches request",
                    row.get("type") == target.get("requested_type"),
                    {"expected": target.get("requested_type"), "actual": row.get("type")},
                )
            if target.get("notes_supplied") is True:
                check(
                    "imported notes match request",
                    row.get("notes") == target.get("requested_notes"),
                    {"expected": target.get("requested_notes"), "actual": row.get("notes")},
                )
