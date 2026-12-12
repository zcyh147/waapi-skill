"""Sound active source selection, plugin identity proofs and Game Parameter bounds."""

from __future__ import annotations

from typing import Mapping

from .builders.identity import ObjectIdentity, ResolvedObject
from .operation_contracts import GET_INFO_URI, OperationContractError
from .operation_field_metadata import _compound_project_platform
from .operation_identity import IDENTITY_RETURN_FIELDS
from .operation_languages import GET_PROJECT_INFO_URI
from .operation_object_reads import (
    _bounded_multi_identity_read,
    _read_object_type_catalog,
    _resolve_object_type,
    _valid_object_id,
)
from .operation_readbacks import (
    field_value as _field_value,
    identity_key as _identity_key,
    parent_value as _parent_value,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)


ACTIVE_SOURCE_URI = "ak.wwise.core.sound.setActiveSource"
RANGE_URI = "ak.wwise.core.gameParameter.setRange"


def active_source_plan(common, args, strategy):
    sound_id = args.get("sound")
    source_id = args.get("source")
    if not _valid_object_id(sound_id) or not _valid_object_id(source_id):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "The closed active-source route requires exact Sound and source GUIDs.",
        )
    platform = args.get("platform")
    if platform is not None and (
        not isinstance(platform, str) or not platform.strip()
    ):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "The closed active-source route requires one exact platform name.",
        )
    return {
        "kind": "project-setting-state",
        **common,
        "strategy": "operation_specific_readback",
        "base_result_strategy": strategy,
        "object_id": sound_id,
        "expected_active_source_id": source_id,
        **({"platform": platform} if platform is not None else {}),
    }


def range_plan(common, args, strategy):
    object_id = args.get("object")
    minimum = args.get("min")
    maximum = args.get("max")
    if (
        not _valid_object_id(object_id)
        or isinstance(minimum, bool)
        or not isinstance(minimum, (int, float))
        or isinstance(maximum, bool)
        or not isinstance(maximum, (int, float))
    ):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "The closed Game Parameter range route requires one exact GUID and numeric bounds.",
        )
    return {
        "kind": "project-setting-state",
        **common,
        "strategy": "operation_specific_readback",
        "base_result_strategy": strategy,
        "object_id": object_id,
        "expected_minimum": float(minimum),
        "expected_maximum": float(maximum),
    }


def _observe_active_source_plugin_binding(sound_id, source_id, *, read, rows=None, platform=None, include_active=False):
    """Bind a Source plugin's actual class and direct parent, without caller tokens."""
    if rows is None:
        fields = ["id", "name", "type", "path", "classId", "parent", *(["activeSource"] if include_active else [])]
        batch = _bounded_multi_identity_read([sound_id, source_id], fields=fields, read=read,
            context="Active Source plugin identity binding", **({"platform": platform} if platform is not None else {}))
        if not batch["exact"]:
            raise OperationContractError("INVALID_READBACK", "Sound and source must resolve as one exact identity batch.")
        rows = batch["result"]["return"]
    by_id = {_identity_key(row["id"]): row for row in rows}
    sound, source = by_id[_identity_key(sound_id)], by_id[_identity_key(source_id)]
    if sound.get("type") != "Sound" or source.get("type") not in {"AudioFileSource", "Source", "SourcePlugin"}:
        raise OperationContractError("INVALID_SOURCE_TARGET", "Active source selection requires a Sound and a file or Source-plugin child.")
    if source["type"] == "AudioFileSource":
        return None, rows  # Preserve the existing file-source contract and verifier.
    from .business_declarations import normalize_live_object_identity
    try:
        normalize_live_object_identity(sound)
        normalize_live_object_identity(source)
    except ValueError as exc:
        raise OperationContractError("INVALID_READBACK", "Sound and Source plugin require complete live identities.") from exc
    if not _same_identity(_parent_value(source.get("parent")), sound_id):
        raise OperationContractError("INVALID_SOURCE_TARGET", "The Source plugin must remain a direct child of the selected Sound.")
    if source.get("path", "").rsplit("\\", 1)[0].casefold() != sound.get("path", "").casefold():
        raise OperationContractError("INVALID_SOURCE_TARGET", "The Source plugin hierarchy must match its actual Sound parent.")
    catalog = _read_object_type_catalog(read)
    sound_type = _resolve_object_type("Sound", catalog=catalog)
    if type(sound.get("classId")) is not int or sound["classId"] != sound_type.class_id:
        raise OperationContractError("INVALID_OBJECT_TYPE", "The Sound class must match its exact live semantic type.")
    source_class = source.get("classId")
    matches = [row for row in catalog if row.class_id == source_class]
    if type(source_class) is not int or not 0 < source_class <= 0xFFFFFFFF or len(matches) != 1 or matches[0].type.casefold() != "source":
        raise OperationContractError("PLUGIN_TYPE_UNAVAILABLE", "The actual Source plugin class requires one live Source-category row.")
    return {"sound": {key: sound[key] for key in ("id", "name", "type", "path", "classId")},
        "source": {**{key: source[key] for key in ("id", "name", "type", "path", "classId")}, "parent": sound_id},
        "source_type": matches[0].as_dict(), "sound_type": sound_type.as_dict()}, rows


