"""Revalidate independent Effect ancestry and exact ShareSet placement."""

from __future__ import annotations

from typing import Mapping

from .operation_contracts import OperationContractError
from .operation_field_values import _native_snapshot_equal, _reference_value_is_null
from .operation_identity import IDENTITY_RETURN_FIELDS
from .operation_object import DEFAULT_MAX_DEPTH
from .operation_object_reads import (
    _read_object_id_rows,
    _read_object_type_catalog,
    _valid_object_id,
    OBJECT_LIST_SNAPSHOT_FIELDS,
)
from .operation_readbacks import (
    identity_key as _identity_key,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)


def _observe_effect_shareset_placement(object_id, *, catalog, read, platform):
    """Fresh bounded owning closure, shared by Effect creation and references.

    All five pinned SampleProject Effects/Factory Effects.wwu files place
    independent Effects below Folder nodes. Fresh exact classes and GUID parent
    edges must close at the actual Effects WorkUnit; a path alone is insufficient.
    """
    fields = [*OBJECT_LIST_SNAPSHOT_FIELDS, "classId"]
    rows, classes, seen = [], {}, set()
    for _ in range(DEFAULT_MAX_DEPTH + 1):
        if not _valid_object_id(object_id) or _identity_key(object_id) in seen:
            raise OperationContractError("INVALID_READBACK", "Effect ShareSet ancestry needs unique exact GUIDs")
        seen.add(_identity_key(object_id))
        actual = _read_object_id_rows(object_id, fields=fields, read=read, platform=platform)
        if len(actual) != 1 or not _same_identity(actual[0].get("id"), object_id):
            raise OperationContractError("INVALID_READBACK", "Effect ShareSet parent must resolve once by its actual GUID")
        row = actual[0]
        matches = [item for item in catalog if type(row.get("classId")) is int
            and item.class_id == row["classId"] and item.name in {"WorkUnit", "Folder"}]
        if len(matches) != 1 or row.get("type") != matches[0].name:
            raise OperationContractError("INVALID_SHARESET_TARGET", "Effect ShareSet ancestors require matching actual type and fresh exact Folder or WorkUnit class")
        if "owner" in row and not _reference_value_is_null(row["owner"]):
            raise OperationContractError("INVALID_SHARESET_TARGET", "Independent ShareSet placement cannot have an owner")
        if not isinstance(row.get("path"), str) or not row["path"].startswith("\\Effects\\"):
            raise OperationContractError("INVALID_SHARESET_TARGET", "Effect ShareSet ancestry must remain in the actual Effects hierarchy")
        rows.append(row)
        classes[matches[0].class_id] = matches[0].as_dict()
        if matches[0].name == "WorkUnit":
            return {"rows": rows, "classes": [classes[key] for key in sorted(classes)], "platform": platform}
        object_id = _reference_identity(row.get("parent"))
    raise OperationContractError("INVALID_SHARESET_TARGET", "Effect ShareSet ancestry exceeds the graph depth bound")


def _observe_independent_effect_ancestry(effect, *, catalog, read, platform):
    """Bind an existing independent Effect using the same owning placement closure."""
    if len([row for row in catalog if type(effect.get("classId")) is int
            and row.class_id == effect["classId"] and row.type == "Effect"]) != 1:
        raise OperationContractError("INVALID_REFERENCE_TARGET", "Selected Effect needs one fresh exact plugin class")
    if "owner" in effect and not _reference_value_is_null(effect["owner"]):
        if _valid_object_id(_reference_identity(effect["owner"])):
            raise OperationContractError("LOCAL_EFFECT_REUSE_UNRESOLVED", "Existing owner-local Effect reuse is not proved by ShareSet construction authority; its actual owner cannot be silently replaced")
        raise OperationContractError("INVALID_READBACK", "Independent Effect has malformed ownership")
    placement = _observe_effect_shareset_placement(_reference_identity(effect.get("parent")),
        catalog=catalog, read=read, platform=platform)
    if any(_same_identity(row["id"], effect["id"]) for row in placement["rows"]):
        raise OperationContractError("INVALID_READBACK", "Independent Effect ancestry cannot contain the Effect itself")
    return [effect, *placement["rows"]]


def _effect_shareset_placement_assertions(pre_state, *, read, after_write=False):
    """Reobserve only sealed Folder construction placements within this phase."""
    if not isinstance(pre_state, Mapping):
        return []
    nodes = pre_state.get("object_set_nodes", [])
    placements = [node["effect_shareset_placement"] for node in nodes if "effect_shareset_placement" in node]
    plugin_guard = pre_state.get("plugin_creation_guard")
    plugin = plugin_guard.get("snapshot", {}) if isinstance(plugin_guard, Mapping) else {}
    # Standalone preparation already replays its complete placement snapshot in
    # the existing plugin guard before execution; avoid observing it twice.
    if after_write and "effect_shareset_placement" in plugin:
        placements.append(plugin["effect_shareset_placement"])
    if not placements:
        return []
    catalog, cache, assertions = _read_object_type_catalog(read), {}, []
    from .object_graph_paths import expected_snapshot
    renamed = {}
    def read_renamed(object_id):
        if object_id not in renamed:
            rows = _read_object_id_rows(object_id, fields=IDENTITY_RETURN_FIELDS, read=read)
            if len(rows) != 1 or not _same_identity(rows[0].get("id"), object_id):
                raise OperationContractError("INVALID_READBACK", "Renamed ShareSet ancestor must resolve by exact GUID")
            renamed[object_id] = rows[0]
        return renamed[object_id]
    for expected in placements:
        object_id = expected["rows"][0]["id"]
        key = (_identity_key(object_id), expected["platform"])
        if key not in cache:
            cache[key] = _observe_effect_shareset_placement(object_id, catalog=catalog, read=read, platform=expected["platform"])
        actual = cache[key]
        expected_rows = ([expected_snapshot(row, edits=nodes, read_row=read_renamed) for row in expected["rows"]]
            if after_write else expected["rows"])
        assertions.append({"name": "Effect ShareSet Folder ancestry and class proof preserved" if after_write else "Effect ShareSet Folder ancestry and class proof unchanged",
            "passed": actual["classes"] == expected["classes"] and _native_snapshot_equal(actual["rows"], expected_rows),
            "evidence": {"expected": {**expected, "rows": expected_rows}, "actual": actual}})
    return assertions
