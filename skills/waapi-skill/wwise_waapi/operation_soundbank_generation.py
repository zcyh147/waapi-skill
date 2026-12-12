"""Bind generation scope and verify the requested SoundBank artifacts."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from .builders.identity import OBJECT_GET_URI, ResolvedObject
from .operation_contracts import (
    OperationContractError,
    ReadCall,
    _mapping_sequence,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_identity import IDENTITY_ARGUMENT_SCHEMA, IDENTITY_RETURN_FIELDS, _resolve_identity
from .operation_object_reads import _valid_object_id
from .operation_readbacks import object_rows as _rows
from .operation_soundbank_evidence import _artifact_candidate_evidence, _read_named_type_rows
from .operation_verification import _log_entry_is_error


_SOUNDBANK_GENERATE_ITEM_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["name", "artifact_expectation"],
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string", "minLength": 1},
        "temporary": {"type": "boolean"},
        "artifact_expectation": {
            "type": "string",
            "enum": ["nonlocalized", "localized", "mixed"],
            "description": (
                "Expected artifact layout for this SoundBank. nonlocalized means "
                "only the root non-localized/SFX Bank artifact; localized means "
                "per-language artifacts; mixed means both root and per-language "
                "artifacts. Language selection is a batch-level explicit or native-default choice."
            ),
        },
        "events": {"type": "array", "minItems": 0, "maxItems": 256, "items": IDENTITY_ARGUMENT_SCHEMA},
        "aux_busses": {"type": "array", "minItems": 0, "maxItems": 256, "items": IDENTITY_ARGUMENT_SCHEMA},
        "inclusions": {
            "type": "array",
            "minItems": 0,
            "maxItems": 3,
            "uniqueItems": True,
            "items": {"type": "string", "enum": ["event", "structure", "media"]},
        },
        "rebuild": {
            "type": "boolean",
            "default": False,
            "description": (
                "Per-SoundBank rebuild control. Preserve an explicitly supplied "
                "value on each row; rebuild_soundbanks is a separate batch-level "
                "control and never replaces this field."
            ),
        },
    },
}


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "soundbank.generate": spec(
            "soundbank.generate",
            "ak.wwise.core.soundbank.generate",
            "soundbank",
            "Generate selected, temporary, or all user SoundBanks inside an owned I/O root; verify files independently or disclose the in-memory result-only boundary.",
            ("soundbanks", "io_root"),
            (
                "platforms",
                "all_platforms",
                "all_user_soundbanks",
                "all_user_bank_expectations",
                "skip_languages",
                "write_to_disk",
                "languages",
                "rebuild_soundbanks",
                "clear_audio_file_cache",
                "rebuild_init_bank",
            ),
            argument_contract={**_object_contract(
                ("soundbanks", "io_root"),
                {
                    "soundbanks": {"type": "array", "minItems": 0, "maxItems": 64, "items": _SOUNDBANK_GENERATE_ITEM_SCHEMA},
                    "all_platforms": {"const": True},
                    "platforms": {"type": "array", "minItems": 1, "maxItems": 16, "items": {"type": "string", "minLength": 1}},
                    "languages": {
                        "type": "array",
                        "minItems": 0,
                        "maxItems": 64,
                        "items": {"type": "string", "minLength": 1},
                        "description": "Explicit project language selection; empty or omitted means all project languages. Omission is preserved in native dispatch; SFX is not a localized language.",
                    },
                    "skip_languages": {
                        "type": "boolean",
                        "description": "Explicit suppression of localized banks; omitted native control retains its native default. The public business declaration discloses its compatible artifact-derived default separately.",
                    },
                    "write_to_disk": {"type": "boolean", "description": "Omitted means the native false default: in-memory generation with result-only verification; no bank data is returned by this call."},
                    "all_user_soundbanks": {"type": "string", "enum": ["nonlocalized", "localized", "mixed"]},
                    "all_user_bank_expectations": {"type": "array", "maxItems": 64, "items": {
                        "type": "object", "additionalProperties": False,
                        "required": ["soundbank", "artifact_expectation"], "properties": {
                            "soundbank": IDENTITY_ARGUMENT_SCHEMA,
                            "artifact_expectation": {"type": "string", "enum": ["nonlocalized", "localized", "mixed"]}}}},
                    "rebuild_soundbanks": {
                        "type": "boolean",
                        "default": False,
                        "description": (
                            "Batch-level native rebuildSoundBanks control. It is "
                            "independent from soundbanks[].rebuild and never "
                            "substitutes for an explicitly supplied per-Bank value."
                        ),
                    },
                    "clear_audio_file_cache": {
                        "type": "boolean",
                        "default": False,
                    },
                    "rebuild_init_bank": {
                        "type": "boolean",
                        "default": False,
                    },
                    "io_root": {"type": "string", "minLength": 1},
                },
                optional=(
                    "platforms",
                    "all_platforms",
                    "all_user_soundbanks",
                    "all_user_bank_expectations",
                    "skip_languages",
                    "write_to_disk",
                    "languages",
                    "rebuild_soundbanks",
                    "clear_audio_file_cache",
                    "rebuild_init_bank",
                ),
            ), "oneOf": [{"required": ["platforms"], "not": {"required": ["all_platforms"]}},
                          {"required": ["all_platforms"], "not": {"required": ["platforms"]}}]},
            identity_arguments=("soundbanks[].events[]", "soundbanks[].aux_busses[]", "all_user_bank_expectations[].soundbank"),
            constraints=(
                "SoundBank scope is selected or explicitly all-user; platform scope is one explicit list or all_platforms=true with bounded live enumeration; missing/contradictory selection fails; omitted languages mean all live project languages; Init is an automatic by-product",
                "language selection is batch-wide; explicit skip_languages=true conflicts with localized artifact expectations; preserve native omission and explicit options",
                "batch-level rebuild_soundbanks and per-Bank soundbanks[].rebuild are independent; preserve every explicitly supplied value at its original level",
                "Event and AuxBus descriptors resolve live to one GUID before preview",
                "Wwise 2021.1 derives project paths from the live Project filePath plus a hashed strict WPROJ parse; later versions use live core.getProjectInfo",
                "execution replays project/file/artifact and selection guards; file output requires every requested artifact to be created or changed and non-empty; memory output proves only result schema and diagnostics, not bank delivery",
            ),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user wants to generate SoundBanks in the already connected Authoring project.",
                    "Event or AuxBus descriptors are generation-only inputs for the requested artifact run.",
                ),
                avoid_when=(
                    "The user explicitly requests WwiseConsole, CLI, or command-line generation.",
                    "The user only asks to wait for or stream SoundBank generation notifications.",
                    "The user asks to persistently change the SoundBank's saved inclusion rows.",
                ),
                choose_instead=(
                    ("request-schema ak.wwise.cli.generateSoundbank", "explicit CLI generation intent selects the exact reflected CLI route"),
                    ("wait-topic or stream-topic", "the request is observation-only"),
                    ("soundbank.setInclusions", "the requested outcome is a persistent inclusion edit"),
                ),
            ),
        ),
    }


def normalize_arguments(
    arguments: Mapping[str, Any],
    *,
    roles: dict[str, ResolvedObject],
    read: ReadCall,
) -> dict[str, Any]:
    normalized_banks: list[dict[str, Any]] = []
    for bank_index, bank in enumerate(_mapping_sequence(arguments.get("soundbanks"), field="soundbanks")):
        normalized: dict[str, Any] = {
            "name": bank.get("name"),
            "artifactExpectation": bank.get("artifact_expectation"),
        }
        for public_name, plan_name, expected_type in (
            ("events", "events", "Event"),
            ("aux_busses", "auxBusses", "AuxBus"),
        ):
            if public_name not in bank:
                continue
            values = bank.get(public_name)
            if not isinstance(values, list):
                raise OperationContractError("INVALID_ARGUMENT", f"soundbanks[{bank_index}].{public_name} must be an array.")
            ids: list[Any] = []
            for value_index, value in enumerate(values):
                role = f"soundbanks[{bank_index}].{public_name}[{value_index}]"
                resolved = _resolve_identity(value, role=role, read=read)
                if resolved.row.get("type") != expected_type:
                    raise OperationContractError(
                        "INVALID_TARGET_TYPE",
                        f"{role} must resolve to {expected_type}.",
                        details={"actual_type": resolved.row.get("type"), "row": dict(resolved.row)},
                    )
                roles[role] = resolved
                ids.append(resolved.object)
            normalized[plan_name] = ids
        for name in ("inclusions", "rebuild"):
            if name in bank:
                normalized[name] = bank[name]
        normalized_banks.append(normalized)
    result: dict[str, Any] = {"soundbanks": normalized_banks}
    if "all_platforms" in arguments:
        if arguments["all_platforms"] is not True or "platforms" in arguments:
            raise OperationContractError("INVALID_SCOPE", "Choose all configured platforms or an explicit platform list.")
        result["allPlatforms"] = True
    elif "platforms" in arguments:
        result["platforms"] = list(arguments["platforms"])
    else:
        raise OperationContractError("INVALID_SCOPE", "Platform selection must be explicit; missing does not imply all.")
    if "all_user_soundbanks" in arguments:
        query = "from type SoundBank take 65"
        rows = _rows(read(OBJECT_GET_URI, {"waql": query}, {"return": list(IDENTITY_RETURN_FIELDS)}))
        if len(rows) > 64:
            raise OperationContractError("RESULT_LIMIT_EXCEEDED", "All-user SoundBank scope exceeds the 64-bank preview bound.")
        seen_ids, seen_names = set(), set()
        for row in rows:
            if (not _valid_object_id(row.get("id")) or row.get("type") != "SoundBank"
                or not isinstance(row.get("name"), str) or not row["name"]
                or not isinstance(row.get("path"), str) or not row["path"]
                or row["id"].casefold() in seen_ids or row["name"].casefold() in seen_names):
                raise OperationContractError("INVALID_READBACK", "All-user SoundBank inventory is malformed or ambiguous.")
            seen_ids.add(row["id"].casefold())
            seen_names.add(row["name"].casefold())
        overrides = {}
        inventory = {row["id"].casefold(): row for row in rows}
        for index, override in enumerate(arguments.get("all_user_bank_expectations", [])):
            role = f"all_user_bank_expectations[{index}].soundbank"
            resolved = _resolve_identity(override["soundbank"], role=role, read=read)
            key = str(resolved.object).casefold()
            captured = inventory.get(key)
            if captured is None or any(resolved.row.get(field) != captured.get(field) for field in ("name", "type", "path")):
                raise OperationContractError("INVALID_SCOPE", "Every artifact expectation override must match a SoundBank in the captured all-user inventory.",
                    details={"role": role, "object": resolved.object})
            if key in overrides:
                raise OperationContractError("DUPLICATE_TARGET", "One all-user SoundBank artifact expectation was supplied twice.")
            overrides[key] = override["artifact_expectation"]
            roles[role] = resolved
        result["soundbanks"] = [{"name": row["name"],
            "artifactExpectation": overrides.get(row["id"].casefold(), arguments["all_user_soundbanks"])} for row in rows]
        result["allUserSoundBanks"] = {"inventory": rows}
    optional_map = {
        "skip_languages": "skipLanguages",
        "write_to_disk": "writeToDisk",
        "languages": "languages",
        "rebuild_soundbanks": "rebuildSoundBanks",
        "clear_audio_file_cache": "clearAudioFileCache",
        "rebuild_init_bank": "rebuildInitBank",
    }
    for public_name, plan_name in optional_map.items():
        if public_name in arguments:
            result[plan_name] = arguments[public_name]
    return result


def selection_reads(arguments, plan_arguments, *, read: ReadCall) -> list[dict[str, Any]]:
    selection_reads = []
    if "all_user_soundbanks" in arguments:
        selection_reads.append({"query": "from type SoundBank take 65",
            "rows": plan_arguments["allUserSoundBanks"]["inventory"]})
    for bank in arguments["soundbanks"]:
        if bank.get("temporary"):
            query, rows = _read_named_type_rows("SoundBank", bank["name"], read=read, take=2)
            if rows:
                raise OperationContractError("NAME_COLLISION", "A temporary SoundBank name already exists.",
                    details={"name": bank["name"], "rows": rows})
            selection_reads.append({"query": query, "rows": []})
    return selection_reads


def bind_verification(verification: dict[str, Any], plan: Mapping[str, Any]) -> None:
    # The ordinary compact transaction projection preserves this field.
    # Keep the weaker memory boundary visible before authorization.
    files_requested = plan["artifact_plan"]["bank_files_requested"]
    verification["verification_scope"] = {
        "output": "files" if files_requested else "memory",
        "business_state_requires_artifacts": plan["oracle"]["business_state_requires_artifacts"],
        "boundary": plan["oracle"]["verification_boundary"],
        "transaction_captures_topic_data": False,
        "memory_data_topic": "ak.wwise.core.soundbank.generated",
        "memory_data_subscription_required_before_generation": not files_requested,
    }
    if plan["scope"]["all_platforms"]:
        # This exact scope is required notice, including in compact/digest
        # transaction projections. The existing output ceiling fails closed
        # rather than hiding configured destinations before authorization.
        verification["verification_scope"]["all_configured_platforms"] = [
            {"id": row["id"], "name": row["name"], "base_name": row["baseName"],
             "bank_output_root": row["soundBankPath"], "copied_media_output_root": row["copiedMediaPath"]}
            for row in plan["artifact_plan"]["platforms"]
        ]
        verification["verification_scope"]["platform_scope_strategy"] = "bounded_live_enumeration"


def guard_selection(soundbank_guard, *, soundbank_read: ReadCall, assertions) -> None:
    for selection in soundbank_guard.get("generation_selection_reads", []):
        actual = _rows(soundbank_read(OBJECT_GET_URI, {"waql": selection["query"]},
            {"return": list(IDENTITY_RETURN_FIELDS)}))
        expected = selection["rows"]
        assertions.append({"name": "SoundBank generation selection is unchanged since preview",
            "passed": sorted(actual, key=lambda row: str(row.get("id"))) == sorted(expected, key=lambda row: str(row.get("id"))),
            "evidence": {"query": selection["query"], "expected": expected, "actual": actual}})


def verify_diagnostics(payload, *, check) -> None:
    logs = payload.get("logs", [])
    log_rows = [dict(row) for row in logs if isinstance(row, Mapping)] if isinstance(logs, list) else []
    check(
        "SoundBank generation logs have a structured array shape when present",
        isinstance(logs, list) and len(log_rows) == len(logs),
        logs,
    )
    error_logs = [row for row in log_rows if _log_entry_is_error(row)]
    check("SoundBank generation log contains no error", not error_logs, error_logs)
    error_text = payload.get("error")
    check(
        "SoundBank generation first-error field is absent or empty",
        error_text is None or error_text == "",
        {"error": error_text},
    )


def verify_artifacts(*, closed_plan, before_snapshots, after_snapshots, check) -> None:
    artifact_plan = closed_plan.get("artifact_plan")
    platforms = artifact_plan.get("platforms") if isinstance(artifact_plan, Mapping) else None
    if not isinstance(platforms, list):
        raise OperationContractError("INVALID_PREVIEW", "SoundBank generation artifact oracle is malformed.")
    for platform_index, platform in enumerate(platforms):
        if not isinstance(platform, Mapping):
            raise OperationContractError("INVALID_PREVIEW", "SoundBank generation platform oracle is malformed.")
        banks = platform.get("expected_user_soundbanks")
        if not isinstance(banks, list):
            raise OperationContractError("INVALID_PREVIEW", "SoundBank generation Bank oracle is malformed.")
        for bank_index, bank in enumerate(banks):
            expected_artifacts = bank.get("expected_artifacts") if isinstance(bank, Mapping) else None
            if (
                not isinstance(bank, Mapping)
                or bank.get("artifact_expectation") not in {"nonlocalized", "localized", "mixed"}
                or not isinstance(expected_artifacts, list)
                or not expected_artifacts
            ):
                raise OperationContractError("INVALID_PREVIEW", "SoundBank generation exact artifact oracle is malformed.")
            for artifact_index, artifact in enumerate(expected_artifacts):
                if (
                    not isinstance(artifact, Mapping)
                    or artifact.get("kind") not in {"nonlocalized", "localized"}
                    or not isinstance(artifact.get("path"), str)
                    or (
                        artifact.get("kind") == "localized"
                        and not isinstance(artifact.get("language"), str)
                    )
                    or (
                        artifact.get("kind") == "nonlocalized"
                        and artifact.get("language") is not None
                    )
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A SoundBank generation exact artifact row is malformed.",
                    )
                evidence = _artifact_candidate_evidence(
                    artifact["path"],
                    before_snapshots,
                    after_snapshots,
                )
                check(
                    f"requested SoundBank artifact {platform_index}:{bank_index}:{artifact_index} was created or modified and is non-empty",
                    evidence.get("after_nonempty") is True
                    and evidence.get("created_or_modified") is True,
                    {
                        "bank": bank.get("name"),
                        "platform": platform.get("name"),
                        "expectation": bank.get("artifact_expectation"),
                        "artifact": dict(artifact),
                        "evidence": evidence,
                    },
                )
