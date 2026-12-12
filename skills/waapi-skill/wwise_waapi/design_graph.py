"""Bounded business effects for proposed object graphs and batches."""

from __future__ import annotations

from collections import Counter
from math import isfinite

from .canonical import canonical_json_bytes
from .operation_graph_guard import WORK_UNIT_WARNING, saved_constructor_boundaries


GRAPH_OPERATIONS = {
    "object.create": "object-create-graph",
    "object.set": "object-set-batch",
    # An RTPC with a new, owned ControlInput is prepared as an object.set batch.
    "object.setRTPC": "object-set-batch",
}
MAX_ROWS = 8
MAX_TEXT = 512
_MAX_GRAPH_BYTES = 16 * 1024
_NODE_FIELDS = {
    "canonical_type", "requested_name", "original_name", "target_id", "preexisting_id",
    "existing_target", "platform", "collection", "on_name_conflict", "list_mode", "requested_language",
}


def scalar(value: object) -> bool:
    return (type(value) in (bool, int) or type(value) is float and isfinite(value)
            or isinstance(value, str) and len(value) <= MAX_TEXT)


def _reference(field, indices):
    name = field["name"]
    if "target_request_path" in field:
        return {"name": name, "target_index": indices.get(field["target_request_path"])}
    if "target_results" in field:
        return {"name": name, "target_indices": [
            indices.get(row["request_path"]) for row in field["target_results"]
        ]}
    if "target_id" in field:
        # For append, the supplied targets alone are not the resulting roster.
        return {"name": name, "target_id": field.get("expected_roster", field["target_id"])}
    return None


def _index(value, count):
    return type(value) is int and 0 <= value < count


def _identity(value):
    return type(value) is int or isinstance(value, str) and 0 < len(value) <= MAX_TEXT


def _valid_reference(row, count: int) -> bool:
    if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not scalar(row["name"]):
        return False
    if set(row) == {"name", "target_id"}:
        target = row["target_id"]
        return (target is None or _identity(target) or isinstance(target, list)
                and len(target) <= MAX_ROWS and all(_identity(item) for item in target))
    if set(row) == {"name", "target_index"}:
        return _index(row["target_index"], count)
    return (set(row) == {"name", "target_indices"} and isinstance(row["target_indices"], list)
            and len(row["target_indices"]) <= MAX_ROWS
            and all(_index(item, count) for item in row["target_indices"]))


def _valid_property(row) -> bool:
    # A media library's Path is a host directory, unlike an object's Wwise hierarchy path.
    return (isinstance(row, dict) and set(row) in ({"name", "value"}, {"name", "value", "derived"})
            and isinstance(row["name"], str) and scalar(row["name"]) and scalar(row["value"])
            and row["name"].casefold() != "path" and row.get("derived", True) is True)


def _node(source: dict, indices: dict[str, int], list_counts: Counter, limitations: set[str]) -> dict:
    node = {key: value for key, value in source.items()
            if key in _NODE_FIELDS and value is not None and scalar(value)}
    if any(source.get(key) is not None and key not in node for key in _NODE_FIELDS):
        limitations.add("Long object details are omitted.")
    parent = source.get("parent_request_path")
    if parent is not None:
        if parent in indices:
            node["parent_index"] = indices[parent]
        else:
            limitations.add("Some parent objects are outside this summary.")
    if source.get("notes_supplied"):
        if source.get("preexisting_id") is not None and not source.get("existing_target"):
            limitations.add("Merged objects keep their existing notes.")
        elif scalar(source.get("requested_notes")):
            node["requested_notes"] = source["requested_notes"]
        else:
            limitations.add("Long notes are omitted.")
    properties = []
    for field in source.get("properties", ()):
        if field.get("already_satisfied"):
            continue
        row = {"name": field["name"], "value": field["value"]}
        if field.get("derived"):
            row["derived"] = True
        if _valid_property(row) and len(properties) < MAX_ROWS:
            properties.append(row)
        else:
            limitations.add("Some property values are outside this summary.")
    references = []
    for field in source.get("references", ()):
        if field.get("condition_guard"):
            continue
        row = _reference(field, indices)
        if _valid_reference(row, len(indices)) and len(references) < MAX_ROWS:
            references.append(row)
        else:
            limitations.add("Some references or curves are outside this summary.")
    if properties:
        node["properties"] = properties
    if references:
        node["references"] = references
    replacement = source.get("owned_control_input_replacement")
    if replacement:
        node["old_control_input"] = replacement["old_control_input"]
        node["old_input_disposition"] = replacement["old_input_disposition"]
    if snapshots := source.get("list_snapshots"):
        node["lists"] = [
            {"name": name, "requested_count": list_counts[source["request_path"], name]}
            for item in snapshots[:MAX_ROWS] if scalar(name := item["list"])
        ]
        if len(snapshots) != len(node["lists"]):
            limitations.add("Some affected lists are outside this summary.")
    if source.get("import") or source.get("import_requested"):
        limitations.add("Import paths and media are omitted.")
    if rtpc := source.get("rtpc_binding"):
        for key in ("property", "mode"):
            if scalar(rtpc.get(key)):
                node[f"rtpc_{key}"] = rtpc[key]
        limitations.add("RTPC curve details are omitted.")
    if source.get("graph_plugin_native") or source.get("source_plugin"):
        limitations.add("Plug-in construction details are omitted.")
    return node


