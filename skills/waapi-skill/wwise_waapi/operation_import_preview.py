"""Prepare one immutable import plan, its verification obligations and cleanup."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

from .builders.common import SemanticPreview
from .builders.identity import ObjectIdentity, ResolvedObject
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ReadCall,
    _mapping_sequence,
    json_mapping as _json_mapping,
)
from .operation_field_metadata import _read_property_info
from .operation_field_values import _native_snapshot_equal, _typed_value_equal
from .operation_identity import IDENTITY_RETURN_FIELDS, _require_exact_keys, _resolve_identity
from .operation_import import (
    AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS,
    ImportContractError,
    build_audio_import_plan,
    expected_audio_file_source_result_path,
    language_requires_live_project_validation,
    parse_tab_delimited_import_file,
)
from .operation_import_associations import (
    _prepare_import_dialogue_association,
    _prepare_import_switch_assignment,
    _require_import_dialogue_existing_event_mode,
)
from .operation_import_fields import (
    _materialize_audio_import_dynamic_rows,
    _prepare_import_dynamic_fields,
)
from .operation_import_originals import (
    _localized_import_read_language,
    _read_import_originals_context,
)
from .operation_import_sources import (
    _bind_localized_import_source,
    _import_requires_explicit_source,
    _is_explicit_import_source_target,
    _is_ordinary_audio_file_source_target,
    _is_tab_audio_file_source_target,
    _localized_source_snapshot,
    _normalize_existing_sfx_imports,
    _prepare_sound_import_source,
    _reconcile_import_media_ownership,
    _seal_tab_owner_field_metadata,
)
from .operation_import_targets import (
    _IMPORT_EVENT_ACTION_TYPES_BY_VERSION,
    _import_audio_source_return_fields,
    _import_object_type_matches,
    _import_result_paths_from_anchor,
    _import_target_return_fields,
    _require_import_parent,
    _resolve_import_anchor,
)
from .operation_languages import _read_import_language_inventory
from .operation_object_reads import (
    _dedupe_fields,
    _import_object_get_options,
    _object_class_matches,
    _object_type_token,
    _read_object_path_rows,
    _valid_object_id,
)
from .operation_preview import _closed_operation_preview
from .operation_readbacks import field_value as _field_value, same_identity as _same_identity
from .operation_replacement import (
    _capture_object_list_replace_subtrees,
    _reject_protected_replace_boundary,
)
from .platform_paths import WWISE_WIRE_PATH_INPUT_AUDIT_CONTRACT


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    raw_imports = _mapping_sequence(arguments.get("imports"), field="imports")
    raw_defaults = arguments.get("defaults")
    if raw_defaults is not None and not isinstance(raw_defaults, Mapping):
        raise OperationContractError("INVALID_ARGUMENT", "defaults must be a JSON object.")
    resolved_imports = [dict(row) for row in raw_imports]
    resolved_defaults = dict(raw_defaults) if isinstance(raw_defaults, Mapping) else None
    location_roles: dict[str, ResolvedObject] = {}

    def resolve_location(scope: dict[str, Any], *, role: str) -> None:
        if "import_location" not in scope:
            return
        resolved = _resolve_identity(
            scope.get("import_location"),
            role=role,
            read=read,
        )
        _require_import_parent(
            resolved,
            index=0,
            version=request.version,
        )
        path = resolved.row.get("path")
        if not isinstance(path, str) or not path.startswith("\\"):
            raise OperationContractError(
                "INVALID_READBACK",
                f"{role} must expose an absolute Wwise path.",
            )
        scope["import_location"] = path
        location_roles[role] = resolved

    if resolved_defaults is not None:
        resolve_location(resolved_defaults, role="defaults.import_location")
    for index, row in enumerate(resolved_imports):
        resolve_location(row, role=f"imports[{index}].import_location")

    operation = arguments.get("import_operation", "createNew")
    try:
        plan = build_audio_import_plan(
            resolved_imports,
            version=request.version,
            import_operation=str(operation),
            defaults=resolved_defaults,
            auto_add_to_source_control=arguments.get(
                "auto_add_to_source_control",
                False,
            ),
            auto_check_out_to_source_control=arguments.get(
                "auto_check_out_to_source_control"
            ),
        )
    except ImportContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    preview, roles, state, verification, cleanup = _prepare_closed_import_plan(
        request,
        source_operation="audio.import",
        plan=plan,
        read=read,
    )
    return (
        preview,
        {**location_roles, **roles},
        state,
        verification,
        cleanup,
    )


def prepare_table(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    location = _resolve_identity(arguments.get("import_location"), role="import_location", read=read)
    _require_import_parent(
        location,
        index=0,
        version=request.version,
    )
    location_path = location.row.get("path")
    if not isinstance(location_path, str):
        raise OperationContractError("INVALID_READBACK", "import_location must expose an absolute path.")
    guid_roles: dict[str, ResolvedObject] = {}

    def resolve_guid_target(guid: str) -> Mapping[str, Any]:
        role = f"tab_guid_targets[{len(guid_roles)}]"
        resolved = _resolve_identity({"kind": "id", "value": guid}, role=role, read=read)
        if not isinstance(resolved.row.get("path"), str):
            raise OperationContractError("INVALID_READBACK", "A GUID TSV target must expose an absolute canonical path.")
        guid_roles[role] = resolved
        return resolved.row

    try:
        plan = parse_tab_delimited_import_file(
            arguments.get("import_file"),
            version=request.version,
            import_location=location_path,
            resolve_guid_target=resolve_guid_target,
            import_language=str(arguments.get("import_language")),
            import_operation=str(arguments.get("import_operation", "createNew")),
            auto_add_to_source_control=arguments.get(
                "auto_add_to_source_control",
                False,
            ),
            auto_check_out_to_source_control=arguments.get(
                "auto_check_out_to_source_control"
            ),
        )
    except ImportContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    dispatch_args = dict(plan["dispatch_args"])
    dispatch_args["importLocation"] = location.object
    plan = {**plan, "dispatch_args": dispatch_args}
    prepared = _prepare_closed_import_plan(
        request,
        source_operation="audio.importTabDelimited",
        plan=plan,
        read=read,
    )
    preview, roles, state, verification, cleanup = prepared
    roles = {"import_location": location, **guid_roles, **roles}
    return preview, roles, state, verification, cleanup


def _prepare_closed_import_plan(
    request: OperationRequest,
    *,
    source_operation: str,
    plan: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    oracle = plan.get("oracle")
    policy = plan.get("operation_policy")
    dispatch_args = plan.get("dispatch_args")
    if not isinstance(oracle, Mapping) or not isinstance(policy, Mapping) or not isinstance(dispatch_args, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Closed import plan is malformed.")
    auto_check_out_supported = (
        request.version in AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS
    )
    auto_check_out_dispatched = "autoCheckOutToSourceControl" in dispatch_args
    if auto_check_out_dispatched != auto_check_out_supported:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed import auto-check-out dispatch does not match the Wwise version boundary.",
            details={
                "version": request.version,
                "field_dispatched": auto_check_out_dispatched,
                "supported": auto_check_out_supported,
            },
        )
    if auto_check_out_dispatched and type(
        dispatch_args.get("autoCheckOutToSourceControl")
    ) is not bool:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed import autoCheckOutToSourceControl must be a JSON boolean.",
        )
    source_control_policy = {
        "auto_add_to_source_control": dispatch_args.get(
            "autoAddToSourceControl",
            False,
        ),
        "auto_check_out_to_source_control": dispatch_args.get(
            "autoCheckOutToSourceControl",
            False,
        ),
        "auto_check_out_to_source_control_supported": auto_check_out_supported,
        "auto_check_out_to_source_control_dispatched": auto_check_out_dispatched,
    }
    raw_targets = oracle.get("targets")
    if not isinstance(raw_targets, list) or not all(isinstance(row, Mapping) for row in raw_targets):
        raise OperationContractError("INVALID_PREVIEW", "Closed import target oracle is malformed.")
    if type(dispatch_args.get("autoAddToSourceControl")) is not bool:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed import autoAddToSourceControl must be a JSON boolean.",
        )
    import_operation = policy.get("import_operation")
    roles: dict[str, ResolvedObject] = {}
    targets, dispatch_args, dynamic_roles = _prepare_import_dynamic_fields(
        request,
        source_operation=source_operation,
        raw_targets=raw_targets,
        dispatch_args=dispatch_args,
        read=read,
    )
    roles.update(dynamic_roles)
    path_snapshots: list[dict[str, Any]] = []
    event_paths: set[str] = set()
    allowed_result_paths: set[str] = set()
    for index, raw_target in enumerate(targets):
        target = dict(raw_target)
        target_path = target.get("canonical_target_path")
        if not isinstance(target_path, str):
            raise OperationContractError("INVALID_PREVIEW", "Import target lacks a canonical path.")
        anchor, empty_ancestor_snapshots = _resolve_import_anchor(
            target_path,
            role=f"targets[{index}].anchor",
            read=read,
            version=request.version,
            audio_file_source_parent=_is_explicit_import_source_target(target, source_operation),
        )
        roles[f"targets[{index}].anchor"] = anchor
        fields = _import_target_return_fields(target, version=request.version)
        localized_tab = (source_operation == "audio.importTabDelimited"
                         and _localized_import_read_language(target.get("requested_language")) is not None)
        if localized_tab and not _is_tab_audio_file_source_target(target, source_operation):
            fields = _dedupe_fields([*fields, "@IsVoice"])
        read_language = _localized_import_read_language(
            target.get("requested_language")
        )
        read_options = _import_object_get_options(
            fields,
            language=read_language,
        )
        rows = _read_object_path_rows(
            target_path,
            fields=fields,
            read=read,
            language=read_language,
        )
        if len(rows) > 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "Import target path must resolve to at most one object.",
                details={"path": target_path, "rows": rows},
            )
        requested_target_id = target.get("requested_target_id")
        if requested_target_id is not None and (
            len(rows) != 1 or not _same_identity(rows[0].get("id"), requested_target_id)
        ):
            raise OperationContractError("IDENTITY_MISMATCH", "The GUID TSV target must still match its exact canonical path and selected language.",
                details={"id": requested_target_id, "path": target_path, "rows": rows})
        if import_operation == "createNew" and rows:
            raise OperationContractError(
                "TARGET_EXISTS",
                "The closed createNew import requires every exact target path to be absent.",
                details={"path": target_path, "rows": rows},
            )
        missing_activation = [name for name in target.get("required_existing_activation", [])
            if not rows or not any(spec["name"] == name and _typed_value_equal(_field_value(rows[0], "@" + name),
                spec["value"], spec["metadata_type"]) for spec in target.get("validated_properties", []))]
        if missing_activation:
            raise OperationContractError("TAB_REFERENCE_DEPENDENCY_REQUIRES_COLUMN",
                "An unsatisfied existing reference prerequisite requires an explicit activation property column.",
                details={"index": index, "missing_properties": missing_activation})
        target["pre_state_rows"] = rows
        target["anchor_id"] = anchor.object
        anchor_path = anchor.row.get("path")
        if not isinstance(anchor_path, str):
            raise OperationContractError("INVALID_READBACK", "Import anchor must expose an absolute path.")
        derived_paths = _import_result_paths_from_anchor(anchor_path, target_path)
        missing_ancestor_paths = derived_paths[:-1]
        ordered_empty_ancestor_snapshots = list(reversed(empty_ancestor_snapshots))
        if [snapshot["path"] for snapshot in ordered_empty_ancestor_snapshots] != missing_ancestor_paths:
            raise OperationContractError(
                "INVALID_READBACK",
                "Import anchor discovery did not prove every derived missing ancestor absent.",
                details={
                    "target_path": target_path,
                    "derived_missing_ancestors": missing_ancestor_paths,
                    "empty_query_paths": [
                        snapshot["path"] for snapshot in ordered_empty_ancestor_snapshots
                    ],
                },
            )
        target["missing_ancestor_paths"] = missing_ancestor_paths
        path_snapshots.extend(ordered_empty_ancestor_snapshots)
        allowed_result_paths.update(path.casefold() for path in derived_paths)
        expected_source_path = target.get(
            "expected_audio_file_source_result_path"
        )
        source_file = target.get("source_file")
        media_expected = target.get("media_expected")
        if not isinstance(media_expected, bool):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "The closed import target lacks an explicit media expectation.",
                details={"target_path": target_path},
            )
        if media_expected:
            if not isinstance(source_file, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A media import target lacks a sealed source proof.",
                    details={"target_path": target_path},
                )
            source_kind = source_file.get("kind")
            source_name_path = (
                source_file.get("path")
                if source_kind == "regular_file"
                else source_file.get("relative_path")
                if source_kind == "inline_base64"
                else None
            )
            if (
                not isinstance(source_name_path, str)
                or not isinstance(source_file.get("sha256"), str)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "The closed import source proof has an unsupported kind or filename.",
                    details={"target_path": target_path, "source_file": source_file},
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
                    "The closed import AudioFileSource result path cannot be derived safely.",
                    details=exc.as_dict(),
                ) from exc
        else:
            if source_file is not None or expected_source_path is not None:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A structure-only import target must not claim media proof or an AudioFileSource.",
                    details={"target_path": target_path},
                )
            derived_source_path = None
        if expected_source_path != derived_source_path:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "The closed import AudioFileSource result path is not bound to the proven source filename.",
                details={
                    "target_path": target_path,
                    "expected": derived_source_path,
                    "actual": expected_source_path,
                },
            )
        if isinstance(expected_source_path, str):
            allowed_result_paths.add(expected_source_path.casefold())
        if rows:
            existing_id = rows[0].get("id")
            if not _valid_object_id(existing_id):
                raise OperationContractError("INVALID_READBACK", "Existing import target lacks a canonical GUID.")
            requested_type = target.get("requested_object_type")
            if (not _object_class_matches(rows[0].get("classId"), target.get("metadata_class_id"))
                    or isinstance(requested_type, str) and not _import_object_type_matches(
                        rows[0].get("type"), requested_type)):
                raise OperationContractError(
                    "INVALID_TARGET_TYPE",
                    "An existing import target does not match the requested object type.",
                    details={
                        "path": target_path,
                        "requested_type": requested_type,
                        "actual_type": rows[0].get("type"),
                    },
                )
            target["preexisting_id"] = existing_id
            if localized_tab and not _is_tab_audio_file_source_target(target, source_operation) and import_operation == "useExisting":
                if (_object_type_token(rows[0].get("type")) != "sound"
                        or _field_value(rows[0], "@IsVoice") is not True
                        or isinstance(requested_type, str)
                        and _object_type_token(requested_type) not in {"sound", "soundvoice"}):
                    raise OperationContractError(
                        "INVALID_TARGET_TYPE",
                        "A localized TSV reimport requires the existing Sound Voice type; it cannot change the owner type.",
                        details={"path": target_path, "requested_type": requested_type,
                                 "actual_type": rows[0].get("type"), "is_voice": _field_value(rows[0], "@IsVoice")},
                    )
                if target.get("localized_owner_only") is True:
                    snapshot = _localized_source_snapshot(existing_id, read=read, preserve_media_version=request.version)
                    if any(_object_type_token(source.get("type")) == "audiofilesource"
                            and not _object_class_matches(source.get("classId"), target.get("audio_source_class_id"))
                            for source in snapshot["rows"]):
                        raise OperationContractError("INVALID_READBACK", "Preserved localized Source class differs from live metadata.")
                    target["localized_source_snapshot"] = snapshot
                    _seal_tab_owner_field_metadata(target, read=read)
                else:
                    _bind_localized_import_source(target, read=read,
                        preserve_media_version=request.version if (target.get("localized_owner_fields")
                            or target.get("requested_switch_assignments") or target.get("requested_dialogue_events")
                            or target.get("source_file", {}).get("kind") == "inline_base64") else None)
                    if target.get("localized_owner_fields"):
                        _seal_tab_owner_field_metadata(target, read=read)
            elif (source_operation == "audio.import" and import_operation == "useExisting"
                  and _localized_import_read_language(target.get("requested_language")) is not None
                  and _import_requires_explicit_source(target)):
                _bind_localized_import_source(target, read=read, derive_source_name=True,
                    preserve_media_version=request.version if target.get("requested_dialogue_event") else None)
                if target["expected_audio_file_source_result_path"] != expected_source_path:
                    allowed_result_paths.discard(str(expected_source_path).casefold())
                    allowed_result_paths.add(target["expected_audio_file_source_result_path"].casefold())
            if target.get("localized_owner_only") is True and import_operation == "replaceExisting":
                collision = ResolvedObject(identity=ObjectIdentity(path=target_path), object=existing_id,
                    resolution="live-path", row=rows[0])
                _reject_protected_replace_boundary(collision)
                target["owner_only_replace_subtree"] = _capture_object_list_replace_subtrees([rows[0]], read=read)[0]
            roles[f"targets[{index}].existing"] = ResolvedObject(
                identity=ObjectIdentity(path=target_path),
                object=existing_id,
                resolution="live-path",
                row=rows[0],
            )
        if target.get("localized_owner_only") is True and (import_operation != "useExisting" or not rows):
            target["planned_owner_field_metadata"] = {"class_id": target["metadata_class_id"],
                "fields": target.get("localized_owner_field_metadata", [])}
        if _is_explicit_import_source_target(target, source_operation):
            declared_owners = ([row for row in targets if row["canonical_target_path"] == target["canonical_parent_path"]]
                              if source_operation == "audio.importTabDelimited" else [])
            if len(declared_owners) == 1:
                owner_type = declared_owners[0].get("requested_object_type")
                explicit_owner = target.get("requested_source_owner_type")
                if explicit_owner is not None and owner_type is not None and _object_type_token(explicit_owner) != _object_type_token(owner_type):
                    raise OperationContractError("INVALID_TARGET_TYPE", "The explicit Source parent kind must match its declared Sound owner row.")
                if owner_type is not None:
                    target["requested_source_owner_type"] = owner_type
            _prepare_sound_import_source(target, index=index, version=request.version,
                source_operation=source_operation, replace_owner=bool(declared_owners) and import_operation == "replaceExisting",
                roles=roles, path_snapshots=path_snapshots, read=read)
            replacement_field = ("ordinary_source_replaces_existing" if source_operation == "audio.import"
                                 else "table_source_replaces_existing")
            target[replacement_field] = import_operation == "replaceExisting" and bool(rows)
            if source_operation == "audio.importTabDelimited" and import_operation == "useExisting" and rows:
                target["localized_audio_file_source_id"] = rows[0]["id"]
            allowed_result_paths.add(target["explicit_source_owner_path"].casefold())
        notes_destination = (
            "audio_file_source"
            if source_operation == "audio.import" and import_operation == "useExisting" and bool(rows)
            and not _is_ordinary_audio_file_source_target(target, source_operation)
            else "target_object"
        )
        if (
            notes_destination == "audio_file_source"
            and "requested_notes" in target
            and "requested_audio_source_notes" in target
        ):
            raise OperationContractError(
                "AMBIGUOUS_EXISTING_AUDIO_SOURCE_NOTES",
                "An existing useExisting target cannot seal both Notes and Audio Source Notes "
                "onto the same newly imported AudioFileSource.",
                details={
                    "index": index,
                    "target_path": target_path,
                    "requested_fields": ["notes", "audio_source_notes"],
                },
            )
        target["requested_notes_destination"] = notes_destination
        target_snapshot: dict[str, Any] = {
            "path": target_path,
            "fields": fields,
            "rows": rows,
        }
        if read_language is not None:
            # Confirmation must replay the exact language-scoped accessor read
            # that established this localized row's immutable pre-state.
            target_snapshot["options"] = read_options
        path_snapshots.append(target_snapshot)
        raw_events = target.get("requested_events")
        events = (
            [dict(event) for event in raw_events if isinstance(event, Mapping)]
            if isinstance(raw_events, list)
            else (
                [dict(target["requested_event"])]
                if isinstance(target.get("requested_event"), Mapping)
                else []
            )
        )
        event_pre_state: list[dict[str, Any]] = []
        for event_index, event in enumerate(events):
            _require_exact_keys(
                event,
                required=("path", "action"),
                context=f"targets[{index}].events[{event_index}]",
            )
            event_path = event.get("path")
            event_action = event.get("action")
            action_types = _IMPORT_EVENT_ACTION_TYPES_BY_VERSION.get(request.version)
            if (
                not isinstance(event_path, str)
                or not event_path.startswith("\\")
                or not isinstance(event_action, str)
                or not isinstance(action_types, Mapping)
                or event_action not in action_types
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Requested Event path or action is outside the closed versioned import contract.",
                    details={"version": request.version, "event": dict(event)},
                )
            event_key = event_path.casefold()
            if event_key in event_paths:
                raise OperationContractError(
                    "AMBIGUOUS_EVENT_MAPPING",
                    "Each closed import row must own a distinct new Event path.",
                    details={"event_path": event_path},
                )
            event_paths.add(event_key)
            event_rows = _read_object_path_rows(event_path, fields=IDENTITY_RETURN_FIELDS, read=read)
            if len(event_rows) > 1:
                raise OperationContractError("AMBIGUOUS_IDENTITY", "Requested Event path is ambiguous.")
            if event_rows:
                raise OperationContractError(
                    "EVENT_TARGET_EXISTS",
                    "The closed import Event field only supports a new, case-owned Event path.",
                    details={"event_path": event_path, "rows": event_rows},
                )
            event_pre_state.append({"path": event_path, "rows": event_rows})
            path_snapshots.append({"path": event_path, "fields": list(IDENTITY_RETURN_FIELDS), "rows": event_rows})
        if events:
            target["validated_events"] = events
            target["event_pre_state"] = event_pre_state
            if len(events) == 1:
                target["event_pre_state_rows"] = event_pre_state[0]["rows"]
        targets[index] = target

    from .operation_import import parse_dialogue_import_directive
    dialogue_rows = [dict(row) for row in dispatch_args["imports"]] if source_operation == "audio.import" else None
    dialogue_path_owners = {}
    for index, target in enumerate(targets):
        declarations = ([target["requested_dialogue_event"]] if "requested_dialogue_event" in target
            else [parse_dialogue_import_directive(value) for value in target.get("requested_dialogue_events", [])])
        if not declarations:
            continue
        bindings = []
        for position, declaration in enumerate(declarations):
            event_path = declaration["path"]
            temporary = {**target, "requested_dialogue_event":declaration, "dialogue_from_table":source_operation == "audio.importTabDelimited"}
            _prepare_import_dialogue_association(temporary, index=f"{index}.{position}", roles=roles,
                path_snapshots=path_snapshots, read=read, version=request.version)
            binding = temporary["dialogue_association_binding"]
            _require_import_dialogue_existing_event_mode(import_operation, event_path=event_path,
                event_exists=binding.get("event_id") is not None or bool(binding.get("event_before")))
            if binding["requested_effect"] == "associate_explicit_path":
                decision_path = binding["directive"].split("|", 1)[0].casefold()
                owner_path = target["canonical_target_path"].casefold()
                previous_owner = dialogue_path_owners.setdefault(decision_path, owner_path)
                if previous_owner != owner_path:
                    raise OperationContractError("AMBIGUOUS_EVENT_MAPPING", "One exact Dialogue decision path cannot target two imported owners in the same file or batch.")
            event_paths.add(event_path.casefold())
            bindings.append(temporary["dialogue_association_binding"])
            allowed_result_paths.add(event_path.casefold())
        target["dialogue_association_bindings"] = bindings
        target["dialogue_association_binding"] = bindings[0]
        if dialogue_rows is not None:
            dialogue_rows[index]["dialogueEvent"] = bindings[0]["directive"]
    if dialogue_rows is not None:
        dispatch_args = {**dict(dispatch_args), "imports":dialogue_rows}

    rows_with_directives = ([dict(row) for row in dispatch_args["imports"]]
                            if source_operation == "audio.import" else None)
    switch_groups_by_container: dict[str, str] = {}
    declared_container_groups: dict[str, str] = {}
    for index, target in enumerate(targets):
        tab_directives = target.get("requested_switch_assignments")
        if "requested_switch_assignment" not in target and not tab_directives:
            continue
        tab_rows = plan.get("rows", [])
        raw_path = (tab_rows[index].get("object_path", "") if source_operation == "audio.importTabDelimited" and index < len(tab_rows)
                    else dispatch_args["imports"][index].get("objectPath", "") if source_operation == "audio.import" else "")
        raw_parent = raw_path.rpartition("\\")[0].rpartition("\\")[2]
        typed_parent = re.fullmatch(r"<([^<>]+)>[^<>]+", raw_parent)
        parent_key = target["canonical_parent_path"].casefold()
        planned_group = declared_container_groups.get(parent_key) if source_operation == "audio.import" else None
        _prepare_import_switch_assignment(target, index=index, roles=roles, read=read,
                                          directives=tab_directives,
                                          planned_parent_type=typed_parent[1] if typed_parent else None,
                                          planned_group_identity={"kind": "id", "value": planned_group} if planned_group else None,
                                          replace_existing=import_operation == "replaceExisting")
        binding = target["switch_assignment_binding"]
        key = binding["container_path"].casefold()
        previous_group = switch_groups_by_container.setdefault(key, binding["group_id"])
        if not _same_identity(previous_group, binding["group_id"]):
            raise OperationContractError("IMPORT_SWITCH_GROUP_MISMATCH", "Every row for one SwitchContainer must bind the same exact existing group.")
        if target["canonical_target_path"] == binding["container_path"] and not binding.get("value_ids"):
            declared_container_groups[key] = binding["group_id"]
        if rows_with_directives is not None:
            rows_with_directives[index]["switchAssignation"] = target["switch_assignment_binding"]["directive"]
    if rows_with_directives is not None:
        dispatch_args = {**dict(dispatch_args), "imports": rows_with_directives}

    for target in targets:
        dialogue = target.get("dialogue_association_binding")
        if not isinstance(dialogue, Mapping):
            continue
        planned_count = len(target.get("dialogue_association_bindings", [dialogue])) + len(target.get("validated_events", []))
        switch = target.get("switch_assignment_binding")
        if isinstance(switch, Mapping) and not any(_same_identity(row["id"], switch["container_id"]) for row in dialogue["before"]):
            planned_count += 1
        if len(dialogue["before"]) + planned_count > 128:
            raise OperationContractError("DIALOGUE_ASSOCIATION_LIMIT_EXCEEDED", "The complete referrer readback must retain capacity for the planned Dialogue, Event Actions and bound SwitchContainer before import.")

    if import_operation == "useExisting":
        unsupported_existing_rows: list[dict[str, Any]] = []
        for index, target in enumerate(targets):
            if not target.get("pre_state_rows"):
                continue
            language = target.get("requested_language")
            localized_existing = (
                isinstance(language, str) and language.casefold() != "sfx"
            )
            if not localized_existing:
                continue
            additional_unsupported = [
                field_name
                for field_name, present in (
                    ("import_location", "requested_import_location" in target),
                    ("properties", source_operation != "audio.import" and not _is_tab_audio_file_source_target(target, source_operation) and target.get("localized_owner_fields") is not True and bool(target.get("validated_properties"))),
                    ("references", source_operation != "audio.import" and not _is_tab_audio_file_source_target(target, source_operation) and target.get("localized_owner_fields") is not True and bool(target.get("validated_references"))),
                    ("dynamic_fields", not _is_tab_audio_file_source_target(target, source_operation) and target.get("localized_owner_fields") is not True and bool(target.get("requested_dynamic_fields"))),
                )
                if present
            ]
            unsupported = tuple(additional_unsupported)
            if unsupported:
                unsupported_existing_rows.append(
                    {
                        "index": index,
                        "target_path": target.get("canonical_target_path"),
                        "import_language": target.get("requested_language"),
                        "unsupported_fields": list(unsupported),
                    }
                )
        if unsupported_existing_rows:
            raise OperationContractError(
                "LOCALIZED_EXISTING_IMPORT_FIELDS",
                "The requested localized useExisting fields are outside this "
                "operation's current closed preparation and verification path. "
                "The unsupported fields are listed per row; no native limitation "
                "is established by this implementation boundary.",
                details={
                    "import_operation": import_operation,
                    "call_wide_rejection": True,
                    "rows": unsupported_existing_rows,
                },
            )

    if source_operation == "audio.import":
        logical_target_paths = {
            str(target.get("canonical_target_path")).casefold()
            for target in targets
            if isinstance(target.get("canonical_target_path"), str)
        }
        seen_explicit_source_paths: set[str] = set()
        for index, raw_target in enumerate(targets):
            target = dict(raw_target)
            if not _import_requires_explicit_source(target):
                continue
            metadata_type = target.get("metadata_object_type")
            expected_source_path = target.get(
                "expected_audio_file_source_result_path"
            )
            if _object_type_token(metadata_type) not in {"sound", "musictrack"}:
                raise OperationContractError(
                    "IMPORT_DYNAMIC_MEDIA_TOPOLOGY_UNSUPPORTED",
                    "Media fields require a live-validated Sound or MusicTrack target.",
                    details={
                        "index": index,
                        "metadata_object_type": metadata_type,
                    },
                )
            if not isinstance(expected_source_path, str):
                raise OperationContractError(
                    "IMPORT_DYNAMIC_MEDIA_TOPOLOGY_UNSUPPORTED",
                    "This media type has no sealed AudioFileSource topology for object fields.",
                    details={
                        "index": index,
                        "target_path": target.get("canonical_target_path"),
                    },
                )
            source_key = expected_source_path.casefold()
            if (
                source_key in logical_target_paths
                or source_key in seen_explicit_source_paths
            ):
                raise OperationContractError(
                    "DUPLICATE_TARGET",
                    "An explicit AudioFileSource path collides with another logical import target.",
                    details={
                        "index": index,
                        "source_path": expected_source_path,
                    },
                )
            seen_explicit_source_paths.add(source_key)
            read_language = _localized_import_read_language(
                target.get("requested_language")
            )
            source_fields = _import_audio_source_return_fields(
                version=request.version
            )
            source_file = target["source_file"]
            filename_path = expected_audio_file_source_result_path(target["canonical_target_path"],
                source_file.get("path", source_file.get("relative_path")))
            if expected_source_path != filename_path:
                # A generated collision-avoidance path must be absent across
                # all languages, or identify the already bound exact Source.
                read_language = None
            source_rows = _read_object_path_rows(
                expected_source_path,
                fields=source_fields,
                read=read,
                language=read_language,
            )
            if len(source_rows) > 1:
                raise OperationContractError(
                    "AMBIGUOUS_IDENTITY",
                    "The explicit AudioFileSource path is ambiguous.",
                    details={
                        "index": index,
                        "path": expected_source_path,
                        "rows": source_rows,
                    },
                )
            if source_rows:
                source_row = source_rows[0]
                if (
                    not _valid_object_id(source_row.get("id"))
                    or source_row.get("path") != expected_source_path
                    or _object_type_token(source_row.get("type"))
                    != "audiofilesource"
                    or not _object_class_matches(source_row.get("classId"), target.get("audio_source_class_id"))
                ):
                    raise OperationContractError(
                        "INVALID_READBACK",
                        "The sealed media path did not return one exact canonical AudioFileSource identity.",
                        details={
                            "index": index,
                            "path": expected_source_path,
                            "row": source_row,
                        },
                    )
            if expected_source_path != filename_path and source_rows and (
                not _valid_object_id(target.get("localized_audio_file_source_id"))
                or not _same_identity(source_rows[0].get("id"), target["localized_audio_file_source_id"])
            ):
                raise OperationContractError("TARGET_EXISTS", "The generated localized Source child path is already occupied outside the selected language binding.",
                    details={"path": expected_source_path, "rows": source_rows})
            target["explicit_audio_file_source_pre_state_rows"] = source_rows
            source_snapshot: dict[str, Any] = {
                "path": expected_source_path,
                "fields": source_fields,
                "rows": source_rows,
            }
            if read_language is not None:
                source_snapshot["options"] = _import_object_get_options(
                    source_fields,
                    language=read_language,
                )
            path_snapshots.append(source_snapshot)
            targets[index] = target

    preflight_consumed_fields: list[dict[str, Any]] = []
    localized_existing_wire_normalizations: list[dict[str, Any]] = []
    if source_operation == "audio.import" and import_operation == "useExisting":
        raw_dispatch_rows = dispatch_args.get("imports")
        if (
            not isinstance(raw_dispatch_rows, list)
            or len(raw_dispatch_rows) != len(targets)
            or not all(isinstance(row, Mapping) for row in raw_dispatch_rows)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio.import dispatch rows are not bound one-to-one to targets.",
            )
        trusted_dispatch_rows: list[dict[str, Any]] = []
        for index, (raw_row, target) in enumerate(
            zip(raw_dispatch_rows, targets, strict=True)
        ):
            row = dict(raw_row)
            language = target.get("requested_language")
            localized_existing = (
                bool(target.get("pre_state_rows"))
                and isinstance(language, str)
                and language.casefold() != "sfx"
            )
            if localized_existing:
                target_path = target.get("canonical_target_path")
                canonical_parent = target.get("canonical_parent_path")
                pre_state_rows = target.get("pre_state_rows")
                requested_type = target.get("requested_object_type")
                if (
                    not isinstance(target_path, str)
                    or not isinstance(canonical_parent, str)
                    or not isinstance(pre_state_rows, list)
                    or len(pre_state_rows) != 1
                    or not isinstance(pre_state_rows[0], Mapping)
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A localized existing audio.import target lacks its exact canonical live pre-state.",
                        details={"index": index, "target": target},
                    )
                parent, separator, leaf = target_path.rpartition("\\")
                if (
                    not separator
                    or not parent
                    or not leaf
                    or canonical_parent != parent
                    or "<" in target_path
                    or ">" in target_path
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A localized existing audio.import target has a malformed canonical logical path.",
                        details={
                            "index": index,
                            "target_path": target_path,
                            "canonical_parent_path": canonical_parent,
                        },
                    )
                live_type = pre_state_rows[0].get("type")
                if not _import_object_type_matches(live_type, "Sound Voice"):
                    raise OperationContractError(
                        "INVALID_TARGET_TYPE",
                        "A localized existing audio.import target must resolve to a Sound Voice-compatible object.",
                        details={
                            "index": index,
                            "target_path": target_path,
                            "required_type": "Sound Voice",
                            "actual_type": live_type,
                        },
                    )
                if (
                    isinstance(requested_type, str)
                    and _object_type_token(requested_type) not in {"sound", "soundvoice"}
                ):
                    raise OperationContractError(
                        "INVALID_TARGET_TYPE",
                        "An explicit object_type conflicts with the localized Sound Voice wire target.",
                        details={
                            "index": index,
                            "target_path": target_path,
                            "requested_type": requested_type,
                            "required_type": "Sound Voice",
                        },
                    )
                input_object_path = row.get("objectPath")
                if not isinstance(input_object_path, str):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A localized existing audio.import row lacks its requested objectPath.",
                        details={"index": index, "objectPath": input_object_path},
                    )
                localized_active_source = (target.get("localized_audio_file_source_id")
                    if "localized_source_snapshot" in target else _bind_localized_import_source(target, read=read,
                        preserve_media_version=request.version if target.get("dialogue_association_binding") else None))
                source_kind = target.get("source_file", {}).get("kind")
                metadata_fields = []
                for expected in target.get("localized_owner_field_metadata", []):
                    observed = _read_property_info(read, object_id=target["preexisting_id"], name=expected["name"]).as_dict()
                    if not _native_snapshot_equal(observed, expected):
                        raise OperationContractError(
                            "INVALID_METADATA", "Localized owner field metadata differs from its validated class metadata.",
                            details={"index": index, "field": expected["name"], "expected": expected, "actual": observed},
                        )
                    metadata_fields.append(observed)
                if metadata_fields:
                    target["condition_metadata_guard"] = {"object_id": target["preexisting_id"], "fields": metadata_fields}
                # Console 2021/2022 reuse the language source through the typed
                # Sound Voice path; source-GUID importLocation silently imports
                # nothing there. Console 2025 instead needs that exact source
                # location to avoid creating a duplicate same-language source.
                # Keep the older wire shape outside the established 2025 lane.
                localized_guid_location = (
                    _valid_object_id(localized_active_source) and request.version == "2025.1"
                )
                wire_object_path = (
                    "" if localized_guid_location
                    else f"{canonical_parent}\\<Sound Voice>{leaf}"
                )
                row["objectPath"] = wire_object_path
                if localized_guid_location:
                    row["importLocation"] = localized_active_source
                consumed: list[str] = []
                if "objectType" in row:
                    row.pop("objectType")
                    consumed.append("object_type")
                expected_wire_fields = {
                    "audioFileBase64" if source_kind == "inline_base64" else "audioFile", "objectPath", "importLanguage",
                }
                # Preserve ordinary import fields through the localized source
                # binding. Their existing oracles verify placement, source notes,
                # and the new Event/Action independently after dispatch.
                for requested, native in (
                    ("requested_originals_subfolder", "originalsSubFolder"),
                    ("requested_notes", "notes"),
                    ("requested_audio_source_notes", "audioSourceNotes"),
                    ("validated_events", "event"),
                    ("switch_assignment_binding", "switchAssignation"),
                    ("dialogue_association_binding", "dialogueEvent"),
                ):
                    if requested in target:
                        expected_wire_fields.add(native)
                if localized_guid_location:
                    expected_wire_fields.add("importLocation")
                if set(row) != expected_wire_fields:
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A localized existing audio.import row did not reduce to the "
                        "closed versioned localized-source wire contract.",
                        details={
                            "index": index,
                            "target_path": target.get("canonical_target_path"),
                            "actual_fields": sorted(str(key) for key in row),
                            "expected_fields": sorted(expected_wire_fields),
                        },
                    )
                localized_existing_wire_normalizations.append(
                    {
                        "index": index,
                        "input_object_path": input_object_path,
                        "logical_target_path": target_path,
                        "wire_object_path": wire_object_path,
                        "wire_object_type": "Sound Voice",
                        "basis": {
                            "import_operation": "useExisting",
                            "preexisting_id": target.get("preexisting_id"),
                            "reflected_type": live_type,
                            "requested_language": language,
                            "localized_source_id": localized_active_source,
                        },
                    }
                )
                if consumed:
                    preflight_consumed_fields.append(
                        {
                            "index": index,
                            "target_path": target.get("canonical_target_path"),
                            "fields": consumed,
                            "proof": "live target type matched before dispatch",
                        }
                    )
            trusted_dispatch_rows.append(row)
        dispatch_args = {**dict(dispatch_args), "imports": trusted_dispatch_rows}
        plan = {**dict(plan), "dispatch_args": dispatch_args}

    requested_languages = sorted(
        {
            str(target["requested_language"])
            for target in targets
            if language_requires_live_project_validation(
                target.get("requested_language")
            )
        }
    )
    language_validation_flag = oracle.get(
        "language_requires_live_project_validation"
    )
    if (
        not isinstance(language_validation_flag, bool)
        or language_validation_flag != bool(requested_languages)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed import language-validation policy is malformed.",
            details={
                "declared": language_validation_flag,
                "localized_languages": requested_languages,
            },
        )
    # Every copied-media hash proof is bound to the live Project Originals
    # root.  This also gives Wine ``Y:\``/``Z:\`` result paths one sealed,
    # exact wire-to-host mapping and prevents verification against an
    # unrelated host file with matching bytes.
    media_present = any(target.get("media_expected") is True for target in targets)
    originals_context: Mapping[str, Any] | None = (
        _read_import_originals_context(
            request.version,
            read=read,
        )
        if media_present
        else None
    )
    if source_operation == "audio.import" and import_operation == "useExisting" and originals_context is not None:
        dispatch_args = _normalize_existing_sfx_imports(
            targets, dispatch_args, originals_context, version=request.version, read=read,
        )
        plan = {**dict(plan), "dispatch_args": dispatch_args}
    _reconcile_import_media_ownership(targets)

    from .effect_render_conditions import prepare_import, EffectRenderConditionError
    try:
        render_state = prepare_import(targets, version=request.version, operation=source_operation,
            import_operation=import_operation, read=read)
    except EffectRenderConditionError as exc:
        raise OperationContractError(exc.code, str(exc), details=exc.details) from exc
    native_row_mapping: list[dict[str, Any]] = []
    if source_operation == "audio.import":
        dispatch_args, native_row_mapping = _materialize_audio_import_dynamic_rows(
            dispatch_args=dispatch_args,
            targets=targets,
            version=request.version,
        )
        if request.version == "2025.1":
            # This lane has proven source-GUID importLocation support. Bind only
            # media rows; expanded Sound property rows retain their own target.
            for mapping in native_row_mapping:
                target = targets[mapping["logical_index"]]
                source_id = target.get("existing_sfx_source_id")
                if source_id is None:
                    continue
                for native in mapping["native_rows"]:
                    row = dispatch_args["imports"][native["native_index"]]
                    if "audioFile" not in row and "audioFileBase64" not in row:
                        continue
                    row["objectPath"] = ""
                    row["importLocation"] = source_id
                    row.pop("objectType", None)
                    # Source identity and copied-media destination are separate
                    # native inputs. Retain the live-attested Originals folder:
                    # dropping it flattens same-basename SFX rows onto one file.
                    native["object_path"] = ""
                    native["canonical_result_path"] = target["expected_audio_file_source_result_path"]
        plan = {**dict(plan), "dispatch_args": dispatch_args}

    language_inventory: Mapping[str, Any] | None = None
    if requested_languages:
        language_inventory = _read_import_language_inventory(request.version, read=read)
        available_names = {
            str(row["name"])
            for row in language_inventory.get("languages", [])
            if isinstance(row, Mapping) and isinstance(row.get("name"), str)
        }
        unavailable = [name for name in requested_languages if name not in available_names]
        if unavailable:
            raise OperationContractError(
                "IMPORT_LANGUAGE_UNAVAILABLE",
                "Every import language must exactly match the live Project language inventory.",
                details={
                    "requested": requested_languages,
                    "unavailable": unavailable,
                    "available": sorted(available_names),
                },
            )

    uri = (
        "ak.wwise.core.audio.import"
        if source_operation == "audio.import"
        else "ak.wwise.core.audio.importTabDelimited"
    )
    preview = _closed_operation_preview(
        uri=uri,
        args=dispatch_args,
        options={
            "return": _dedupe_fields(
                field
                for target in targets
                for field in _import_target_return_fields(
                    target,
                    version=request.version,
                )
            )
        },
        version=request.version,
        family="import",
        metadata={
            "closed_import_plan": plan.get("contract"),
            "import_operation": import_operation,
            "target_count": len(targets),
            "native_row_count": (
                len(dispatch_args.get("imports", []))
                if source_operation == "audio.import"
                and isinstance(dispatch_args.get("imports"), list)
                else 1
            ),
            "caller_expected_rows_accepted": False,
            "source_control_policy": source_control_policy,
            "preflight_consumed_fields": preflight_consumed_fields,
            **({"effect_render_read_view": render_state["field_read_platform"]} if render_state else {}),
            **(
                {"native_row_mapping": native_row_mapping}
                if native_row_mapping
                else {}
            ),
            **(
                {
                    "localized_existing_wire_normalizations": localized_existing_wire_normalizations,
                }
                if localized_existing_wire_normalizations
                else {}
            ),
        },
    )
    file_proofs: list[dict[str, Any]] = []
    if isinstance(plan.get("import_file_proof"), Mapping):
        file_proofs.append({"field": "import_file", "proof": dict(plan["import_file_proof"])})
    for proof_key in ("file_proofs", "source_file_proofs"):
        raw_proofs = plan.get(proof_key)
        if isinstance(raw_proofs, list):
            for proof in raw_proofs:
                if isinstance(proof, Mapping):
                    label = f"{proof_key}[{len(file_proofs)}]"
                    file_proofs.append({"field": label, "proof": dict(proof)})
    for index, target in enumerate(targets):
        if isinstance(target.get("existing_sfx_source_file_proof"), Mapping):
            file_proofs.append({"field": f"existing_sfx_active_original[{index}]", "proof": dict(target["existing_sfx_source_file_proof"])})
    for index, target in enumerate(targets):
        snapshot = target.get("localized_source_snapshot", {})
        for proof in snapshot.get("media_proofs", []):
            file_proofs.append({"field": f"owner_only_sources[{index}].{proof['source_id']}", "proof": dict(proof)})
    wire_path_input_audit: dict[str, Any] | None = None
    if source_operation == "audio.importTabDelimited":
        import_file_proof = plan.get("import_file_proof")
        import_file_path = dispatch_args.get("importFile")
        proven_path = (
            import_file_proof.get("path")
            if isinstance(import_file_proof, Mapping)
            else None
        )
        if (
            not isinstance(import_file_path, str)
            or not isinstance(proven_path, str)
            or not Path(proven_path).is_absolute()
            or import_file_path != proven_path
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Tab-delimited import wire-path input is not bound to its canonical file proof.",
            )
        wire_path_input_audit = {
            "contract": WWISE_WIRE_PATH_INPUT_AUDIT_CONTRACT,
            "uri": uri,
            "scope": "transient_dispatch_read_paths_only",
            "paths": [
                {
                    "section": "args",
                    "json_path": "$.args.importFile",
                    "field": "importFile",
                    "role": "read",
                    "raw_path": import_file_path,
                    "resolved_path": proven_path,
                }
            ],
        }
    guard = {
        "source_operation": source_operation,
        "class_metadata": [row for target in targets for row in target.get("class_metadata", [])],
        "file_proofs": file_proofs,
        "path_snapshots": path_snapshots,
        "dialogue_associations": [binding for target in targets for binding in target.get("dialogue_association_bindings", [])],
        "switch_assignments": [target["switch_assignment_binding"] for target in targets if "switch_assignment_binding" in target],
        "existing_sfx_source_snapshots": [target["existing_sfx_source_snapshot"] for target in targets
                                          if "existing_sfx_source_snapshot" in target],
        "empty_sfx_source_snapshots": [target["empty_sfx_source_snapshot"] for target in targets
                                       if "empty_sfx_source_snapshot" in target],
        "localized_source_snapshots": [target["localized_source_snapshot"] for target in targets
                                       if "localized_source_snapshot" in target],
        "source_owner_replace_subtrees": [{"owner": target["explicit_source_owner"], "rows": target["source_owner_replace_subtree"]}
            for target in targets if "source_owner_replace_subtree" in target],
        "owner_only_replace_subtrees": [target["owner_only_replace_subtree"] for target in targets
            if "owner_only_replace_subtree" in target],
        "planned_owner_field_metadata": [target["planned_owner_field_metadata"] for target in targets
            if "planned_owner_field_metadata" in target],
        "language_inventory": _json_mapping(language_inventory) if language_inventory is not None else None,
    }
    if wire_path_input_audit is not None:
        guard["wire_path_input_audit"] = wire_path_input_audit
    guard["originals_context"] = (
        _json_mapping(originals_context)
        if originals_context is not None
        else None
    )
    verification = {
        "kind": "closed-audio-import",
        "source_operation": source_operation,
        "uri": uri,
        "version": request.version,
        "import_operation": import_operation,
        "targets": targets,
        **({"owner_only_language_inventory": _json_mapping(language_inventory)}
           if any(target.get("localized_owner_fields") is True for target in targets) else {}),
        "allowed_result_paths": sorted(allowed_result_paths),
        "result_contract": oracle.get("result_contract"),
        "error_log_is_failure": True,
        "native_directive_boundaries": sorted(
            {
                boundary
                for target in targets
                for boundary, present in (
                    ("decision_path_sequence_not_read_back", any(binding.get("requested_effect") == "associate_explicit_path" for binding in target.get("dialogue_association_bindings", []))),
                    (
                        "dialogue_event_result_and_target_verified_side_effect_not_fully_reconstructed",
                        "dialogue_association_binding" not in target and ("requested_dialogue_event" in target
                        or bool(target.get("requested_dialogue_events"))),
                    ),
                    (
                        "switch_assignment_result_and_target_verified_side_effect_not_fully_reconstructed",
                        "switch_assignment_binding" not in target and ("requested_switch_assignment" in target
                        or bool(target.get("requested_switch_assignments"))),
                    ),
                )
                if present
            }
        ),
    }
    verification["originals_context"] = (
        _json_mapping(originals_context)
        if originals_context is not None
        else None
    )
    cleanup = {
        "kind": "retain-project-and-outputs",
        "automatic": False,
        "automatic_retry": False,
        "irreversible": import_operation == "replaceExisting",
        "created_guid_source": "execution_result.result.objects",
    }
    state = {"closed_import_plan": _json_mapping(plan), "import_guard": guard, **render_state}
    localized_metadata_guards = [target["condition_metadata_guard"] for target in targets if "condition_metadata_guard" in target]
    if localized_metadata_guards:
        state["condition_metadata_guards"] = [*state.get("condition_metadata_guards", []), *localized_metadata_guards]
    return preview, roles, state, verification, cleanup
