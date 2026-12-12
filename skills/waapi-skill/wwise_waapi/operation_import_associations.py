"""Bind imported Dialogue Events, Switch groups and direct assignments."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from . import operation_switch_assignment as switch_assignment
from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .builders.switchcontainer import GET_ASSIGNMENTS_URI as SWITCHCONTAINER_GET_ASSIGNMENTS_URI
from .operation_contracts import OperationContractError, ReadCall
from .operation_field_metadata import (
    _read_property_info,
    _require_object_property_value,
    _require_object_reference_metadata,
)
from .operation_field_values import _reference_value_is_observed
from .operation_identity import IDENTITY_RETURN_FIELDS, _resolve_identity
from .operation_object_reads import (
    _object_class_matches,
    _object_type_token,
    _read_object_path_rows,
    _read_object_type_catalog,
    _resolve_object_type,
    _valid_object_id,
)
from .operation_readbacks import (
    field_value as _field_value,
    identity_key as _identity_key,
    object_rows as _rows,
    parent_value as _parent_value,
    same_identity as _same_identity,
)
from .operation_reference_targets import _require_reference_target_allowed
from .operation_switch_assignment import SWITCH_GROUP_REFERENCE


def _read_import_dialogue_referrers(owner_id: Any, *, read: ReadCall) -> list[dict[str, Any]]:
    if not _valid_object_id(owner_id):
        raise OperationContractError("INVALID_READBACK", "Dialogue association membership requires an exact imported owner GUID.")
    rows = _rows(read(OBJECT_GET_URI, {"waql": f'from object "{owner_id}" select referencesTo take 129'},
        {"return": [*IDENTITY_RETURN_FIELDS, "classId", "owner", "AudioNode"]}))
    if len(rows) > 128 or any(not _valid_object_id(row.get("id")) for row in rows):
        raise OperationContractError("INVALID_READBACK", "Dialogue association referrers exceed the complete bound or lack canonical GUIDs.")
    if len({_identity_key(row["id"]) for row in rows}) != len(rows):
        raise OperationContractError("INVALID_READBACK", "Dialogue association referrers contain duplicate GUIDs.")
    return sorted(rows, key=lambda row: _identity_key(row["id"]))


def _require_import_dialogue_existing_event_mode(import_operation: Any, *, event_path: str, event_exists: bool) -> None:
    if not event_exists or import_operation == "useExisting":
        return
    mode = "replace" if import_operation == "replaceExisting" else "create"
    raise OperationContractError(
        "IMPORT_DIALOGUE_EXISTING_EVENT_MODE_UNSAFE",
        "A bound existing Event cannot be reused inside a global createNew/replaceExisting import. "
        f"First {mode} the Sound without the existing Event directive. Then bind the resulting Sound "
        "and the existing DialogueEvent in a new audio.import Draft and separately Preview, confirm, execute and verify its useExisting update.",
        details={"import_operation":import_operation,"event_path":event_path,
            "boundary":"global_import_mode_does_not_guarantee_existing_DialogueEvent_reuse",
            "safe_workflow":[
                {"operation":"audio.import","mode":mode,"action":f"{mode} the Sound without an existing DialogueEvent directive; Preview, authorize, execute and verify"},
                {"operation":"audio.import","mode":"reimport","action":"bind the resulting Sound and existing DialogueEvent; declare the existing Sound with that Event handle and requested conditions; separately Preview, authorize, execute and verify"}],
            "no_extra_write_in_this_transaction":True})


def _prepare_import_dialogue_association(target: dict[str, Any], *, index: int,
        roles: dict[str, ResolvedObject], path_snapshots: list[dict[str, Any]], read: ReadCall, version: str) -> None:
    declaration = target["requested_dialogue_event"]
    event_path = declaration["path"]
    parent = _resolve_identity({"kind": "path", "value": event_path.rpartition("\\")[0]},
        role=f"import_dialogue[{index}].parent", read=read)
    if parent.row.get("type") not in {"WorkUnit", "Folder"}:
        raise OperationContractError("INVALID_TARGET_TYPE", "The new DialogueEvent requires an exact existing Dynamic Dialogue folder or Work Unit parent.")
    fields = [*IDENTITY_RETURN_FIELDS, "classId", "parent"]
    existing = _read_object_path_rows(event_path, fields=fields, read=read)
    event_id = declaration.get("existing_id")
    if existing:
        if event_id is None and target.get("dialogue_from_table") is not True:
            raise OperationContractError("DIALOGUE_EVENT_TARGET_EXISTS", "Use an exact existing Dialogue Event handle to update an existing Event.")
        event = _resolve_identity({"kind":"id", "value":event_id} if event_id else {"kind":"path", "value":event_path},
            role=f"import_dialogue[{index}].event", read=read)
        if (len(existing) != 1 or event.row.get("type") != "DialogueEvent" or event.row.get("path") != event_path
                or not _same_identity(existing[0].get("id"), event.object)
                or not _same_identity(_parent_value(existing[0].get("parent")), parent.object)):
            raise OperationContractError("INVALID_TARGET_TYPE", "Existing Dialogue Event must retain its exact GUID, class, path and parent.")
        event_id = event.object
        roles[f"import_dialogue[{index}].event"] = event
    elif event_id is not None:
        raise OperationContractError("IDENTITY_MISMATCH", "The bound existing Dialogue Event path no longer resolves to that Event.")
    catalog = _read_object_type_catalog(read)
    event_class = _resolve_object_type("DialogueEvent", catalog=catalog)
    if existing and not _object_class_matches(existing[0].get("classId"), event_class.class_id):
        raise OperationContractError("INVALID_TARGET_TYPE", "Existing Dialogue Event class differs from live class metadata.")
    # Sound name-only creation retains its proven no-Entry prerequisite. New
    # owner forms require live AudioNode admission, even without a decision path.
    entry_classes = [row for row in catalog if row.name == "MultiSwitchEntry"]
    conditions = declaration.get("conditions", [])
    directive = event_path
    seen_groups = set()
    for position, condition in enumerate(conditions):
        group = _resolve_identity(condition["group"], role=f"import_dialogue[{index}].group[{position}]", read=read)
        group_type = group.row.get("type")
        root = "Switches" if group_type == "SwitchGroup" else "States" if group_type == "StateGroup" else None
        prefix = f"\\{root}\\Default Work Unit\\"
        group_path = group.row.get("path", "")
        if root is None or not group_path.startswith(prefix) or group.object.casefold() in seen_groups:
            raise OperationContractError("INVALID_DIALOGUE_CONDITION", "Dialogue conditions require distinct exact existing Switch/State groups below their Default Work Unit.")
        relative = group_path[len(prefix):]
        if not relative or any(c in relative for c in "<>:@|.\r\n\t"):
            raise OperationContractError("INVALID_DIALOGUE_CONDITION", "The exact group cannot be expressed in documented Dialogue path syntax.")
        seen_groups.add(group.object.casefold())
        value_name = "*"
        if condition["value"] != "*":
            value = _resolve_identity(condition["value"], role=f"import_dialogue[{index}].value[{position}]", read=read)
            switch_assignment.require_value_group(value, group)
            if value.row.get("type") != ("Switch" if root == "Switches" else "State"):
                raise OperationContractError("INVALID_TARGET_TYPE", "Dialogue value class must match its group.")
            value_name = value.row.get("name", "")
            if not value_name or any(c in value_name for c in "\\/<>:@|.*\r\n\t"):
                raise OperationContractError("INVALID_DIALOGUE_CONDITION", "Dialogue value must have an exact representable name.")
            roles[f"import_dialogue[{index}].value[{position}]"] = value
        roles[f"import_dialogue[{index}].group[{position}]"] = group
        directive += ("@Path:" if position == 0 else ".") + f"<{ 'Switch Group' if root == 'Switches' else 'State Group'}:{relative}>" + value_name
    entry_field_metadata = []
    validate_owner = bool(conditions) or _object_type_token(target.get("metadata_object_type")) != "sound"
    if validate_owner and len(entry_classes) != 1:
        raise OperationContractError("INVALID_METADATA", "Dialogue owner admission requires the live MultiSwitchEntry class.")
    if validate_owner:
        info = _read_property_info(read, name="AudioNode", class_id=entry_classes[0].class_id)
        _require_object_reference_metadata(info)
        planned_owner = ResolvedObject(identity=ObjectIdentity(path=target["canonical_target_path"]),
            object=target["canonical_target_path"], resolution="planned-import-owner",
            row={"type":target["metadata_object_type"]})
        try:
            _require_reference_target_allowed(info, planned_owner)
        except OperationContractError as exc:
            container_spelling = (exc.error_code == "INVALID_REFERENCE_TARGET"
                and info.name == "AudioNode" and "Container" in exc.details.get("allowed_types", [])
                and target["metadata_object_type"] == "RandomSequenceContainer"
                and target["metadata_class_id"] == 589840)
            if not container_spelling:
                raise
            if version in {"2021.1", "2022.1"}:
                raise OperationContractError("IMPORT_DIALOGUE_OWNER_ALIAS_UNRESOLVED",
                    "This version's AudioNode metadata spells a target Container; its canonical "
                    "RandomSequenceContainer mapping is not yet established by reviewed source evidence. "
                    "No import was dispatched; this is a wrapper metadata-spelling boundary.",
                    details={"version":version, "entry_class_id":entry_classes[0].class_id,
                        "target_type":target["metadata_object_type"], "metadata_spelling":"Container",
                        "boundary":"unresolved_AudioNode_target_spelling", "mutation_dispatched":False}) from exc
            if version not in {"2023.1", "2024.1", "2025.1"} or entry_classes[0].class_id != 5439504:
                raise
            # Matching SDK MultiSwitchEntry.AudioNode possible-types tables
            # identify RandomSequenceContainer (589840). Live metadata uses
            # Container for that field; this is not a global reference alias.
            reflected_owner = ResolvedObject(identity=planned_owner.identity,
                object=planned_owner.object, resolution=planned_owner.resolution, row={"type":"Container"})
            _require_reference_target_allowed(info, reflected_owner)
        entry_field_metadata.append(info.as_dict())
    for key, native in (("probability", "Probability"), ("weight", "Weight")):
        if key in declaration:
            info = _read_property_info(read, name=native, class_id=entry_classes[0].class_id)
            _require_object_property_value(info, declaration[key])
            entry_field_metadata.append(info.as_dict())
            number = declaration[key]
            spelling = str(int(number)) if number == int(number) else repr(number)
            directive += f"|{native}:{spelling}"
    before = target.get("pre_state_rows", [])
    owner_id = before[0]["id"] if before else None
    before_referrers = _read_import_dialogue_referrers(owner_id, read=read) if owner_id else []
    target["dialogue_association_binding"] = {"path": event_path, "parent_id": parent.object,
        "event_class_id": event_class.class_id, "event_id":event_id,
        "event_before":existing[0] if existing else None,
        "entry_class_id": entry_classes[0].class_id if len(entry_classes) == 1 else None,
        "requested_effect": "associate_explicit_path" if conditions else "reuse_event" if event_id else "create_event", "owner_id": owner_id,
        "numeric_properties": {native:declaration[key] for key,native in (("probability","Probability"),("weight","Weight")) if key in declaration},
        "entry_field_metadata": entry_field_metadata, "directive": directive, "before": before_referrers}
    target["class_metadata"].append(event_class.as_dict())
    if validate_owner: target["class_metadata"].append(entry_classes[0].as_dict())
    roles[f"import_dialogue[{index}].parent"] = parent
    path_snapshots.append({"path": event_path, "fields": fields, "rows": existing})


def _prepare_import_switch_assignment(target: dict[str, Any], *, index: int,
                                      roles: dict[str, ResolvedObject], read: ReadCall,
                                      directives: Sequence[str] | None = None,
                                      planned_parent_type: str | None = None,
                                      planned_group_identity: Mapping[str, Any] | None = None,
                                      replace_existing: bool = False) -> None:
    parsed = []
    declaration = target.get("requested_switch_assignment")
    group_identity = declaration.get("group") if isinstance(declaration, Mapping) else planned_group_identity
    closed_group_input = group_identity is not None
    group_only = (isinstance(declaration, Mapping) and "value" not in declaration)
    if directives is not None:
        for directive in directives:
            match = re.fullmatch(r"(<(Switch Group|State Group):([^<>]+)>)([^<>]*)", directive)
            if match is None:
                raise OperationContractError("INVALID_SWITCH_VALUE", "Each TSV Switch Assignation requires one documented group descriptor and an optional exact existing value.")
            parsed.append(match)
    group_only = group_only or (bool(parsed) and all(not match[4] for match in parsed))
    group_only_container = (group_only
                            and _object_type_token(target.get("metadata_object_type")) == "switchcontainer")
    container_path = (target["canonical_target_path"] if group_only_container
                      else target["canonical_target_path"].rpartition("\\")[0])
    planned_container = ((group_only_container and not target.get("pre_state_rows"))
                         or container_path in target.get("missing_ancestor_paths", []))
    container_type = target.get("metadata_object_type") if group_only_container else planned_parent_type
    if planned_container and (not (parsed or group_identity) or _object_type_token(container_type) != "switchcontainer"):
        raise OperationContractError("IMPORT_SWITCH_CONTAINER_BINDING_REQUIRED",
            "A planned assignment container requires an explicitly typed SwitchContainer and one exact existing group descriptor in the immutable table.")
    container = (None if planned_container else _resolve_identity({"kind": "path", "value": container_path},
                 role=f"import_switch[{index}].container", read=read))
    if container is not None and container.row.get("type") != "SwitchContainer":
        raise OperationContractError("INVALID_TARGET_TYPE", "A Switch import assignment requires its exact direct SwitchContainer, or the typed container itself for a group-only descriptor.")
    before_owner = target.get("pre_state_rows", [])
    if before_owner and not group_only_container and (container is None or not _same_identity(_parent_value(before_owner[0].get("parent")), container.object)):
        raise OperationContractError("INVALID_RELATIONSHIP", "The existing imported owner must be a direct child of the SwitchContainer.")
    assignments = (
        switch_assignment.assignment_snapshot(read(SWITCHCONTAINER_GET_ASSIGNMENTS_URI, {"id": container.object}, {}))
        if container is not None else []
    )
    if group_identity is not None or group_only or planned_container:
        if group_identity is None:
            group_type = "SwitchGroup" if parsed[0][2] == "Switch Group" else "StateGroup"
            hierarchy = "Switches" if group_type == "SwitchGroup" else "States"
            relative = parsed[0][3]
            if any(not part or part in {".", ".."} or part != part.strip()
                   or any(c in part for c in "/<>:|\r\n\t") for part in relative.split("\\")):
                raise OperationContractError("INVALID_SWITCH_VALUE", "The group descriptor requires a bounded Default-Work-Unit-relative group path.")
            group_identity = {"kind": "path", "value": f"\\{hierarchy}\\Default Work Unit\\{relative}"}
        else:
            group_type = None
        group = _resolve_identity(group_identity, role=f"import_switch[{index}].group", read=read)
        if group.row.get("type") not in {"SwitchGroup", "StateGroup"} or group_type is not None and group.row.get("type") != group_type:
            raise OperationContractError("INVALID_TARGET_TYPE", "The exact existing group must match its descriptor type.")
        group_rows = (_rows(read(OBJECT_GET_URI, {"from": {"id": [container.object]}},
                                {"return": ["id", SWITCH_GROUP_REFERENCE]}))
                      if container is not None else [])
        if container is not None and (len(group_rows) != 1 or not _same_identity(group_rows[0].get("id"), container.object)
                or not any(key in group_rows[0] for key in (SWITCH_GROUP_REFERENCE, "@" + SWITCH_GROUP_REFERENCE))
                or not _reference_value_is_observed(_field_value(group_rows[0], SWITCH_GROUP_REFERENCE))):
            raise OperationContractError("INVALID_READBACK", "The existing container must expose its complete group reference before import.")
        before_group_id = switch_assignment.group_reference(group_rows)
        replacing_container = replace_existing and group_only_container and bool(before_owner)
        if assignments and not _same_identity(before_group_id, group.object) and not replacing_container:
            raise OperationContractError("IMPORT_SWITCH_GROUP_CHANGE_WITH_ASSIGNMENTS_UNSUPPORTED",
                "Changing an occupied container group without whole-container replacement requires an explicit pair-removal contract; no existing pair is silently discarded.")
    else:
        group = switch_assignment.resolve_group(container, read=read, resolve_identity=_resolve_identity)
        before_group_id = group.object
    value_type = "Switch" if group.row["type"] == "SwitchGroup" else "State"
    hierarchy = "Switches" if value_type == "Switch" else "States"
    prefix = f"\\{hierarchy}\\Default Work Unit\\"
    group_path = group.row.get("path")
    if not isinstance(group_path, str) or not group_path.startswith(prefix):
        raise OperationContractError("IMPORT_SWITCH_GROUP_PLACEMENT_UNSUPPORTED", "The reviewed group descriptor binds groups below Default Work Unit; other Work Unit spellings remain unresolved, not established native limitations.")
    relative_group = group_path[len(prefix):]
    if not relative_group or any(c in relative_group for c in "<>:|\r\n\t"):
        raise OperationContractError("INVALID_SWITCH_VALUE", "The resolved group cannot be represented by the documented import directive.")
    descriptor = f"<{ 'Switch Group' if value_type == 'Switch' else 'State Group'}:{relative_group}>"
    value_names = ([] if group_only else [declaration.get("value") if isinstance(declaration, Mapping) else declaration]) if directives is None else []
    if directives is not None:
        for match in parsed:
            if match[1] != descriptor:
                raise OperationContractError("IMPORT_SWITCH_GROUP_MISMATCH", "Each TSV Switch Assignation must match the direct SwitchContainer's exact existing group and type.")
            if match[4]:
                value_names.append(match[4])
    states: list[ResolvedObject] = []
    for value_index, value_name in enumerate(value_names):
        if (not isinstance(value_name, str) or not value_name or value_name != value_name.strip()
                or len(value_name) > 255 or any(c in value_name for c in "\\/<>:\r\n\t|")):
            raise OperationContractError("INVALID_SWITCH_VALUE", "An import Switch value must be one exact Switch/State name.")
        value_role = f"import_switch[{index}].value" + (f"[{value_index}]" if directives is not None else "")
        state = _resolve_identity({"kind": "scoped-name", "parent": {"kind": "id", "value": group.object},
                                   "type": value_type, "name": value_name}, role=value_role, read=read)
        if state.row.get("type") != value_type or state.row.get("name") != value_name:
            raise OperationContractError("INVALID_TARGET_TYPE", "The exact import Switch value must match its group's value type and requested name.")
        switch_assignment.require_value_group(state, group)
        roles[value_role] = state
        states.append(state)
    if container is not None:
        roles[f"import_switch[{index}].container"] = container
    container_class = _resolve_object_type("SwitchContainer", catalog=_read_object_type_catalog(read))
    target["class_metadata"].append(container_class.as_dict())
    group_metadata = None
    if closed_group_input:
        info = _read_property_info(read, name=SWITCH_GROUP_REFERENCE, class_id=container_class.class_id)
        _require_object_reference_metadata(info)
        _require_reference_target_allowed(info, group)
        group_metadata = info.as_dict()
    roles[f"import_switch[{index}].group"] = group
    target["switch_assignment_binding"] = {"container_id": container.object if container is not None else None,
        "container_path": container_path, "container_class_id": container_class.class_id, "group_id": group.object,
        "before_group_id": before_group_id,
        "value_id": states[0].object if states else None, "before": assignments,
        "directive": descriptor + (states[0].row["name"] if states else "")}
    if group_metadata is not None:
        target["switch_assignment_binding"]["group_metadata"] = group_metadata
    if directives is not None or group_only:
        target["switch_assignment_binding"]["value_ids"] = [state.object for state in states]
