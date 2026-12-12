"""Revalidate sealed import media, languages, associations and target scope before writing."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path
from typing import Any, Mapping

from . import operation_switch_assignment as switch_assignment
from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .builders.switchcontainer import GET_ASSIGNMENTS_URI as SWITCHCONTAINER_GET_ASSIGNMENTS_URI
from .operation_contracts import OperationContractError, ReadCall
from .operation_field_metadata import _non_empty_string, _read_property_info
from .operation_field_values import _native_snapshot_equal
from .operation_identity import IDENTITY_RETURN_FIELDS
from .operation_import import (
    ImportContractError,
    verify_regular_file_proof as verify_import_file_proof,
)
from .operation_import_associations import (
    _read_import_dialogue_referrers,
    _require_import_dialogue_existing_event_mode,
)
from .operation_import_originals import (
    _import_originals_root_from_context,
    _localized_import_read_language,
    _read_import_originals_context,
)
from .operation_import_sources import (
    _existing_sfx_source_snapshot,
    _is_tab_audio_file_source_target,
    _localized_source_snapshot,
    _require_unique_import_source_wire_path,
)
from .operation_languages import _read_import_language_inventory
from .operation_object_reads import (
    _import_object_get_options,
    _read_object_id_rows,
    _read_object_path_rows,
    _valid_object_id,
)
from .operation_readbacks import object_rows as _rows, same_identity as _same_identity
from .operation_replacement import (
    OBJECT_REPLACE_SNAPSHOT_FIELDS,
    _capture_object_list_replace_subtrees,
    _capture_replace_subtree_snapshot,
)
from .operation_switch_assignment import SWITCH_GROUP_REFERENCE


def guard(*, pre_state, prepared, read_call: ReadCall, readbacks, assertions) -> None:
    import_guard = pre_state.get("import_guard") if isinstance(pre_state, Mapping) else None
    if isinstance(import_guard, Mapping):
        import_dispatch = prepared.get("dispatch", {})
        import_args = import_dispatch.get("args", {}) if isinstance(import_dispatch, Mapping) else {}
        import_operation = import_args.get("importOperation") if isinstance(import_args, Mapping) else None
        for binding in import_guard.get("dialogue_associations", []):
            if import_operation not in {"createNew", "replaceExisting"}:
                continue
            path = binding.get("path")
            if not isinstance(path, str):
                raise OperationContractError("INVALID_PREVIEW", "Dialogue import prewrite guard requires its sealed Event path.")
            # Retained prepared states may predate event_id/event_before. A
            # fresh bounded exact-path read closes the same boundary for them.
            existing = _read_object_path_rows(path, fields=IDENTITY_RETURN_FIELDS, read=read_call)
            _require_import_dialogue_existing_event_mode(import_operation, event_path=path,
                event_exists=binding.get("event_id") is not None or bool(binding.get("event_before")) or bool(existing))
        for index, item in enumerate(import_guard.get("file_proofs", [])):
            if not isinstance(item, Mapping) or not isinstance(item.get("proof"), Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Import file proof guard is malformed.")
            field = str(item.get("field", f"file[{index}]"))
            try:
                actual = verify_import_file_proof(item["proof"], field=field)
            except ImportContractError as exc:
                passed = False
                evidence: Any = {"expected": dict(item["proof"]), "error": exc.as_dict()}
            else:
                passed = True
                evidence = {"expected": dict(item["proof"]), "actual": actual}
            assertions.append({"name": f"{field} unchanged since preview", "passed": passed, "evidence": evidence})
        expected_originals_context = import_guard.get("originals_context")
        if expected_originals_context is not None:
            if not isinstance(expected_originals_context, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Import Originals-root execution guard is malformed.",
                )
            prepared_request = prepared.get("request")
            prepared_version = (
                prepared_request.get("version")
                if isinstance(prepared_request, Mapping)
                else None
            )
            if not isinstance(prepared_version, str):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Import Originals-root execution guard lacks the prepared Wwise version.",
                )
            _import_originals_root_from_context(
                expected_originals_context,
                version=prepared_version,
            )

            def import_originals_context_read(
                uri: str,
                args: Mapping[str, Any],
                options: Mapping[str, Any],
            ) -> Mapping[str, Any]:
                result = read_call(uri, args, options)
                if not isinstance(result, Mapping):
                    raise OperationContractError(
                        "INVALID_READBACK",
                        f"{uri} import Originals-root guard readback must be an object.",
                    )
                normalized = dict(result)
                readbacks.append(
                    {
                        "role": "import-originals-context",
                        "uri": uri,
                        "args": dict(args),
                        "options": dict(options),
                        "result": normalized,
                    }
                )
                return normalized

            try:
                actual_originals_context = _read_import_originals_context(
                    prepared_version,
                    read=import_originals_context_read,
                )
            except OperationContractError as exc:
                passed = False
                evidence = {
                    "expected": dict(expected_originals_context),
                    "error": exc.as_dict(),
                }
            else:
                passed = actual_originals_context == dict(expected_originals_context)
                evidence = {
                    "expected": dict(expected_originals_context),
                    "actual": actual_originals_context,
                }
            assertions.append(
                {
                    "name": "live Project Originals root is unchanged since preview",
                    "passed": passed,
                    "evidence": evidence,
                }
            )
        expected_language_inventory = import_guard.get("language_inventory")
        if expected_language_inventory is not None:
            if not isinstance(expected_language_inventory, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Import language inventory guard is malformed.")

            def import_language_read(
                uri: str,
                args: Mapping[str, Any],
                options: Mapping[str, Any],
            ) -> Mapping[str, Any]:
                result = read_call(uri, args, options)
                if not isinstance(result, Mapping):
                    raise OperationContractError(
                        "INVALID_READBACK",
                        f"{uri} import language guard readback must be an object.",
                    )
                normalized = dict(result)
                readbacks.append(
                    {
                        "role": "import-language-inventory",
                        "uri": uri,
                        "args": dict(args),
                        "options": dict(options),
                        "result": normalized,
                    }
                )
                return normalized

            try:
                prepared_request = prepared.get("request")
                prepared_version = (
                    prepared_request.get("version")
                    if isinstance(prepared_request, Mapping)
                    else None
                )
                if not isinstance(prepared_version, str):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "Import language inventory guard lacks the prepared Wwise version.",
                    )
                actual_language_inventory = _read_import_language_inventory(
                    prepared_version,
                    read=import_language_read,
                )
            except OperationContractError as exc:
                passed = False
                evidence = {"expected": dict(expected_language_inventory), "error": exc.as_dict()}
            else:
                passed = actual_language_inventory == dict(expected_language_inventory)
                evidence = {
                    "expected": dict(expected_language_inventory),
                    "actual": actual_language_inventory,
                }
            assertions.append(
                {
                    "name": "live Project language inventory is unchanged since preview",
                    "passed": passed,
                    "evidence": evidence,
                }
            )
        for snapshot in [*import_guard.get("existing_sfx_source_snapshots", []),
                         *import_guard.get("empty_sfx_source_snapshots", [])]:
            if (not isinstance(snapshot, Mapping) or not _valid_object_id(snapshot.get("owner_id"))
                    or snapshot.get("version") != prepared_version):
                raise OperationContractError("INVALID_PREVIEW", "Existing SFX source guard is malformed.")
            actual = _existing_sfx_source_snapshot(snapshot["owner_id"], version=snapshot["version"], read=read_call)
            assertions.append({"name": "existing SFX source identities and placement unchanged since preview",
                               "passed": actual == snapshot, "evidence": {"expected": snapshot, "actual": actual}})
        for binding in import_guard.get("planned_owner_field_metadata", []):
            for expected in binding["fields"]:
                actual = _read_property_info(read_call, class_id=binding["class_id"], name=expected["name"]).as_dict()
                assertions.append({"name": "planned localized owner field metadata unchanged since Preview",
                    "passed": _native_snapshot_equal(actual, expected), "evidence": {"expected": expected, "actual": actual}})
        actual_source_snapshots: dict[tuple[str, str | None], dict[str, Any]] = {}
        for snapshot in import_guard.get("owner_only_replace_subtrees", []):
            actual = _capture_object_list_replace_subtrees([{"id": snapshot["root_id"]}], read=read_call)[0]
            assertions.append({"name": "localized owner-only replacement subtree unchanged since Preview",
                "passed": actual == snapshot, "evidence": {"expected": snapshot, "actual": actual}})
        for snapshot in import_guard.get("source_owner_replace_subtrees", []):
            if (not isinstance(snapshot, Mapping) or not isinstance(snapshot.get("owner"), Mapping)
                    or not _valid_object_id(snapshot["owner"].get("id")) or not isinstance(snapshot["owner"].get("path"), str)
                    or not isinstance(snapshot.get("rows"), list) or not snapshot["rows"]):
                raise OperationContractError("INVALID_PREVIEW", "An explicit table Sound replacement needs its exact bounded subtree snapshot.")
            owner = snapshot["owner"]
            try:
                current_owners = _read_object_id_rows(owner["id"], fields=OBJECT_REPLACE_SNAPSHOT_FIELDS, read=read_call)
                if len(current_owners) == 1:
                    collision = ResolvedObject(identity=ObjectIdentity(path=owner["path"]), object=owner["id"], resolution="live-id", row=current_owners[0])
                    actual_subtree = _capture_replace_subtree_snapshot(collision, read=read_call)
                else:
                    actual_subtree = []
            except OperationContractError as exc:
                passed, evidence = False, {"expected": snapshot["rows"], "error": exc.as_dict()}
            else:
                passed, evidence = actual_subtree == snapshot["rows"], {"expected": snapshot["rows"], "actual": actual_subtree}
            assertions.append({"name": "explicit table Sound replacement subtree unchanged since Preview",
                "passed": passed, "evidence": evidence})
        for snapshot in import_guard.get("localized_source_snapshots", []):
            if not isinstance(snapshot, Mapping) or not isinstance(snapshot.get("rows"), list):
                raise OperationContractError("INVALID_PREVIEW", "Localized source guard is malformed.")
            owner_id = str(snapshot.get("owner_id"))
            cache_key = (owner_id.casefold(), snapshot.get("preserve_media_version"))
            if cache_key not in actual_source_snapshots:
                actual_source_snapshots[cache_key] = _localized_source_snapshot(owner_id, read=read_call,
                    preserve_media_version=snapshot.get("preserve_media_version"))
            actual = actual_source_snapshots[cache_key]
            assertions.append({
                "name": "localized Voice source identities unchanged since preview",
                "passed": actual == snapshot,
                "evidence": {"expected": snapshot, "actual": actual},
            })
        if import_guard.get("source_operation") == "audio.importTabDelimited":
            for target in prepared.get("verification_plan", {}).get("targets", []):
                if not _is_tab_audio_file_source_target(target, "audio.importTabDelimited") or target.get("requested_target_id") is not None:
                    continue
                if target.get("replaced_source_owner_id") is not None:
                    continue  # The exact declared Sound replacement retires the complete sealed child set.
                owner_id = target.get("explicit_source_owner", {}).get("id")
                if owner_id is None and target.get("table_source_binding") is True and not target.get("pre_state_rows"):
                    continue  # Immutable owner/Source absence snapshots already guard this new owner.
                actual = actual_source_snapshots.get((str(owner_id).casefold(), prepared_version))
                if actual is None:
                    actual = actual_source_snapshots.get((str(owner_id).casefold(), None))
                if actual is None:
                    raise OperationContractError("INVALID_PREVIEW", "A path-spelled TSV Source requires its complete owner-child snapshot.")
                try:
                    _require_unique_import_source_wire_path(target, actual)
                except OperationContractError as exc:
                    passed, evidence = False, {"error": exc.as_dict()}
                else:
                    passed, evidence = True, {"path": target["canonical_target_path"], "selected_id": target.get("preexisting_id")}
                assertions.append({"name": "TSV native Source wire path retains one exact identity", "passed": passed, "evidence": evidence})
        for binding in import_guard.get("dialogue_associations", []):
            for expected in binding.get("entry_field_metadata", []):
                actual_info = _read_property_info(read_call, name=expected["name"], class_id=binding["entry_class_id"])
                assertions.append({"name":"import Dialogue Entry field metadata unchanged since Preview", "passed":actual_info.as_dict() == expected, "evidence":actual_info.as_dict()})
            actual = _read_import_dialogue_referrers(binding["owner_id"], read=read_call) if binding["owner_id"] else []
            assertions.append({"name": "import Dialogue owner referrers unchanged since Preview",
                "passed": actual == binding["before"],
                "evidence": {"expected": binding, "actual_referrers": actual}})
        for binding in import_guard.get("switch_assignments", []):
            if "group_metadata" in binding:
                actual = _read_property_info(read_call, name=SWITCH_GROUP_REFERENCE, class_id=binding["container_class_id"]).as_dict()
                assertions.append({"name": "import Switch group metadata unchanged since Preview",
                    "passed": actual == binding["group_metadata"], "evidence": {"expected": binding["group_metadata"], "actual": actual}})
            if binding.get("container_id") is None:
                # Its exact absence is already sealed in path_snapshots; no
                # group or assignments can be queried before this import.
                continue
            reference_result = read_call(OBJECT_GET_URI, {"from": {"id": [binding["container_id"]]}}, {"return": ["id", SWITCH_GROUP_REFERENCE]})
            reference_rows = _rows(reference_result)
            actual_group = switch_assignment.group_reference(reference_rows)
            actual = switch_assignment.assignment_snapshot(
                read_call(SWITCHCONTAINER_GET_ASSIGNMENTS_URI, {"id": binding["container_id"]}, {})
            )
            assertions.append({"name": "import Switch group and assignments unchanged since Preview",
                "passed": _same_identity(actual_group, binding.get("before_group_id", binding["group_id"])) and actual == binding["before"],
                "evidence": {"expected": binding, "actual_group": actual_group, "actual_assignments": actual}})
        for index, snapshot in enumerate(import_guard.get("path_snapshots", [])):
            if not isinstance(snapshot, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Import path snapshot is malformed.")
            path = snapshot.get("path")
            fields = snapshot.get("fields")
            expected = snapshot.get("rows")
            if not isinstance(path, str) or not isinstance(fields, list) or not isinstance(expected, list):
                raise OperationContractError("INVALID_PREVIEW", "Import path snapshot lacks path/fields/rows.")
            args = {"from": {"path": [path]}}
            stored_options = snapshot.get("options")
            if stored_options is None:
                options = _import_object_get_options(fields)
            else:
                if (
                    not isinstance(stored_options, Mapping)
                    or set(stored_options) != {"return", "language"}
                    or stored_options.get("return") != fields
                    or _localized_import_read_language(
                        stored_options.get("language")
                    )
                    != stored_options.get("language")
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "Localized import path snapshot options are malformed.",
                    )
                # Replay the immutable preview options exactly; do not rebuild
                # the language from ambient Authoring state at confirmation.
                options = dict(stored_options)
            result = read_call(OBJECT_GET_URI, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", "Import path guard must return an object.")
            actual = _rows(result)
            readbacks.append({"role": f"import-path[{index}]", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
            assertions.append(
                {
                    "name": f"import path snapshot {index} unchanged",
                    "passed": actual == expected,
                    "evidence": {
                        "path": path,
                        "options": options,
                        "expected": expected,
                        "actual": actual,
                    },
                }
            )


def guard_legacy(*, pre_state, read_call: ReadCall, readbacks, assertions) -> None:
    """Recheck files and absent targets sealed by earlier audio.import previews."""
    file_proofs = pre_state.get("audio_import_files")
    if isinstance(file_proofs, list):
        for proof in file_proofs:
            if not isinstance(proof, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "audio.import file proof is malformed.")
            try:
                actual_proof = _regular_file_proof(proof.get("path"), field=f"imports[{proof.get('index')}].audio_file")
                passed = actual_proof.get("size") == proof.get("size") and actual_proof.get("sha256") == proof.get("sha256")
                evidence: Any = {"expected": dict(proof), "actual": actual_proof}
            except OperationContractError as exc:
                passed = False
                evidence = {"expected": dict(proof), "error": exc.as_dict()}
            assertions.append({"name": f"imports[{proof.get('index')}].audio_file unchanged", "passed": passed, "evidence": evidence})
    target_specs = pre_state.get("audio_import_targets")
    if isinstance(target_specs, list):
        for target in target_specs:
            if not isinstance(target, Mapping) or not isinstance(target.get("canonical_target_path"), str):
                raise OperationContractError("INVALID_PREVIEW", "audio.import target proof is malformed.")
            args = {"from": {"path": [target["canonical_target_path"]]}}
            options = {"return": list(IDENTITY_RETURN_FIELDS)}
            result = read_call(OBJECT_GET_URI, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", "audio.import target readback must be an object.")
            rows = _rows(result)
            readbacks.append({"role": f"imports[{target.get('index')}].target", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
            assertions.append(
                {
                    "name": f"imports[{target.get('index')}].target remains absent",
                    "passed": len(rows) == 0,
                    "evidence": {"target_path": target["canonical_target_path"], "rows": rows},
                }
            )


def _regular_file_proof(value: Any, *, field: str) -> dict[str, Any]:
    path_text = _non_empty_string(value, field=field)
    path = Path(path_text)
    if not path.is_absolute():
        raise OperationContractError("INVALID_FILE", f"{field} must be an absolute path.", details={"path": path_text})
    try:
        path_lstat = path.lstat()
    except OSError as exc:
        raise OperationContractError("INVALID_FILE", f"{field} is not accessible.", details={"path": path_text, "error": str(exc)}) from exc
    if not stat.S_ISREG(path_lstat.st_mode):
        raise OperationContractError(
            "INVALID_FILE",
            f"{field} must identify a regular file, not a directory, device, or symbolic link.",
            details={"path": path_text},
        )
    try:
        canonical = path.resolve(strict=True)
    except OSError as exc:
        raise OperationContractError("INVALID_FILE", f"{field} could not be resolved.", details={"path": path_text, "error": str(exc)}) from exc
    digest = hashlib.sha256()
    try:
        with canonical.open("rb") as handle:
            before = stat_result = os.fstat(handle.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise OperationContractError("INVALID_FILE", f"{field} must identify a regular file.", details={"path": str(canonical)})
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
            after = os.fstat(handle.fileno())
    except OperationContractError:
        raise
    except OSError as exc:
        raise OperationContractError("INVALID_FILE", f"{field} could not be hashed.", details={"path": str(canonical), "error": str(exc)}) from exc
    if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
        raise OperationContractError("FILE_CHANGED", f"{field} changed while its preview proof was being captured.", details={"path": str(canonical)})
    return {"path": str(canonical), "size": stat_result.st_size, "sha256": digest.hexdigest()}