def disclose_linkage(*, call_metadata, warnings):
    from .project_setting_business_contracts import active_source_linkage_disclosure
    call_metadata["source_linkage"] = active_source_linkage_disclosure()
    warnings.append("Active-source selection uses existing source linkage and may affect other linked platforms; this operation does not unlink or establish platform isolation.")


def prepare_source(*, api, call_args, read, request, metadata, roles):
    source_guard, _ = _observe_active_source_plugin_binding(call_args["sound"], call_args["source"], read=read)
    if source_guard is not None:
        from .project_setting_business_contracts import active_source_native_limitations
        for limitation in active_source_native_limitations(request.version):
            if (source_guard["source"]["classId"] == limitation["source_class_id"]
                    and ("platform" not in call_args or request.version == "2022.1")):
                host = read(GET_INFO_URI, {}, {})
                native_version = host.get("version")
                build = (".".join(str(native_version.get(key)) for key in ("year", "major", "minor", "build"))
                         if isinstance(native_version, Mapping) else None)
                if host.get("isCommandLine") is True and build == limitation["observed_native_build"]:
                    if "platform" in call_args:
                        context = read(GET_PROJECT_INFO_URI, {}, {})
                        current = context.get("currentPlatformId")
                        if not _compound_project_platform(context, current):
                            raise OperationContractError("INVALID_READBACK",
                                "Current project platform requires one exact catalog identity.")
                        platform = next(row for row in context["platforms"]
                            if isinstance(row, Mapping) and _same_identity(row.get("id"), current))
                        name = platform.get("name")
                        if not isinstance(name, str) or not name.strip():
                            raise OperationContractError("INVALID_READBACK",
                                "Current project platform requires its observed name.")
                        if call_args["platform"] != name:
                            continue
                    raise OperationContractError(
                        "VERSION_BEHAVIOR_BOUNDARY",
                        "This Console build rejected Tone source selection in its current "
                        "platform view. This request made no change.",
                        details={"api": api, "version": request.version, **limitation},
                    )
        metadata["active_source_plugin_binding"] = source_guard
        roles.update({role: ResolvedObject(identity=ObjectIdentity(id=source_guard[role]["id"]),
            object=source_guard[role]["id"], resolution="live-exact-id", row=source_guard[role]) for role in ("sound", "source")})


def role_fields(prepared):
    if prepared.get("pre_state", {}).get("active_source_plugin_binding") is not None:
        return (*IDENTITY_RETURN_FIELDS, "classId", "parent")
    return IDENTITY_RETURN_FIELDS


