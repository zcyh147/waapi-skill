"""Bind graph occurrences to live classes, fields, relationships and collision evidence."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping, Sequence

from . import operation_limits
from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .builders.metadata import ObjectTypeMetadataRecord, PropertyInfoMetadataRecord
from .condition_limits import MAX_CONDITION_CONTROLLERS, MAX_CONDITION_PATH_FIELDS
from .identity_limits import MULTI_IDENTITY_READ_MAX_IDS
from .metadata_restrictions import MetadataRestrictionError, is_master_bus_visibility_dependency
from .object_capabilities import object_child_capability
from .object_inline_curve import InlineCurveError, prepare_inline_curve
from .operation_contracts import OperationContractError, ReadCall
from .operation_effect_placement import (
    _observe_effect_shareset_placement,
    _observe_independent_effect_ancestry,
)
from .operation_field_dependencies import _apply_reference_activation_dependencies
from .operation_field_metadata import (
    _read_property_info_cached,
    _require_object_property_value,
    _require_object_reference_metadata,
)
from .operation_field_values import _REFERENCE_ACTIVATION_FIELD_NAME
from .operation_identity import IDENTITY_RETURN_FIELDS, _resolve_identity
from .operation_object import (
    OBJECT_SET_REFERENCE_ARRAY_VERSIONS,
    ObjectCurveDescriptor,
    ObjectNodeDescriptor,
    ObjectOperationContractError,
    flatten_request_nodes,
    materialize_waapi_node,
)
from .operation_object_reads import (
    OBJECT_LIST_SNAPSHOT_FIELDS,
    _PLUGIN_GUID,
    _dedupe_fields,
    _object_type_matches,
    _object_type_token,
    _read_direct_children,
    _read_object_id_rows,
    _read_object_path_rows,
    _require_object_class_id,
    _resolve_object_type,
    _valid_object_id,
)
from .operation_plugin import (
    _materialize_plugin_object,
    normalize_plugin_creation,
    plugin_verification_fields,
    validate_plugin_property_metadata,
    validate_plugin_target,
)
from .operation_readbacks import (
    field_value as _field_value,
    identity_key as _identity_key,
    reference_identity as _reference_identity,
    object_rows as _rows,
    same_identity as _same_identity,
)
from .operation_reference_targets import _require_reference_target_allowed
from .operation_replacement import (
    OBJECT_REPLACE_SNAPSHOT_FIELDS,
    _capture_replace_subtree_snapshot,
)
from .operation_rtpc_rows import _resolve_graph_rtpc_target


OBJECT_SET_IMPORT_READBACK_FIELDS = (
    "id",
    "classId",
    "name",
    "type",
    "path",
    "parent",
    "activeSource",
    "audioSource:language",
    "originalFilePath",
    "sound:originalWavFilePath",
)


def _capture_planned_rename_collision(row, *, read):
    collision = ResolvedObject(identity=ObjectIdentity(id=row["id"]), object=row["id"], resolution="live-exact-path", row=row)
    identities = [item["id"] for item in _capture_replace_subtree_snapshot(collision, read=read)]
    if len(identities) > MULTI_IDENTITY_READ_MAX_IDS:
        raise OperationContractError("MULTI_IDENTITY_READ_LIMIT_EXCEEDED", "Rename preservation exceeds the exact read bound")
    fields = ["id", "name", "type", "path", "parent", "owner", "notes", "classId"]
    rows = _rows(read(OBJECT_GET_URI, {"from": {"id": identities}}, {"return": fields}))
    if len(rows) != len(identities) or len({row.get("id") for row in rows}) != len(identities) or {row.get("id") for row in rows} != set(identities):
        raise OperationContractError("INVALID_READBACK", "Rename collision preservation must resolve every old GUID exactly once")
    return {"fields": fields, "rows": [{key: item[key] for key in fields if key in item} for item in sorted(rows, key=lambda item: item["id"])]}


def _action_collision_preview(nodes, conflict):
    return [{'event_id': node['action_parent_snapshot']['object_id'],
        'mode': node.get('on_name_conflict', conflict),
        'previous_action_ids': [row['id'] for row in node['action_parent_snapshot']['rows']],
        'merged_action_id': node.get('preexisting_id'),
        'retired_action_ids': node['action_parent_snapshot'].get('retired_ids', []),
        'new_occurrences': node['action_parent_snapshot']['new_occurrences'],
        'notes': 'preserve_existing' if node.get('preexisting_id') else 'apply_to_new_occurrences'}
        for node in nodes if node.get('action_constructor') and node.get('action_parent_snapshot')]


def _prepare_action_collision(spec, conflict, *, read, replacement_snapshots, specs=()):
    """Bind a blank-name collision only from the complete exact Event roster."""
    spec['on_name_conflict'] = conflict
    spec.pop('expected_path', None)  # Action display paths derive from its fields.
    if conflict in {'fail', 'rename'}:
        return
    snapshot = spec.get('action_parent_snapshot')
    if snapshot is None:
        parent = next((row for row in specs if row['request_path'] == spec.get('parent_request_path')), None)
        count = sum(bool(row.get('action_constructor')) and row.get('parent_request_path') == spec.get('parent_request_path') for row in specs)
        if (parent is not None and parent.get('canonical_type') == 'Event' and parent.get('class_id') == 131088
                and not parent.get('existing_target') and not parent.get('preexisting_id') and count == 1):
            spec['fresh_action_parent'] = {'request_path': parent['request_path'], 'class_id': parent['class_id'],
                'collision_effect': 'one_fresh_occurrence_under_new_Event'}
            return
        raise OperationContractError('ACTION_COLLISION_PARENT_REQUIRED',
            'Action merge/replace needs one proven fresh Event occurrence or a sealed exact existing Event roster. For multiple new Actions, create the Event first, then use a separate Action Preview or rename.')
    before = snapshot['rows']
    if len(before) > 1 or snapshot['new_occurrences'] != 1:
        raise OperationContractError('AMBIGUOUS_ACTION_COLLISION',
            'Blank Action names do not identify one collision. Select the exact existing Action GUID to configure it, or use rename to append fresh Actions.')
    if not before:
        return
    old = before[0]
    if conflict == 'merge':
        fields = _object_spec_return_fields(spec)
        rows = _read_object_id_rows(old['id'], fields=fields, read=read)
        if len(rows) != 1 or not _object_spec_row_matches(rows[0], spec, old['id']):
            raise OperationContractError('INVALID_READBACK', 'The unique Action collision lost its exact identity/class.')
        spec['preexisting_id'], spec['pre_state'] = old['id'], rows[0]
        snapshot['merged_id'] = old['id']
        snapshot['new_occurrences'] = 0
    else:
        rows = _read_object_id_rows(old['id'], fields=OBJECT_REPLACE_SNAPSHOT_FIELDS, read=read)
        if len(rows) != 1 or not _same_identity(rows[0].get('id'), old['id']):
            raise OperationContractError('INVALID_READBACK', 'The Action replacement root must retain its exact GUID.')
        collision = ResolvedObject(identity=ObjectIdentity(id=old['id']), object=old['id'],
            resolution='live-unique-Action-collision', row=rows[0])
        replacement_snapshots.append({'root_id': old['id'], 'root_path': old['path'],
            'fields': list(OBJECT_REPLACE_SNAPSHOT_FIELDS), 'rows': _capture_replace_subtree_snapshot(collision, read=read)})
        snapshot['retired_ids'] = [old['id']]


def _prepare_prospective_reference_hierarchy(
    references, *, class_id, class_info=None, version=None, read=None, platform=None, playlist_owner=None, playlist_mode="append",
):
    """Validate new-node reference edges against explicit prospective values."""
    from .planned_references import PlannedReferenceTarget
    by_name = {info.name.casefold(): (info, targets) for info, targets in references}
    conditions, controllers, validated = [], set(), set()

    def visit(info, target, path):
        key = (info.name.casefold(), _identity_key(target.object))
        if info.name.casefold() in path:
            raise OperationContractError("REFERENCE_DEPENDENCY_CYCLE", "Prospective reference hierarchy contains a cycle.")
        if key in validated:
            return
        if len(path) >= MAX_CONDITION_PATH_FIELDS:
            raise OperationContractError("REFERENCE_DEPENDENCY_LIMIT", "Prospective reference hierarchy exceeds the field path budget.")
        rows = info.restriction.get("restrictions") or []
        parents = []
        for row in rows:
            if isinstance(row, Mapping) and "childOfReference" in row:
                name = row["childOfReference"]
                if set(row) != {"childOfReference"} or not isinstance(name, str) or _REFERENCE_ACTIVATION_FIELD_NAME.fullmatch(name) is None:
                    raise OperationContractError("INVALID_METADATA", "Prospective parent restriction must name one exact reference field.")
                if name not in parents:
                    parents.append(name)
        # Keep all existing type/classifier boundaries. Only the independently
        # checked parent edges are removed from this ordinary target check.
        if "mustChildOf" in rows and playlist_owner is not None:
            from .playlist_reference_conditions import observe_prospective, discovery_class_target_types
            try:
                allowed = discovery_class_target_types(version=version, class_id=class_id, name=info.name, restriction=info.restriction)
                if isinstance(target, PlannedReferenceTarget) or isinstance(playlist_owner, PlannedReferenceTarget):
                    if (target.row.get('type') not in allowed
                            or not _same_identity(_reference_identity(target.row.get('parent')), playlist_owner.object)):
                        raise ValueError('Planned Playlist target must be a direct child of its declared owner')
                    condition = {'kind': 'planned_reference_parent', 'class_id': class_id,
                        'reference': info.name, 'target_id': target.object, 'parent_id': playlist_owner.object,
                        'metadata': {info.name: {'normalized': info.as_dict(), 'native': dict(info.raw)}}}
                else:
                    condition = observe_prospective(version=version, owner_id=playlist_owner.object,
                        target_id=target.object, name=info.name, restriction=info.restriction, read=read, list_mode=playlist_mode)
            except ValueError as exc:
                raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", str(exc)) from exc
            conditions.append(condition)
            validated.add(key)
            return
        ordinary = replace(info, restriction={**info.restriction, "restrictions": [
            row for row in rows if not (isinstance(row, Mapping) and "childOfReference" in row)]})
        if (class_info is not None and class_info.class_id == class_id and class_info.name == "RTPC"
                and info.name == "ControlInput" and version in {"2022.1", "2023.1", "2024.1", "2025.1"}
                and not isinstance(target, PlannedReferenceTarget)):
            # The source has an actual class scope; its chosen target already
            # exists and must satisfy the existing native classifier unchanged.
            scoped = []
            _require_reference_target_allowed(ordinary, target, read=read, platform=platform,
                conditions=scoped, wwise_version=version)
            if not scoped:
                scoped.append({"kind": "prospective_reference_metadata", "reference": info.name,
                    "target_id": target.object, "version": version})
            for condition in scoped:
                condition["source_class_metadata"] = {"class": class_info.as_dict(include_raw=True),
                    "field": info.name, "normalized": info.as_dict(), "native": dict(info.raw), "version": version}
                if condition not in conditions:
                    conditions.append(condition)
        else:
            _require_reference_target_allowed(ordinary, target)
        for name in parents:
            controllers.add(name.casefold())
            if len(controllers) > MAX_CONDITION_CONTROLLERS:
                raise OperationContractError("REFERENCE_DEPENDENCY_LIMIT", "Prospective reference hierarchy exceeds the controller budget.")
            selected = by_name.get(name.casefold())
            if selected is None or len(selected[1]) != 1:
                raise OperationContractError("REFERENCE_ACTIVATION_REQUIRED",
                    "Declare one exact controlling reference target in this creation or configure the verified object in a separate Preview.",
                    details={"reference": info.name, "parent_reference": name, "mutation_dispatched": False})
            controller_info, targets = selected
            parent = targets[0]
            _require_object_reference_metadata(controller_info, allow_hierarchy=True)
            parent_id = _reference_identity(target.row.get("parent"))
            planned = isinstance(target, PlannedReferenceTarget) or isinstance(parent, PlannedReferenceTarget)
            if (not isinstance(parent.object, str) or (not isinstance(parent, PlannedReferenceTarget) and _PLUGIN_GUID.fullmatch(parent.object) is None)
                    or not isinstance(parent_id, str) or (not isinstance(target, PlannedReferenceTarget) and _PLUGIN_GUID.fullmatch(parent_id) is None)):
                raise OperationContractError("INVALID_READBACK", "Prospective hierarchy needs canonical target and controlling parent GUIDs.")
            if not _same_identity(parent_id, parent.object):
                raise OperationContractError("INVALID_REFERENCE_TARGET", "Chosen new-object reference target is not a child of its declared controlling reference.",
                    details={"reference": info.name, "target_id": target.object, "parent_reference": name,
                             "expected_parent_id": parent.object, "actual_parent_id": parent_id})
            visit(controller_info, parent, (*path, info.name.casefold()))
            condition = {"kind": "planned_reference_parent" if planned else "prospective_reference_parent", "class_id": class_id,
                "reference": info.name, "target_id": target.object, "parent_reference": name, "parent_id": parent.object,
                "metadata": {record.name: {"normalized": record.as_dict(), "native": dict(record.raw)}
                             for record in (info, controller_info)}}
            if condition not in conditions:
                conditions.append(condition)
        validated.add(key)

    for info, targets in references:
        for target in targets:
            visit(info, target, ())
    return conditions


def _merge_observed_list_guards(
    guards: list[dict[str, Any]], observations: Sequence[dict[str, Any]], *,
    planned: Sequence[Mapping[str, Any]] = (),
) -> None:
    """One unchanged source/membership observation per exact owner List."""
    for observation in observations:
        evidence = observation["evidence"]
        planned_matches = [guard["before"] for guard in planned if guard.get("before") is not None
            and guard["before"]["evidence"]["scope"]["scope_value"] == evidence["scope"]["scope_value"]
            and guard["binding"]["declaration"]["name"] == evidence["declaration"]["name"]]
        if planned_matches:
            if len(planned_matches) != 1 or planned_matches[0] != observation:
                raise OperationContractError("INVALID_READBACK", "Planned List source or membership changed during preparation.")
            continue
        matching = [guard for guard in guards
            if guard["evidence"]["scope"]["scope_value"] == evidence["scope"]["scope_value"]
            and guard["evidence"]["declaration"]["name"] == evidence["declaration"]["name"]]
        if matching:
            if len(matching) != 1 or matching[0] != observation:
                raise OperationContractError("INVALID_READBACK", "List source or membership changed during preparation.")
        else:
            guards.append(observation)


def _resolve_merge_node_target(
    node: ObjectNodeDescriptor, spec: dict[str, Any], specs: Sequence[Mapping[str, Any]], *,
    node_paths: set[str], root_parent: ResolvedObject | None, root_collection: str,
    version: str, read: ReadCall, allow_list_merge: bool, guards: list[dict[str, Any]],
) -> ResolvedObject | None:
    """Observe one normalized occurrence; compile no node or native mutation."""
    parent_spec = next((item for item in specs if item["request_path"] == node.parent_request_path), None)
    if node.parent_request_path in node_paths:
        if parent_spec is None:
            raise OperationContractError("INVALID_PREVIEW", "Merge parent must precede its normalized child.")
        if parent_spec.get("preexisting_id") is None:
            return None  # A genuinely new owner has no pre-existing members.
        owner_id, owner_row = parent_spec["preexisting_id"], parent_spec["pre_state"]
        collection = node.collection
    else:
        if root_parent is None:
            raise OperationContractError("INVALID_PREVIEW", "Merge occurrence lacks its exact live root.")
        owner_id, owner_row = root_parent.object, root_parent.row
        collection = root_collection
    fields = _dedupe_fields([*IDENTITY_RETURN_FIELDS, "classId",
        *(descriptor.name for descriptor in (*node.properties, *node.references))])
    expected_path = None
    expected_name = node.name
    if spec.get('action_constructor'):
        snapshot = spec.get('action_parent_snapshot')
        if snapshot is None:
            return None
        if len(snapshot['rows']) > 1 or snapshot['new_occurrences'] != 1:
            raise OperationContractError('AMBIGUOUS_ACTION_COLLISION', 'Choose the exact existing Action GUID; multiple blank names cannot select one merge collision.')
        if not snapshot['rows']:
            return None
        rows = _read_object_id_rows(snapshot['rows'][0]['id'], fields=fields, read=read)
        expected_name = ''
    elif collection == "children":
        expected_path = _child_path(owner_row.get("path"), node.name, field="merge_parent.path")
        rows = _read_object_path_rows(expected_path, fields=fields, read=read)
    else:
        if not allow_list_merge:
            return None  # Replacement modes never inherit an old member's conditions.
        from .documented_list_fields import resolve_live_list_evidence, observe_list_binding
        guard = next((item for item in guards
            if item["evidence"]["scope"]["scope_value"] == owner_id
            and item["evidence"]["declaration"]["name"] == collection), None)
        if guard is None:
            try:
                evidence = resolve_live_list_evidence(version, owner_id, collection, read=read)
                guard = observe_list_binding(evidence, read=read)
            except (ValueError, KeyError, TypeError) as exc:
                raise OperationContractError("DOCUMENTED_LIST_BINDING_INVALID", str(exc)) from exc
            guards.append(guard)
        candidates = [row for row in guard["members"] if row["name"].casefold() == node.name.casefold()]
        if len(candidates) > 1:
            raise OperationContractError("AMBIGUOUS_IDENTITY", "Merge List member name must resolve at most once.")
        if not candidates:
            return None
        spec["documented_list_element_class"] = spec["class_id"]
        fields = _dedupe_fields([*fields, "owner"])
        rows = _read_object_id_rows(candidates[0]["id"], fields=fields, read=read)
        if len(rows) != 1 or any(rows[0].get(key) != candidates[0].get(key)
                for key in ("id", "name", "type", "path", "classId", "owner")):
            raise OperationContractError("INVALID_READBACK", "Merge member must retain its exact observed membership identity/class/owner.")
    if len(rows) > 1:
        raise OperationContractError("AMBIGUOUS_IDENTITY", "Merge collision must resolve at most once.")
    if not rows:
        return None
    row = rows[0]
    relation = "parent" if collection == "children" else "owner"
    if (not _valid_object_id(row.get("id")) or row.get("name") != expected_name
            or not isinstance(row.get("path"), str) or not row["path"].startswith("\\")
            or (expected_path is not None and row["path"] != expected_path)
            or type(row.get("classId")) is not int or row["classId"] != spec["class_id"]
            or not _object_type_matches(row.get("type"), spec, actual_class_id=row.get("classId"))
            or not _same_identity(_reference_identity(row.get(relation)), owner_id)):
        raise OperationContractError("INVALID_TARGET_TYPE", "Merge needs its exact matching existing class, identity and ownership edge.",
            details={"expected_class_id": spec["class_id"], "relation": relation, "owner_id": owner_id, "actual": row})
    spec["collection"] = collection
    return ResolvedObject(identity=ObjectIdentity(id=row["id"]), object=row["id"],
        resolution="live-exact-merge-collision", row=row)


def _resolve_graph_node_type(node, *, catalog, version, root_list_binding=None):
    if node.plugin is None and node.type in {"MediaPoolDatabase", "MediaPoolDatabasePath"}:
        from .media_pool_database import authority
        try:
            proof = authority(version)
        except (OSError, ValueError) as exc:
            raise OperationContractError("MEDIA_POOL_DATABASE_SOURCE_INVALID", str(exc)) from exc
        if proof is None:
            raise OperationContractError("VERSION_BEHAVIOR_BOUNDARY", "Media Pool database construction is source-certified only for Wwise 2025.1.")
        expected_class = proof["database_class" if node.type == "MediaPoolDatabase" else "path_class"]
        matches = [row for row in catalog if row.name == node.type and row.class_id == expected_class]
        if len(matches) != 1:
            raise OperationContractError("MEDIA_POOL_DATABASE_CLASS_UNPROVEN", "Media Pool construction requires its exact source-proven live class.")
        return matches[0]
    if node.plugin is None and node.type in {"WorkUnit", "Query", "SearchCriteria"}:
        from .saved_object_construction import authority, SavedConstructorError
        try:
            proof = authority(version, node.type)
        except SavedConstructorError as exc:
            raise OperationContractError(exc.code, str(exc)) from exc
        matches = [row for row in catalog if row.name == node.type and row.class_id == proof["class_id"]]
        if len(matches) != 1:
            raise OperationContractError("SAVED_CONSTRUCTOR_CLASS_UNPROVEN", "Saved object constructor requires its exact fresh source-proven class.")
        return matches[0]
    if node.plugin is None:
        if root_list_binding is not None:
            from .documented_list_fields import source_owned_music_type
            try:
                owned = source_owned_music_type(node.type, version=version, binding=root_list_binding, catalog=catalog)
            except ValueError as exc:
                raise OperationContractError('DOCUMENTED_LIST_ELEMENT_CLASS_INVALID', str(exc)) from exc
            if owned is not None:
                return owned
        return _resolve_object_type("PropertyContainer" if version == "2025.1" and node.type == "ActorMixer" else node.type, catalog=catalog)
    matches = [row for row in catalog if row.class_id == node.plugin.class_id and row.type == node.plugin.object_type]
    if len(matches) != 1:
        raise OperationContractError("INVALID_OBJECT_TYPE", "A typed graph plugin requires one fresh exact selected class and category")
    _require_object_class_id(matches[0].class_id)
    return matches[0]


def _prepare_object_node_specs(
    nodes: Sequence[ObjectNodeDescriptor],
    *,
    root_parent: ResolvedObject | None = None,
    root_collection: str = "children",
    version: str,
    type_catalog: Sequence[ObjectTypeMetadataRecord],
    read: ReadCall,
    roles: dict[str, ResolvedObject],
    canonical_types: dict[str, str],
    resolved_references: dict[str, Any],
    derived_properties: dict[str, dict[str, Any]],
    identity_cache: dict[bytes, ResolvedObject],
    property_info_cache: dict[
        tuple[str, str, str],
        PropertyInfoMetadataRecord,
    ],
    list_bindings: Sequence[Mapping[str, Any]] = (),
    result_context: Mapping[str, Any] | None = None,
    merge_existing: bool = False,
    allow_list_merge: bool = True,
    rtpc_replace_all: bool = False,
    rtpc_snapshots: dict | None = None,
    merge_guards: list[dict[str, Any]] | None = None,
    platform: str | None = None,
    live_source_parent: bool = False,
    playlist_owner: ResolvedObject | None = None,
    playlist_mode: str = "append",
    root_list_binding: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    node_paths = {node.request_path for node in nodes}
    rtpc_snapshots = {} if rtpc_snapshots is None else rtpc_snapshots
    merge_guards = [] if merge_guards is None else merge_guards
    shareset_placements = {}
    for node in nodes:
        # Semantic Voice and an explicit discovered Sound.IsVoice=true converge
        # on the same Boolean intent; language never converts an unspecified Sound.
        if (node.language is not None and node.import_arg is None
                and not any(field.name.casefold() == "isvoice" and field.value is True for field in node.properties)):
            raise OperationContractError("OBJECT_SET_VOICE_LANGUAGE_EFFECT_UNRESOLVED",
                "An explicit language without localized media still needs Source effect evidence; omit language for an empty Voice or add the requested media.",
                details={"request_path": node.request_path, "requested_language": node.language})
        requested_type_token = _object_type_token(node.type)
        uses_2025_actor_mixer_alias = (
            version == "2025.1" and requested_type_token == "actormixer"
        )
        metadata_type = (
            "PropertyContainer"
            if uses_2025_actor_mixer_alias
            else node.type
        )
        type_info = _resolve_graph_node_type(node, catalog=type_catalog, version=version,
            root_list_binding=root_list_binding if node.parent_request_path not in node_paths else None)
        if (
            uses_2025_actor_mixer_alias
            and _object_type_token(type_info.name) != "propertycontainer"
        ):
            raise OperationContractError(
                "INVALID_OBJECT_TYPE",
                "Wwise 2025.1 ActorMixer must resolve through the live PropertyContainer metadata row.",
                details={
                    "requested": node.type,
                    "resolved": type_info.as_dict(),
                },
            )
        # ``object.getTypes`` reports a broad base class in ``type`` (for
        # example, 2022.1 reports ``WObject`` for Sound, ActorMixer, and
        # RandomSequenceContainer).  ``object.create`` instead requires the
        # concrete creation token in the uniquely resolved metadata ``name``.
        canonical_type = (
            "ActorMixer"
            if uses_2025_actor_mixer_alias
            else node.plugin.object_type if node.plugin is not None else type_info.name
        )
        canonical_types[node.request_path] = canonical_type
        spec: dict[str, Any] = {
            "request_path": node.request_path,
            "parent_request_path": node.parent_request_path,
            "existing_target": False,
            "requested_name": node.name,
            "requested_type": node.type,
            "canonical_type": canonical_type,
            "class_id": type_info.class_id,
            "class_metadata": type_info.as_dict(),
            "notes_supplied": node.notes is not None,
            "requested_notes": node.notes,
            "properties": [],
            "references": [],
            "collection": root_collection if node.request_path == "$" else node.collection,
        }
        if type_info.name in {"WorkUnit", "Query", "SearchCriteria"}:
            from .saved_object_construction import authority, criterion, SavedConstructorError
            try:
                proof = criterion(version, node.name) if type_info.name == "SearchCriteria" else authority(version, type_info.name)
            except SavedConstructorError as exc:
                raise OperationContractError(exc.code, str(exc)) from exc
            spec["saved_constructor"] = proof
            spec["structural_class_id"] = type_info.class_id
        if type_info.name == "Action":
            from .action_construction import authority
            source = authority(version)
            if (type_info.class_id != source['class_id'] or node.children
                    or type(next((field.value for field in node.properties if field.name == 'ActionType'), None)) is not int
                    or not any(field.name == 'Target' for field in node.references)):
                raise OperationContractError('ACTION_CONSTRUCTOR_FIELDS_REQUIRED', 'Action construction requires its exact class, empty native name, selected ActionType and bound Target or explicit null Target')
            spec['action_constructor'] = source
            spec['action_declaration_label'] = node.name
            spec['requested_name'] = ''
            parent_spec = next((item for item in specs if item['request_path'] == node.parent_request_path), None)
            action_parent_id = (root_parent.object if node.parent_request_path is None and root_parent is not None else
                parent_spec.get('preexisting_id') if parent_spec is not None else None)
            if action_parent_id is not None:
                fields = ['id', 'name', 'type', 'path', 'classId', 'parent', 'notes', 'ActionType', 'Target']
                parent_fields = ['id', 'name', 'type', 'path', 'classId']
                parent_rows = _read_object_id_rows(action_parent_id, fields=parent_fields, read=read)
                event_classes = [item.class_id for item in type_catalog if item.name == 'Event']
                if (len(parent_rows) != 1 or not _same_identity(parent_rows[0].get('id'), action_parent_id)
                        or parent_rows[0].get('type') != 'Event' or event_classes != [parent_rows[0].get('classId')]):
                    raise OperationContractError('ACTION_PARENT_CLASS_UNPROVEN', 'Action constructor requires its exact live Event parent class')
                before = _read_direct_children(action_parent_id, fields=fields, read=read)
                if any(row.get('type') != 'Action' or row.get('classId') != source['class_id']
                        or row.get('name') != '' or type(_field_value(row, 'ActionType')) is not int for row in before):
                    raise OperationContractError('ACTION_PARENT_ROSTER_INVALID', 'Event children require exact Action identities and typed ActionType')
                spec['action_parent_snapshot'] = {'object_id': action_parent_id, 'fields': fields, 'rows': before,
                    'new_occurrences': sum(other.type == 'Action' and other.parent_request_path == node.parent_request_path for other in nodes),
                    'parent_fields': parent_fields, 'parent': parent_rows[0]}

        if node.plugin is not None and node.plugin.kind == "source":
            spec["structural_class_id"] = type_info.class_id
        if result_context and node.request_path in result_context["target_paths"]:
            spec["planned_reference_target_class"] = type_info.class_id
        if node.language is not None:
            if _object_type_token(type_info.name) != "sound":
                raise OperationContractError(
                    "INVALID_LANGUAGE_TARGET",
                    "object.set language is meaningful only for a newly created Sound Voice.",
                    details={
                        "request_path": node.request_path,
                        "canonical_type": type_info.name,
                    },
                )
            spec["requested_language"] = node.language
        if node.platform is not None:
            spec["platform"] = node.platform
        if node.import_arg is not None:
            spec["import_requested"] = True
        if node.rtpc is not None:
            spec["rtpc_binding"] = {"property": node.rtpc.property, "mode": node.rtpc_mode}
        if node.collection == "ControlInput":
            parent = next((item for item in specs if item["request_path"] == node.parent_request_path), None)
            if parent is None or not parent.get("owned_control_input"):
                raise OperationContractError("INVALID_CONTROL_INPUT_PLACEMENT", "Owned ControlInput requires its exact RTPC occurrence.")
            spec["owned_reference"] = True
        merge_target = None
        if node.rtpc is not None:
            merge_target = _resolve_graph_rtpc_target(node, spec, specs, root_parent=root_parent,
                version=version, read=read, identity_cache=identity_cache, property_info_cache=property_info_cache,
                snapshot_cache=rtpc_snapshots, replace_all=rtpc_replace_all, platform=platform)
        elif node.anonymous:
            from .documented_list_fields import is_manual_marker_class
            marker = node.collection == "Markers" and is_manual_marker_class(version, type_info.name, type_info.class_id)
            from .media_pool_database import is_path_class, authority
            directory = node.collection == "Paths" and is_path_class(version, type_info.name, type_info.class_id)
            if version not in {"2023.1", "2024.1", "2025.1"} or not (marker or directory or node.collection == "Effects" and type_info.name == "EffectSlot"):
                raise OperationContractError("ANONYMOUS_LIST_PLACEMENT_INVALID", "Anonymous construction requires source-proven List/type placement")
            spec["anonymous_list_member"] = True
            if directory:
                spec["media_pool_database"] = authority(version)
            if marker:
                spec["manual_marker"] = True
        elif merge_existing:
            merge_target = _resolve_merge_node_target(node, spec, specs, node_paths=node_paths,
                root_parent=root_parent, root_collection=root_collection, version=version, read=read,
                allow_list_merge=allow_list_merge, guards=merge_guards)
        if merge_target is not None:
            roles[f"merge:{node.request_path}"] = merge_target
            spec.update(preexisting_id=merge_target.object, pre_state=merge_target.row,
                    structural_class_id=type_info.class_id)
        if node.language is not None and node.import_arg is None:
            if merge_target is not None:
                raise OperationContractError(
                    "OBJECT_SET_VOICE_LANGUAGE_EFFECT_UNRESOLVED",
                    "Construction language does not establish a language mutation on an existing merged Voice.",
                    details={"request_path": node.request_path, "requested_language": node.language,
                             "preexisting_id": merge_target.object, "existing_path": merge_target.row.get("path")},
                )
            spec["construction_language"] = {"requested": node.language, "role": "voice-construction-context",
                "mode": "new", "expected_sources": [], "version": version}
        planned_playlist_owner = None
        if version == "2025.1" and type_info.class_id == 5636096 and merge_target is None:
            parent = next((item for item in specs if item['request_path'] == node.parent_request_path), None)
            if (parent is not None and parent['class_id'] == 589840 and node.collection == 'Playlist'
                    and result_context and node.parent_request_path in result_context['facts']):
                from .planned_references import PlannedReferenceTarget
                planned_playlist_owner = PlannedReferenceTarget(result_context['facts'][node.parent_request_path])
            if planned_playlist_owner is None and (playlist_owner is None or root_collection != "Playlist" or node.parent_request_path in node_paths):
                raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY",
                    "New PlaylistSlot construction requires the source-proven root object.create or object.set List path on an exact existing owner.")
            if not any(field.name == "PlaylistObject" for field in node.references):
                raise OperationContractError("PLAYLIST_CONSTRUCTOR_TARGET_REQUIRED",
                    "Choose the exact existing direct child before constructing this Playlist member. Empty-slot construction remains unproven.",
                    details={"request_path": node.request_path, "reference": "PlaylistObject", "mutation_dispatched": False})
        from .constructor_inputs import authority as constructor_authority, public_requirements
        try:
            constructor = constructor_authority(spec, version=version)
        except ValueError as exc:
            raise OperationContractError("CONSTRUCTOR_INPUT_AUTHORITY_INVALID", str(exc)) from exc
        if constructor is not None:
            for name in constructor["required_references"]:
                if not any(field.name == name for field in node.references):
                    raise OperationContractError("REQUIRED_CONSTRUCTOR_REFERENCE_MISSING",
                        "Choose the required reference target before creating this owned List member.",
                        details={"request_path": node.request_path, "reference": name,
                            "required_inputs": public_requirements(constructor), "field_discovery": {"class_id": type_info.class_id,
                                "meaning": name, "value": "verified_existing_object_handle"}, "mutation_dispatched": False})
            spec["constructor_inputs"] = constructor
        if type_info.name == "MediaPoolDatabasePath":
            from .media_pool_database import validate_directory
            if not node.anonymous:
                raise OperationContractError("ANONYMOUS_LIST_PLACEMENT_INVALID", "Media Pool directory entries require Gateway-owned empty names in Paths")
            path_values = [field.value for field in node.properties if field.name == "Path"]
            try:
                if len(path_values) != 1:
                    raise ValueError("Choose the live Path Field Handle and requested audio directory before creating this entry")
                validate_directory(path_values[0])
            except ValueError as exc:
                raise OperationContractError("INVALID_MEDIA_POOL_DIRECTORY", str(exc)) from exc
        metadata_scope = {"object_id": merge_target.object} if merge_target is not None else {"class_id": type_info.class_id}
        property_info_by_name: dict[str, PropertyInfoMetadataRecord] = {}
        node_derived_properties: dict[str, Any] = {}
        for descriptor in node.properties:
            info = _read_property_info_cached(
                read,
                cache=property_info_cache,
                **metadata_scope,
                name=descriptor.name,
            )
            _require_object_property_value(info, descriptor.value)
            property_info_by_name[descriptor.name.casefold()] = info
            spec["properties"].append(
                {"name": descriptor.name, "value": descriptor.value, "metadata_type": info.type}
            )
        reference_targets = []
        for child in node.children:
            if child.collection not in {"Effect", "ControlInput"}:
                continue
            if result_context is None or (child.collection == "Effect" and not node.anonymous) or (child.collection == "ControlInput" and node.rtpc is None):
                raise OperationContractError("INVALID_GRAPH_PLUGIN_PLACEMENT", "Local graph Effect requires its exact planned anonymous owner")
            field_name = child.collection
            info = _read_property_info_cached(read, cache=property_info_cache, class_id=type_info.class_id, name=field_name)
            _require_object_reference_metadata(info, allow_hierarchy=True)
            property_info_by_name[field_name.casefold()] = info
            fact = result_context["facts"][child.request_path]
            from .planned_references import PlannedReferenceTarget
            target = PlannedReferenceTarget(fact)
            reference_targets.append((info, [target]))
            spec["references"].append({"name": field_name, "target_request_path": child.request_path,
                "target_result_handle": fact["result_handle"]})
            result_context["metadata"].append({"class_id": type_info.class_id, "name": field_name, "metadata": info.as_dict()})
        for descriptor in node.references:
            documented = [binding for binding in list_bindings
                if binding.get("planned_owner", {}).get("request_path") == node.request_path
                and binding.get("declaration", {}).get("name") == descriptor.name and "reference_targets" in binding]
            if documented:
                from .documented_list_fields import validate_planned_list_source, observe_planned_reference_targets
                if (len(documented) != 1 or documented[0].get("version") != version
                        or documented[0].get("scope", {}).get("class_id") != type_info.class_id
                        or version not in OBJECT_SET_REFERENCE_ARRAY_VERSIONS or not isinstance(descriptor.target, tuple)):
                    raise OperationContractError("DOCUMENTED_LIST_BINDING_INVALID", "The planned reference List owner/source/version/shape does not match")
                binding = documented[0]
                validate_planned_list_source(binding, read=read)
                if result_context and any(target.value in result_context['handles'] for target in descriptor.targets):
                    from .documented_list_fields import legacy_playlist_authority
                    if legacy_playlist_authority(binding) is None:
                        raise OperationContractError('PLANNED_LIST_TARGET_UNAVAILABLE', 'Planned List targets require their exact source contract')
                    entries, expressions, existing = [], [], []
                    owner_handle = result_context['facts'][node.request_path]['result_handle']
                    allowed = {row['class_id'] for row in binding['declaration']['element_classes']}
                    for target in descriptor.targets:
                        target_path = result_context['handles'].get(target.value)
                        if target_path is None:
                            raise OperationContractError('PLAYLIST_TARGET_PARENT_UNRESOLVED',
                                'An existing target cannot be a direct child of this new planned owner')
                        fact = result_context['facts'][target_path]
                        if (fact['class_id'] not in allowed or fact['relation'] != 'parent'
                                or fact['parent_identity'] != owner_handle):
                            raise OperationContractError('INVALID_REFERENCE_TARGET', 'Planned Playlist target must be a direct child of its exact declared owner')
                        entries.append({'request_path': target_path})
                        expressions.append(fact['path'])
                    if [target.value for target in descriptor.targets] != binding['reference_targets']:
                        raise OperationContractError('DOCUMENTED_LIST_BINDING_INVALID', 'Planned List target order differs from its declaration')
                    live_binding = {**binding, 'reference_targets': existing}
                    spec.setdefault('documented_reference_lists', []).append({'binding': live_binding, 'targets': []})
                    spec['documented_list_owner_class'] = type_info.class_id
                    resolved_references[descriptor.request_path] = expressions
                    spec['references'].append({'name': descriptor.name, 'target_results': entries,
                        'list_mode': playlist_mode, 'list_binding': binding, 'metadata_evidence': 'documented-list'})
                    continue
                identities = []
                for offset, target_descriptor in enumerate(descriptor.targets):
                    role = f"{descriptor.request_path}[{offset}]"
                    target = _resolve_identity(target_descriptor.as_dict(), role=role, read=read, identity_cache=identity_cache)
                    roles[role] = target
                    identities.append(target.object)
                if identities != binding["reference_targets"]:
                    raise OperationContractError("DOCUMENTED_LIST_BINDING_INVALID", "Planned List target order differs from its exact declaration")
                targets = observe_planned_reference_targets(binding, read=read)
                reference_guard = {"binding": binding, "targets": targets}
                from .documented_list_fields import legacy_playlist_authority, resolve_live_list_evidence, observe_list_binding
                if legacy_playlist_authority(binding) is not None:
                    if identities and merge_target is None:
                        raise OperationContractError("PLAYLIST_TARGET_PARENT_UNRESOLVED",
                            "An existing Playlist target must be an actual direct child of the resolved owner; create the owner and children first or select an existing merge owner.")
                    before = []
                    if merge_target is not None:
                        owner_source = resolve_live_list_evidence(version, merge_target.object, descriptor.name, read=read)
                        owner_guard = observe_list_binding({**owner_source, "reference_targets": identities}, read=read)
                        reference_guard["reference_list_guard"] = owner_guard
                        before = [row["id"] for row in owner_guard["members"]]
                    spec_reference_roster = [*(before if playlist_mode == "append" else []), *identities]
                    if len(spec_reference_roster) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES:
                        raise OperationContractError("LIST_SNAPSHOT_LIMIT_EXCEEDED", "The complete reference List result exceeds the Gateway roster bound before dispatch")
                else:
                    spec_reference_roster = None
                spec.setdefault("documented_reference_lists", []).append(reference_guard)
                spec["documented_list_owner_class"] = type_info.class_id
                resolved_references[descriptor.request_path] = identities
                spec["references"].append({"name": descriptor.name, "target_id": identities, "metadata_evidence": "documented-list",
                    **({"expected_roster": spec_reference_roster} if spec_reference_roster is not None else {})})
                continue
            info = _read_property_info_cached(
                read,
                cache=property_info_cache,
                **metadata_scope,
                name=descriptor.name,
                reference_kind_version=version if type_info.name == "Action" else None,
            )
            _require_object_reference_metadata(info, allow_hierarchy=True)
            if descriptor.target is None and "notNull" in (info.restriction.get("restrictions") or []):
                raise OperationContractError("INVALID_REFERENCE_TARGET", "The selected new-object reference must not be null.",
                    details={"request_path": descriptor.request_path, "reference": descriptor.name})
            property_info_by_name[descriptor.name.casefold()] = info
            if isinstance(descriptor.target, ObjectCurveDescriptor):
                try:
                    value, proof = prepare_inline_curve(descriptor.target, token=descriptor.name, metadata=info,
                                                        scope=({"object": merge_target.object} if merge_target else {"classId": type_info.class_id}), types=type_catalog)
                except (InlineCurveError, MetadataRestrictionError) as exc:
                    raise OperationContractError(exc.error_code, str(exc)) from exc
                resolved_references[descriptor.request_path] = value
                spec["references"].append({"name": descriptor.name, "curve": value, "curve_proof": proof})
                continue
            if (result_context and getattr(descriptor.target, "kind", None) == "id"
                    and descriptor.target.value in result_context["handles"]):
                target_path = result_context["handles"][descriptor.target.value]
                fact = result_context["facts"][target_path]
                from .planned_references import PlannedReferenceTarget
                target = PlannedReferenceTarget(fact)
                reference_targets.append((info, [target]))
                resolved_references[descriptor.request_path] = fact["path"]
                spec["references"].append({"name": descriptor.name, "target_request_path": target_path,
                    "target_result_handle": fact["result_handle"]})
                result_context["metadata"].append({"class_id": type_info.class_id, "name": descriptor.name, "metadata": info.as_dict()})
                continue
            identities, targets = [], []
            for offset, target_descriptor in enumerate(descriptor.targets):
                role = descriptor.request_path + (f"[{offset}]" if isinstance(descriptor.target, tuple) else "")
                resolved = _resolve_identity(target_descriptor.as_dict(), role=role, read=read, identity_cache=identity_cache)
                if node.anonymous and descriptor.name == "Effect":
                    fields = [*OBJECT_LIST_SNAPSHOT_FIELDS, "classId"]
                    rows = _read_object_id_rows(resolved.object, fields=fields, read=read, platform=platform)
                    if len(rows) != 1 or not _same_identity(rows[0].get("id"), resolved.object):
                        raise OperationContractError("INVALID_READBACK", "A selected Effect needs its actual identity/class/ownership")
                    actual = rows[0]
                    observed = _observe_independent_effect_ancestry(actual, catalog=type_catalog, read=read, platform=platform)
                    resolved = ResolvedObject(identity=resolved.identity, object=resolved.object, resolution=resolved.resolution, row=actual)
                    spec.setdefault("anonymous_target_snapshots", []).extend([
                        {"object_id": row["id"], "fields": fields, "rows": [row], "platform": platform, "preserve_after_write": True}
                        for row in observed])
                targets.append(resolved)
                roles[role] = resolved
                identities.append(resolved.object)
            reference_targets.append((info, targets))
            value = None if descriptor.target is None else identities if isinstance(descriptor.target, tuple) else identities[0]
            resolved_references[descriptor.request_path] = value
            spec["references"].append({"name": descriptor.name, "target_id": value})
        hierarchy = []
        if merge_target is None:
            hierarchy = _prepare_prospective_reference_hierarchy(reference_targets, class_id=type_info.class_id,
                class_info=type_info, version=version, read=read, platform=platform,
                playlist_owner=(planned_playlist_owner or (playlist_owner if root_collection == "Playlist" and node.parent_request_path not in node_paths else None)),
                playlist_mode=playlist_mode)
        else:
            desired_references = {row["name"].casefold(): row.get("target_id", row.get("curve")) for row in spec["references"]}
            for info, targets in reference_targets:
                for target in targets:
                    _require_reference_target_allowed(info, target, source_id=merge_target.object, read=read,
                        platform=platform, desired_references=desired_references, conditions=hierarchy,
                        property_info_cache=property_info_cache, wwise_version=version)
        if hierarchy:
            spec["reference_target_conditions"] = hierarchy
        if merge_target is not None:
            requirements, applicability, related = {}, {}, []
            structural_applicability = {}
            for info in tuple(property_info_by_name.values()):
                activators = _apply_reference_activation_dependencies(info, read=read, object_id=merge_target.object,
                    property_specs=spec["properties"], property_info_by_name=property_info_by_name,
                    derived_properties=node_derived_properties, request_path=node.request_path,
                    property_info_cache=property_info_cache, wwise_version=version, override_applicability=applicability, structural_applicability=structural_applicability,
                    _condition_sources=tuple(property_info_by_name.values()), reference_requirements=requirements,
                    desired_references=desired_references, related_conditions=related, platform=platform)
                for reference in spec["references"]:
                    if reference["name"] == info.name and activators:
                        reference["activation_properties"] = list(activators)
            for name, identity in requirements.items():
                if name.casefold() not in desired_references:
                    spec["references"].append({"name": name, "target_id": identity, "condition_guard": True})
                    if identity is not None and "documented_list_element_class" in spec:
                        role = f"{node.request_path}.condition_reference:{name}"
                        target = _resolve_identity({"kind": "id", "value": identity}, role=role,
                            read=read, identity_cache=identity_cache)
                        observed = _read_object_id_rows(target.object,
                            fields=(*IDENTITY_RETURN_FIELDS, "classId", "owner"), read=read)
                        if (len(observed) != 1 or not _same_identity(observed[0].get("id"), target.object)
                                or type(observed[0].get("classId")) is not int
                                or any(observed[0].get(key) != value for key, value in target.row.items())):
                            raise OperationContractError("INVALID_READBACK", "A retained slot prerequisite needs its exact complete target observation.")
                        roles[role] = ResolvedObject(identity=target.identity, object=target.object,
                            resolution=target.resolution, row=observed[0])
            spec["condition_metadata_guard"] = {"object_id": merge_target.object, "platform": platform,
                "fields": [info.as_dict() for info in property_info_by_name.values()],
                "override_applicability": [proof for proof in applicability.values() if proof is not None],
                "structural_applicability": list(structural_applicability.values())}
            if related:
                spec["related_conditions"] = related
        elif property_info_by_name:
            # Even an unconditional supplied field relies on this exact class
            # metadata. Reuse the existing per-phase default/condition guard.
            from .new_object_defaults import class_default_evidence, NewObjectDefaultError, planned_non_master_bus_proof
            try:
                structural_proof = None
                # Retain a structural snapshot when available. Its necessity
                # is determined by the exact versioned source dependencies.
                if any((is_master_bus_visibility_dependency(item) and item["value"] is False)
                       or (type_info.name in {"Bus", "AuxBus"} and item == {"type": "override", "action": "Enable",
                           "context": "Self", "property": "OverrideUserAuxSends"})
                       for info in property_info_by_name.values() for item in info.dependencies):
                    structural_proof = planned_non_master_bus_proof(version=version, node=node, info=type_info,
                        nodes=nodes, resolve_type=lambda name: _resolve_object_type(name, catalog=type_catalog),
                        root_parent=root_parent, root_collection=root_collection, read=read)
                evidence = class_default_evidence(
                    version=version,
                    structural_bus_proof=structural_proof,
                    infos=tuple(property_info_by_name.values()),
                    scope={"classId": type_info.class_id}, read_call=read,
                    supplied_values={descriptor.name: descriptor.value for descriptor in node.properties},
                    supplied_references={row["name"]: row.get("target_id", row.get("curve")) for row in spec["references"]},
                    planned_references={row["name"]: {"result_handle": row["target_result_handle"],
                        "target_request_path": row["target_request_path"]} for row in spec["references"] if "target_request_path" in row},
                    validate_scalar=_require_object_property_value,
                )
            except NewObjectDefaultError as exc:
                from .business_declarations import _dependent_new_object_workflow
                selected = next(iter(property_info_by_name.values()))
                workflow = _dependent_new_object_workflow(selected.name)
                if (selected.type or "").casefold() in {"reference", "objectreference"} or selected.restriction.get("type") == "reference":
                    workflow["configuration_operation"] = "object.setReference"
                raise OperationContractError(exc.error_code, str(exc),
                    details={"request_path": node.request_path, "new_object_workflow": workflow, **exc.details}) from exc
            spec["new_object_default_evidence"] = [evidence]
            for name, value in evidence["derived_properties"].items():
                node_derived_properties[name] = value
                spec["properties"].append({"name": name, "value": value,
                    "metadata_type": evidence["metadata"][name]["type"], "derived": True})
        if node.plugin is not None:
            if node.plugin.kind == "source":
                parent_spec = next((row for row in specs if row["request_path"] == node.parent_request_path), None)
                live_source_owner = (live_source_parent and root_parent is not None
                    and node.parent_request_path not in node_paths and node.collection == "children")
                if live_source_owner:
                    # Both ordinary and generated stages use the live owner
                    # proof. Staged provenance additionally authenticates the
                    # original Voice intent and its empty-child prerequisite.
                    validate_plugin_target(node.plugin, target_type=root_parent.row.get("type"), target_path=root_parent.row.get("path"))
                else:
                    if node.collection != "children" or parent_spec is None or parent_spec["canonical_type"] != "Sound":
                        raise OperationContractError("INVALID_SOURCE_TARGET", "Atomic Source construction requires a planned Sound/Voice parent; a live owner uses object.createPlugin.")
                    validate_plugin_target(node.plugin, target_type=parent_spec["canonical_type"])
                    if node.plugin.language is not None and not any(
                            prop["name"].casefold() == "isvoice" and prop["value"] is True for prop in parent_spec["properties"]):
                        raise OperationContractError("PLUGIN_LANGUAGE_UNAVAILABLE", "A localized Source requires a Boolean Voice owner intent.")
            elif node.plugin.placement == "shareset":
                if node.parent_request_path in node_paths or root_parent is None:
                    raise OperationContractError("INVALID_GRAPH_PLUGIN_PLACEMENT", "Independent graph ShareSets require an exact bound Effects Work Unit or Folder")
                validate_plugin_target(node.plugin, target_type=root_parent.row["type"], target_path=root_parent.row["path"])
                if root_parent.row["type"] == "Folder":
                    key = (_identity_key(root_parent.object), platform)
                    if key not in shareset_placements:
                        shareset_placements[key] = _observe_effect_shareset_placement(root_parent.object,
                            catalog=type_catalog, read=read, platform=platform)
                    spec["effect_shareset_placement"] = shareset_placements[key]
            else:
                parent_spec = next((row for row in specs if row["request_path"] == node.parent_request_path), None)
                if node.collection != "Effect" or parent_spec is None or not parent_spec.get("anonymous_list_member"):
                    raise OperationContractError("INVALID_GRAPH_PLUGIN_PLACEMENT", "Local graph Effects require source-proven anonymous slot ownership")
                spec["owned_reference"] = True
            metadata = [{**property_info_by_name[prop.name.casefold()].raw, "name": prop.name} for prop in node.plugin.fields]
            validated = validate_plugin_property_metadata(node.plugin, metadata)
            spec["graph_plugin_native"] = _materialize_plugin_object(node.plugin, validated)
            spec["structural_class_id"] = type_info.class_id
            if node.plugin.kind == "source":
                if merge_target is not None:
                    # Source scalar prerequisites were validated above against
                    # exact live property metadata. Keep them in the owned
                    # plugin materialization, outside the Boolean override seam.
                    spec['graph_plugin_native'].update({'@' + name: value for name, value in node_derived_properties.items()})
                    node_derived_properties.clear()
                spec["source_plugin"] = {"descriptor": node.plugin.as_dict(),
                    "property_validation": [item.as_dict() for item in validated]}
                if node.plugin.language is not None:
                    spec["source_language"] = {"requested": node.plugin.language, "role": "source-language",
                        "version": version}
        if node_derived_properties:
            derived_properties[node.request_path] = node_derived_properties
        specs.append(spec)
    structural_classes = {}
    for spec in specs:
        for evidence in spec.get("new_object_default_evidence", []):
            proofs = [rule["proof"] for rule in evidence.get("structural_visibility", [])]
            for rule in evidence.get("override_applicability", []):
                structural_classes[spec["request_path"]] = rule["class_id"]
                if rule["structural_proof"] is not None:
                    proofs.append(rule["structural_proof"])
            for proof in proofs:
                structural_classes[proof["request_path"]] = proof["class_id"]
                if "request_path" in proof["parent"]:
                    structural_classes[proof["parent"]["request_path"]] = proof["parent"]["class_id"]
    for spec in specs:
        if spec["request_path"] in structural_classes:
            spec["structural_class_id"] = structural_classes[spec["request_path"]]
    return specs


def _materialize_canonical_object_node(
    node: ObjectNodeDescriptor,
    *,
    canonical_types: Mapping[str, str],
    resolved_references: Mapping[str, Any],
    derived_properties: Mapping[str, Mapping[str, Any]],
    materialized_imports: Mapping[str, Mapping[str, Any]] | None = None,
    prepared_names: Mapping[str, str] | None = None,
    rtpc_updates: Mapping[str, Mapping[str, Any]] | None = None,
    rtpc_update_rows: list[dict[str, Any]] | None = None,
    plugin_materializations: Mapping[str, Mapping[str, Any]] | None = None,
    native_nodes: dict[str, dict[str, Any]] | None = None,
    constructor_names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    try:
        subtree_import_paths = {
            item.request_path
            for item in flatten_request_nodes((node,))
            if item.import_arg is not None
        }
        subtree_reference_paths = {
            reference.request_path
            for item in flatten_request_nodes((node,))
            for reference in item.references
        }
        import_bindings = {
            path: dict(value)
            for path, value in dict(materialized_imports or {}).items()
            if path in subtree_import_paths
        }
        payload = materialize_waapi_node(
            node,
            resolved_references={path: value for path, value in resolved_references.items() if path in subtree_reference_paths},
            materialized_imports=import_bindings,
        )
    except ObjectOperationContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc

    def apply(current: ObjectNodeDescriptor, row: dict[str, Any]) -> None:
        if native_nodes is not None:
            native_nodes[current.request_path] = row
        row["type"] = canonical_types[current.request_path]
        if row['type'] == 'Action':
            # The source-certified constructor owns this name. The canonical
            # request retains its nonempty task-local declaration label.
            row['name'] = ''

        if current.language is not None and current.import_arg is None and row["type"] == "Sound":
            # A no-media Voice language is a validated Gateway context, not a
            # native Sound field. 2025.1 rejects it here: "Language can only be
            # used for a Source." Explicit plugin language stays on its Source.
            row.pop("language", None)
        if current.plugin is not None:
            payload = (plugin_materializations or {}).get(current.request_path)
            if payload is None:
                raise OperationContractError("INVALID_PREVIEW", "Graph plugin materialization requires validated live metadata")
            row.update(payload)
        if prepared_names and current.request_path in prepared_names:
            row["name"] = prepared_names[current.request_path]
        if constructor_names and current.request_path in constructor_names:
            row["name"] = constructor_names[current.request_path]
        for property_name, value in derived_properties.get(current.request_path, {}).items():
            if (
                not isinstance(property_name, str)
                or _REFERENCE_ACTIVATION_FIELD_NAME.fullmatch(property_name) is None
                or not isinstance(value, bool)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Derived reference activation properties are malformed.",
                    details={"request_path": current.request_path},
                )
            key = f"@{property_name}"
            if key in row and row[key] is not value:
                raise OperationContractError(
                    "REFERENCE_DEPENDENCY_CONFLICT",
                    "A derived reference activation conflicts with an explicit property.",
                    details={
                        "request_path": current.request_path,
                        "property": property_name,
                        "value": row[key],
                    },
                )
            row[key] = value
        if current.request_path in (rtpc_updates or {}):
            if rtpc_update_rows is None:
                raise OperationContractError("INVALID_PREVIEW", "RTPC updates require the same native batch collector.")
            spec = rtpc_updates[current.request_path]
            rtpc_update_rows.append({"object": spec["preexisting_id"], "@Curve": row["@Curve"],
                **({"notes": row["notes"]} if "notes" in row else {}),
                **{"@" + name: value for name, value in derived_properties.get(current.request_path, {}).items()}})
        ordinary = [child for child in current.children if child.collection == "children"]
        for child, child_row in zip(ordinary, row.get("children", []), strict=True):
            apply(child, child_row)
        for child in current.children:
            if child.collection in {"Effect", "ControlInput"}:
                apply(child, row["@" + child.collection])
        for descriptor in current.lists:
            for child, child_row in zip(descriptor.objects, row.get("@" + descriptor.name, []), strict=True):
                apply(child, child_row)
            key = "@" + descriptor.name
            row[key] = [child_row for child, child_row in zip(descriptor.objects, row[key], strict=True)
                if child.request_path not in (rtpc_updates or {})]
            if not row[key] and descriptor.objects and all(child.request_path in (rtpc_updates or {}) for child in descriptor.objects):
                del row[key]

    apply(node, payload)
    return payload


def _object_spec_row_matches(row: Mapping[str, Any], spec: Mapping[str, Any], object_id: str) -> bool:
    return (_same_identity(row.get("id"), object_id)
        and _object_type_matches(row.get("type"), spec, actual_class_id=row.get("classId")))


def _child_path(parent_path: Any, name: Any, *, field: str) -> str:
    if not isinstance(parent_path, str) or not parent_path.startswith("\\"):
        raise OperationContractError("INVALID_READBACK", f"{field} must be an absolute Wwise object path.")
    if not isinstance(name, str) or not name:
        raise OperationContractError("INVALID_ARGUMENT", "Object node name must be non-empty.")
    return parent_path.rstrip("\\") + "\\" + name


def _request_node_expected_path(
    base_parent_path: Any,
    spec: Mapping[str, Any],
    all_specs: Sequence[Mapping[str, Any]],
    *,
    root_request_path: str | None = None,
) -> str:
    # ``root_request_path`` binds object.set child roots to a synthetic
    # bind child roots to a synthetic existing-target request path.
    by_path = {row.get("request_path"): row for row in all_specs}
    names: list[str] = [str(spec.get("requested_name"))]
    parent_request = spec.get("parent_request_path")
    while parent_request is not None and parent_request in by_path:
        parent = by_path[parent_request]
        names.append(str(parent.get("requested_name")))
        parent_request = parent.get("parent_request_path")
    if parent_request is not None and root_request_path is not None and parent_request != root_request_path:
        raise OperationContractError("INVALID_PREVIEW", "Object node request topology has an unknown parent path.")
    if not isinstance(base_parent_path, str):
        raise OperationContractError("INVALID_READBACK", "Object parent path must be a string.")
    return base_parent_path.rstrip("\\") + "\\" + "\\".join(reversed(names))


def _object_spec_return_fields(spec: Mapping[str, Any]) -> list[str]:
    from .constructor_inputs import local_reference_field
    return _dedupe_fields(
        [
            *IDENTITY_RETURN_FIELDS,
            "classId",
            *(["IsVoice"] if "source_owner" in spec else []),
            *(
                ("owner",)
                if spec.get("collection") not in {None, "children"}
                else ()
            ),
            *(row.get("name") for row in spec.get("properties", []) if isinstance(row, Mapping)),
            *(local_reference_field(spec, row.get("name")) for row in spec.get("references", []) if isinstance(row, Mapping)),
            *(local_reference_field(spec, requirement["name"]) for evidence in spec.get("new_object_default_evidence", [])
              for requirement in evidence["requirements"]),
            *(plugin_verification_fields(normalize_plugin_creation(spec["source_plugin"]["descriptor"]))
              if "source_plugin" in spec else ()),
            *(
                OBJECT_SET_IMPORT_READBACK_FIELDS
                if isinstance(spec.get("import"), Mapping)
                or (isinstance(spec.get("requested_language"), str) and "construction_language" not in spec)
                else ("activeSource",) if "construction_language" in spec else ()
            ),
        ]
    )


def _require_object_create_writable_parent(
    parent: ResolvedObject,
    *,
    version: str,
    child_types: Sequence[str],
) -> None:
    row = parent.row
    path = row.get("path")
    object_type = row.get("type")
    if (
        object_type == "Project"
        or path in {"\\", ""}
        or (isinstance(path, str) and path.count("\\") <= 1
            and not (object_type == "WorkUnit" and tuple(child_types) == ("WorkUnit",)))
    ):
        raise OperationContractError(
            "PROTECTED_CREATE_PARENT",
            "Project and management roots cannot be object.create parents through the closed interface.",
            details={"parent": parent.as_dict()},
        )
    if not isinstance(path, str) or not path.startswith("\\"):
        raise OperationContractError(
            "INVALID_READBACK",
            "object.create parent must expose an absolute live Wwise path.",
            details={"parent": parent.as_dict()},
        )
    _require_specialized_object_child_types(
        version=version,
        parent_type=object_type,
        child_types=child_types,
        details={"parent": parent.as_dict(), "version": version},
    )


def _require_specialized_object_tree_relationships(
    nodes: Sequence[ObjectNodeDescriptor],
    *,
    version: str,
) -> None:
    for node in nodes:
        source_children = [child for child in node.children if child.collection == "children"
            and child.plugin is not None and child.plugin.kind == "source"]
        if source_children and node.type != "Sound":
            raise OperationContractError("INVALID_SOURCE_TARGET", "Source plugin construction requires a Sound/Voice parent.",
                details={"request_path": node.request_path})
        ordinary_children = [child for child in node.children if child.collection == "children" and child not in source_children]
        if not ordinary_children:
            continue
        _require_specialized_object_child_types(
            version=version,
            parent_type=node.type,
            child_types=tuple(child.type for child in ordinary_children),
            details={"request_path": node.request_path},
        )


def _require_specialized_object_child_types(
    *,
    version: str,
    parent_type: Any,
    child_types: Sequence[str],
    details: Mapping[str, Any],
) -> None:
    capability = object_child_capability(
        version=version,
        parent_type=parent_type,
        child_types=child_types,
    )
    if not capability.writable_parent:
        raise OperationContractError(
            "INVALID_CREATE_PARENT_TYPE",
            "object.create parent is not one of the reviewed writable object types.",
            details={
                **dict(details),
                "actual_type": parent_type,
                "allowed_types": list(capability.allowed_parent_types),
                "version": version,
            },
        )
    if not capability.invalid_child_types:
        return
    if capability.allowed_child_types:
        raise OperationContractError(
            "INVALID_CREATE_CHILD_TYPE_FOR_PARENT",
            f"{parent_type} accepts only its reviewed Game Sync child type.",
            details={
                **dict(details),
                "parent_type": parent_type,
                "invalid_child_types": list(capability.invalid_child_types),
                "allowed_child_types": list(capability.allowed_child_types),
            },
        )
    child_type = capability.invalid_child_types[0]
    raise OperationContractError(
        "INVALID_CREATE_PARENT_TYPE_FOR_CHILD",
        f"{child_type} can be created only under its reviewed Game Sync group type.",
        details={
            **dict(details),
            "actual_parent_type": parent_type,
            "child_type": child_type,
            "allowed_parent_types": list(
                capability.required_parent_types_for(child_type)
            ),
        },
    )


def _require_object_list_owner(owner: ResolvedObject) -> None:
    row = owner.row
    path = row.get("path")
    object_type = row.get("type")
    if (
        object_type == "Project"
        or path in {"\\", ""}
        or not isinstance(path, str)
        or not path.startswith("\\")
        or path.count("\\") <= 1
    ):
        raise OperationContractError(
            "PROTECTED_LIST_OWNER",
            "Project and management roots cannot own object-list mutations through the closed interface.",
            details={"owner": owner.as_dict()},
        )