def graph_effects(plan: dict, before: dict, limitations: set[str]) -> dict:
    sources = plan["nodes"]
    summary = {"node_count": len(sources)}
    if any(boundary["workunit_effects"] for boundary in saved_constructor_boundaries(before)):
        limitations.add(WORK_UNIT_WARNING)
    if before.get("control_surface_constructors"):
        limitations.add("Hardware assignment and operation cannot be verified by this preview.")
    # Count the full request first. An empty replaceAll clears its list, whereas
    # a nonempty list may just have all its members outside the visible prefix.
    list_counts = Counter(
        (row.get("parent_request_path"), row.get("collection"))
        for row in sources if not row.get("owned_reference")
    )
    for key, label in (("replaced_subtree_rows", "replaced_object_count"),
                       ("replaced_list_subtree_rows", "replaced_list_object_count")):
        if plan.get(key):
            summary[label] = len(plan[key])
    if plan.get("on_name_conflict") == "rename" or any(
        row.get("on_name_conflict") == "rename" for row in sources
    ):
        limitations.add("Wwise may choose a different name for a new object on conflict.")
    # Rebuild against the visible prefix, so forward references never point at an omitted node.
    size = min(len(sources), MAX_ROWS)
    while True:
        visible = sources[:size]
        indices = {row["request_path"]: index for index, row in enumerate(visible)}
        nodes = [_node(row, indices, list_counts, limitations) for row in visible]
        if len(canonical_json_bytes(nodes)) <= _MAX_GRAPH_BYTES:
            break
        size -= 1
    if not size and sources:
        # Preserve the primary target even if a single node has very large field values.
        first = sources[0]
        nodes = [{key: first[key] for key in ("target_id", "canonical_type", "requested_name")
                  if scalar(first.get(key))}]
        limitations.add("Only the first object's identity fits. Its field details are omitted.")
    if len(nodes) < len(sources):
        limitations.add("Only the first objects that fit are shown. See node_count for the total.")
    return {**summary, "nodes": nodes}


def valid_graph(summary: dict) -> bool:
    """Validate the stored public shape without accepting an embedded preparation plan."""
    nodes = summary.get("nodes")
    if not (isinstance(nodes, list) and type(summary.get("node_count")) is int
            and len(nodes) <= min(MAX_ROWS, summary["node_count"])
            and len(canonical_json_bytes(nodes)) <= _MAX_GRAPH_BYTES):
        return False
    for key in ("replaced_object_count", "replaced_list_object_count"):
        if key in summary and (type(summary[key]) is not int or summary[key] < 0):
            return False
    for index, node in enumerate(nodes):
        if not isinstance(node, dict) or (("old_control_input" in node) != ("old_input_disposition" in node)):
            return False
        for key, value in node.items():
            if key in _NODE_FIELDS or key in {"requested_notes", "rtpc_property", "rtpc_mode"}:
                valid = scalar(value)
            elif key == "parent_index":
                valid = _index(value, len(nodes)) and value != index
            elif key == "old_control_input":
                valid = _identity(value)
            elif key == "old_input_disposition":
                valid = value in ("remove_previous_owned_ControlInput", "preserve_previous_shared_ControlInput")
            elif key in {"properties", "references", "lists"}:
                if not isinstance(value, list) or len(value) > MAX_ROWS:
                    return False
                if key == "properties":
                    valid = all(_valid_property(item) for item in value)
                elif key == "references":
                    valid = all(_valid_reference(item, len(nodes)) for item in value)
                else:
                    valid = all(
                        isinstance(item, dict) and set(item) == {"name", "requested_count"}
                        and isinstance(item["name"], str) and scalar(item["name"])
                        and type(item["requested_count"]) is int
                        and 0 <= item["requested_count"] <= summary["node_count"]
                        for item in value
                    )
            else:
                return False
            if not valid:
                return False
    return True