def guard_source(*, source_guard, role_batch, read_call, readbacks, call_args, assertions):
    current, failure = None, None
    def source_binding_read(uri, args, options):
        result = read_call(uri, args, options)
        readbacks.append({"role": "source-plugin-binding", "uri": uri,
            "args": dict(args), "options": dict(options), "result": result})
        return result
    if role_batch["exact"]:
        try:
            current, _ = _observe_active_source_plugin_binding(call_args["sound"], call_args["source"],
                read=source_binding_read, rows=role_batch["result"]["return"])
        except OperationContractError as exc:
            failure = exc.as_dict()
    unchanged = current == source_guard
    assertions.append({"name": "Source plugin class and direct parent binding are unchanged", "passed": unchanged,
        "evidence": {"expected": source_guard, "actual": current, "failure": failure}})
    return unchanged


def verify(plan, *, prepared, read_call, readbacks, read_object, check_result_schema, check) -> None:
    uri = plan.get("uri")
    version = plan.get("version")
    object_id = plan.get("object_id")
    if (
        uri
        not in {
            ACTIVE_SOURCE_URI,
            RANGE_URI,
        }
        or not isinstance(version, str)
        or not _valid_object_id(object_id)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Project-setting verification lacks its exact URI, version, or object GUID.",
        )
    check_result_schema(str(uri), version)
    if uri == ACTIVE_SOURCE_URI:
        expected_source = plan.get("expected_active_source_id")
        platform = plan.get("platform")
        if not _valid_object_id(expected_source) or (
            platform is not None and not isinstance(platform, str)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Active-source verification lacks its exact source or platform.",
            )
        source_guard = prepared.get("pre_state", {}).get("active_source_plugin_binding")
        if source_guard is not None:
            def source_read(uri, args, options):
                result = read_call(uri, args, options)
                readbacks.append({"uri": uri, "args": dict(args), "options": dict(options), "result": result})
                return result
            try:
                current, source_rows = _observe_active_source_plugin_binding(object_id, expected_source,
                    read=source_read, platform=platform, include_active=True)
                rows = [row for row in source_rows if _same_identity(row.get("id"), object_id)]
            except OperationContractError as exc:
                current, rows = None, []
                check("Source plugin binding remains valid", False, exc.as_dict())
            check("Source plugin class and direct parent match the immutable Preview", current == source_guard,
                {"expected": source_guard, "actual": current})
        else:
            rows = read_object(
                object_id=object_id,
                fields=("id", "name", "type", "path", "activeSource"),
                platform=platform,
            )
        check(
            "active-source target resolves exactly once",
            len(rows) == 1,
            rows,
        )
        if len(rows) == 1:
            actual_source = _reference_identity(
                _field_value(rows[0], "activeSource")
            )
            check(
                "Sound active source matches the requested source",
                _same_identity(actual_source, expected_source),
                {
                    "expected": expected_source,
                    "actual": actual_source,
                    "platform": platform,
                },
            )
    else:
        expected_minimum = plan.get("expected_minimum")
        expected_maximum = plan.get("expected_maximum")
        if not isinstance(expected_minimum, (int, float)) or not isinstance(
            expected_maximum, (int, float)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Game Parameter range verification lacks its exact numeric bounds.",
            )
        rows = read_object(
            object_id=object_id,
            fields=("id", "name", "type", "path", "@Min", "@Max"),
        )
        check(
            "Game Parameter target resolves exactly once",
            len(rows) == 1,
            rows,
        )
        if len(rows) == 1:
            actual_minimum = _field_value(rows[0], "@Min")
            actual_maximum = _field_value(rows[0], "@Max")
            check(
                "Game Parameter minimum matches exactly",
                isinstance(actual_minimum, (int, float))
                and not isinstance(actual_minimum, bool)
                and float(actual_minimum) == float(expected_minimum),
                {"expected": expected_minimum, "actual": actual_minimum},
            )
            check(
                "Game Parameter maximum matches exactly",
                isinstance(actual_maximum, (int, float))
                and not isinstance(actual_maximum, bool)
                and float(actual_maximum) == float(expected_maximum),
                {"expected": expected_maximum, "actual": actual_maximum},
            )
