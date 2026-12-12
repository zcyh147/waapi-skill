"""Rename and notes edits with same-object verification and retained Inner scope."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable, Mapping, TypeVar

from .builders.identity import ResolvedObject
from .builders.properties import PropertyReferenceBuilder
from .object_capabilities import object_identity_semantics
from .operation_contracts import (
    object_contract as _object_contract,
    OperationContractError,
    OperationRequest,
    ReadCall,
    selection_guidance as _selection_guidance,
)
from .operation_identity import _resolve_identity, IDENTITY_ARGUMENT_SCHEMA, IDENTITY_RETURN_FIELDS
from .operation_object_reads import _bounded_multi_identity_read, _PLUGIN_GUID
from .operation_readbacks import (
    identity_key as _identity_key,
    parent_value as _parent_value,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "object.setName": spec(
            "object.setName",
            "ak.wwise.core.object.setName",
            "property-reference",
            "Rename one live-resolved object and verify its actual name on the same GUID.",
            ("object", "value"),
            argument_contract=_object_contract(
                ("object", "value"),
                {"object": IDENTITY_ARGUMENT_SCHEMA, "value": {"type": "string", "minLength": 1}},
            ),
            identity_arguments=("object",),
            constraints=(
                "object types with source-proven non-mutable derived or embedded-value names fail before preview instead of dispatching setName",
                "exact 2025 PlaylistSlot and MetadataSlot attempts retain class, owner, ordered List, references and display path; native acknowledgment alone never verifies a rename",
                "2025.1 PlaylistSlot class 5636096 renaming is blocked before Preview from representative Console 2025.1.7.9143 native rejection; other hosts/builds are unobserved; other classes retain their contracts",
            ),
            selection_guidance=_selection_guidance(
                use_when=("Exactly one existing object receives only a rename.",),
                avoid_when=("The rename is one part of a multi-field or multi-object atomic change.",),
                preferred_over=(("object.set", "the request is only one isolated rename"),),
                choose_instead=(("object.set", "several changes must remain in one batch"),),
            ),
        ),
        "object.setNotes": spec(
            "object.setNotes",
            "ak.wwise.core.object.setNotes",
            "property-reference",
            "Set notes on one live-resolved object and verify exact text.",
            ("object", "value"),
            argument_contract=_object_contract(
                ("object", "value"),
                {"object": IDENTITY_ARGUMENT_SCHEMA, "value": {"type": "string"}},
            ),
            identity_arguments=("object",),
            selection_guidance=_selection_guidance(
                use_when=("Exactly one existing object receives only a notes change.",),
                avoid_when=("The notes edit is one part of a multi-field or multi-object atomic change.",),
                preferred_over=(("object.set", "the request is only one isolated notes edit"),),
                choose_instead=(("object.set", "several changes must remain in one batch"),),
            ),
        ),
    }


def _observe_inner_name_scope(version, object_id, *, read):
    """Bind the two exact 2025 Inner classes without inferring name support.

    setName's generic native contract owns the attempt. Its empty result never
    establishes an effect; the selected name and complete retained scope do.
    """
    if version != "2025.1":
        return None
    fields = [*IDENTITY_RETURN_FIELDS, "classId", "owner"]
    batch = _bounded_multi_identity_read([object_id], fields=fields, read=read, context="Inner rename target")
    if not batch["exact"]:
        raise OperationContractError("INVALID_READBACK", "Inner rename requires its exact selected GUID once.")
    selected = batch["result"]["return"][0]
    profiles = {5636096: ("Playlist", "PlaylistObject"), 5570560: ("Metadata", "@Metadata")}
    if selected.get("type") != "PluginInnerObject" or type(selected.get("classId")) is not int or selected["classId"] not in profiles:
        if selected.get("name") == "":
            raise OperationContractError("INVALID_READBACK", "Unnamed Inner rename requires its exact supported class.")
        return None
    from .object_lifecycle_business_contracts import object_name_native_limitations
    for limitation in object_name_native_limitations(version):
        if selected["classId"] == limitation["class_id"]:
            raise OperationContractError(
                "PLAYLIST_SLOT_RENAME_NATIVE_BOUNDARY",
                "PlaylistSlot intrinsic-name changes are blocked in this version lane: representative Console 2025.1.7.9143 returned 'Can't rename this object.'; other hosts and builds remain unobserved. Leave the name unchanged; do not retry or substitute another mutation API. Existing notes, reference and List outcomes retain their own contracts.",
                details={"operation": "object.setName", "object_id": object_id, "native_boundary": limitation},
            )
    from .documented_list_fields import resolve_live_list_evidence, observe_list_binding, owned_inner_identity
    collection, reference = profiles[selected["classId"]]
    owner_id = _reference_identity(selected.get("owner"))
    if not isinstance(owner_id, str) or not _PLUGIN_GUID.fullmatch(owner_id):
        raise OperationContractError("INVALID_READBACK", "Inner rename requires an exact owner GUID.")
    try:
        evidence = resolve_live_list_evidence(version, owner_id, collection, read=read)
        if owned_inner_identity(evidence, selected["classId"]) is None:
            raise ValueError("Inner rename owner/List does not match its pinned exact class")
        guard = observe_list_binding(evidence, read=read)
        members = [row for row in guard["members"] if _same_identity(row["id"], object_id)]
        if len(members) != 1 or members[0] != selected:
            raise ValueError("Inner rename selected GUID differs from its complete owner List")
        refs = _bounded_multi_identity_read([row["id"] for row in guard["members"]], fields=("id", reference),
            read=read, context="Inner rename retained references")
        if not refs["exact"]:
            raise ValueError("Inner rename needs every member reference once")
        targets = []
        for member in guard["members"]:
            row, = refs["rows_by_key"][_identity_key(member["id"])]
            value = row.get(reference)
            # R89 source-certified local Metadata singleton. Keep raw evidence.
            if reference == "@Metadata" and isinstance(value, list) and len(value) == 1:
                value = value[0]
            target_id = _reference_identity(value)
            if not isinstance(target_id, str) or not _PLUGIN_GUID.fullmatch(target_id):
                raise ValueError("Inner rename needs each required reference's exact GUID")
            targets.append(target_id)
        retained = _bounded_multi_identity_read([owner_id, *targets], fields=fields, read=read,
            context="Inner rename retained owner and targets")
        if not retained["exact"]:
            raise ValueError("Inner rename needs its exact owner and targets once")
        return {"version": version, "object_id": object_id, "list_guard": guard,
            "references": [refs["rows_by_key"][_identity_key(row["id"])][0] for row in guard["members"]],
            "retained_objects": [retained["rows_by_key"][_identity_key(identity)][0]
                for identity in retained["args"]["from"]["id"]]}
    except (ValueError, TypeError, KeyError) as exc:
        raise OperationContractError("INVALID_READBACK", str(exc)) from exc


def _inner_name_scope_assertion(proof, *, read, after_write):
    before = proof["before"]
    expected = deepcopy(before)
    if after_write:
        for row in expected["list_guard"]["members"]:
            if _same_identity(row["id"], before["object_id"]):
                row["name"] = proof["expected_name"]
    try:
        actual = _observe_inner_name_scope(before["version"], before["object_id"], read=read)
        passed = actual == expected
    except (OperationContractError, ValueError, TypeError, KeyError) as exc:
        actual, passed = {"error": str(exc)}, False
    return {"name": "Inner rename exact class, owner, ordered peers, display path and references remain bound",
        "passed": passed, "evidence": {"expected": expected, "actual": actual}}


def _reject_non_intrinsic_object_name_operation(
    target: ResolvedObject,
    *,
    operation: str,
    version: str,
) -> None:
    """Fail when rename or collision proof needs a mutable intrinsic name."""

    object_type = target.row.get("type")
    from .object_capabilities import display_identity_requires_name_boundary
    if display_identity_requires_name_boundary(version=version, object_type=object_type,
            name=target.row.get("name"), path=target.row.get("path")):
        raise OperationContractError("DISPLAY_IDENTITY_NAME_BOUNDARY",
            f"{operation} requires name/topology authority not established by exact display-identity admission.")
    semantics = (
        object_identity_semantics(object_type)
        if isinstance(object_type, str)
        else None
    )
    if semantics is not None and not semantics.mutable_intrinsic_name:
        raise OperationContractError(
            "DERIVED_OBJECT_NAME_BOUNDARY",
            f"{operation} cannot target {object_type} because that Wwise object type has no mutable intrinsic name.",
            details={
                "operation": operation,
                "object_id": target.object,
                "object_type": object_type,
                "name_mode": semantics.name_mode,
                "display_identity_source": semantics.display_identity_source,
                "path": target.row.get("path"),
            },
        )


def prepare(request: OperationRequest, *, arguments: Mapping[str, Any], read: ReadCall):
    roles: dict[str, ResolvedObject] = {}
    metadata: dict[str, Any] = {}
    target = _resolve_identity(arguments["object"], role="object", read=read)
    roles["object"] = target
    value = arguments["value"]
    if not isinstance(value, str) or (request.operation == "object.setName" and not value.strip()):
        raise OperationContractError("INVALID_ARGUMENT", "value must be a non-empty string for setName and a string for setNotes.")
    if request.operation == "object.setName":
        _reject_non_intrinsic_object_name_operation(
            target,
            operation=request.operation,
            version=request.version,
        )
        if target.row.get("name") == value:
            raise OperationContractError("NO_OP", "setName value already matches the live object name.")
        preview = PropertyReferenceBuilder(version=request.version).set_name(object=target, value=value)
        verification = {
            "kind": "same-guid-renamed",
            "object_id": target.object,
            "expected_name": value,
            "old_path": target.row.get("path"),
            "old_parent": _parent_value(target.row.get("parent")),
        }
        inner_scope = (_observe_inner_name_scope(request.version, target.object, read=read)
            if target.row.get("type") == "PluginInnerObject" else None)
        if inner_scope is not None:
            selected = next(row for row in inner_scope["list_guard"]["members"] if _same_identity(row["id"], target.object))
            if any(selected.get(field) != target.row.get(field) for field in IDENTITY_RETURN_FIELDS):
                raise OperationContractError("INVALID_READBACK", "Inner rename target changed during preparation.")
            metadata["inner_name_scope"] = {"before": inner_scope, "expected_name": value}
            verification["inner_name_scope"] = True
    else:
        preview = PropertyReferenceBuilder(version=request.version).set_notes(object=target, value=value)
        verification = {"kind": "same-guid-notes", "object_id": target.object, "expected_notes": value}
    cleanup = {"kind": "restore-pre-state", "snapshot": dict(target.row)}
    return preview, roles, metadata, verification, cleanup


def verify_name(*, plan, pre_state, check, read_object):
    object_id = plan.get("object_id")
    if plan.get("inner_name_scope") is True:
        inner_scope = (pre_state or {}).get("inner_name_scope")
        check("Inner rename retains its sealed exact target and requested name scope",
            isinstance(inner_scope, Mapping) and isinstance(inner_scope.get("before"), Mapping)
            and inner_scope["before"].get("version") == "2025.1"
            and _same_identity(inner_scope["before"].get("object_id"), object_id)
            and inner_scope.get("expected_name") == plan.get("expected_name"), inner_scope)
    rows = read_object(object_id=object_id, fields=("id", "name", "type", "path", "parent"))
    check("renamed GUID resolves exactly once", len(rows) == 1, rows)
    if len(rows) == 1:
        row = rows[0]
        check("renamed object keeps GUID", _same_identity(row.get("id"), object_id), row.get("id"))
        check("new name matches", row.get("name") == plan.get("expected_name"), row.get("name"))
        path = row.get("path")
        if plan.get("inner_name_scope") is not True:
            check("new path ends with name", isinstance(path, str) and path.rstrip("\\").endswith("\\" + str(plan.get("expected_name"))), path)
        check(
            "parent is unchanged",
            _same_identity(_parent_value(row.get("parent")), plan.get("old_parent")),
            {"actual": _parent_value(row.get("parent")), "expected": plan.get("old_parent")},
        )
    old_path = plan.get("old_path")
    if plan.get("inner_name_scope") is not True and isinstance(old_path, str) and old_path:
        old_rows = read_object(path=old_path, fields=("id", "path"))
        check("old path no longer resolves to GUID", not any(_same_identity(row.get("id"), object_id) for row in old_rows), old_rows)


def verify_notes(*, plan, check, read_object):
    rows = read_object(object_id=plan.get("object_id"), fields=("id", "notes", "path", "type"))
    check("notes target resolves exactly once", len(rows) == 1, rows)
    if len(rows) == 1:
        check("notes target keeps GUID", _same_identity(rows[0].get("id"), plan.get("object_id")), rows[0].get("id"))
        check("notes match exactly", rows[0].get("notes") == plan.get("expected_notes"), rows[0].get("notes"))
