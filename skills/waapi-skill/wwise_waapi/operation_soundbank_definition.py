"""Bind Definition file targets and report the exact strength of inclusion checks."""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping, TypeVar

from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .media_build_business_contracts import SOUNDBANK_GET_INCLUSIONS_URI
from .operation_contracts import (
    OperationContractError,
    ReadCall,
    json_mapping as _json_mapping,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_field_metadata import _non_empty_string
from .operation_identity import IDENTITY_RETURN_FIELDS, _resolve_identity
from .operation_object_reads import _valid_object_id
from .operation_readbacks import (
    identity_key as _identity_key,
    object_rows as _rows,
    same_identity as _same_identity,
)
from .operation_soundbank import (
    SoundBankContractError,
    verify_file_proof as verify_soundbank_file_proof,
)
from .operation_soundbank_evidence import (
    _read_named_type_rows,
    _resolved_waql_row,
    _soundbank_input_file_proofs,
)
from .operation_soundbank_inclusions import (
    _closed_inclusion_filters,
    _inclusion_map,
    _inclusion_rows,
)
from .operation_verification import VerificationResult, _verification


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "soundbank.processDefinitionFiles": spec(
            "soundbank.processDefinitionFiles",
            "ak.wwise.core.soundbank.processDefinitionFiles",
            "soundbank",
            "Process proven ordered SoundBank Definition TSV files with resolved identities and an explicit outcome-verification scope.",
            ("files", "io_root"),
            argument_contract=_object_contract(
                ("files", "io_root"),
                {
                    "files": {"type": "array", "minItems": 1, "maxItems": 32, "items": {"type": "string", "absoluteRegularFile": True}},
                    "io_root": {"type": "string", "minLength": 1},
                },
            ),
            constraints=(
                "SoundBank names and ordered inclusion/exclusion rows are derived only from hashed UTF-8 tab-delimited files within the declared owned I/O root",
                "Wwise 2022.1 Definition inclusion identities are limited to GUIDs and "
                "supported uint32 Short IDs because quoted names can complete without "
                "applying inclusions; GameSync exclusion names remain available; "
                "2023.1 and later retain the official quoted inclusion-name form",
                "documented State/Switch group-and-value or Trigger name exclusions and ordered repeated bank/object rows are accepted; unknown directives, unknown objects, and ambiguous identities fail before dispatch",
                "Event, DialogueEvent, AuxBus and Effect uint32 Short IDs resolve through a version-pinned bounded typed read; exact numeric Short ID, canonical GUID and directive type are checked independently",
                "execution replays file/project and SoundBank inclusion snapshots; only single-file empty-prestate unique-inclusion banks have exact target inclusion verification; repeated bank/object rows, nonempty prestate and GameSync exclusions disclose result-only verification before authorization, without inferring union/removal/exclusion effects",
            ),
            supported_versions=("2022.1", "2023.1", "2024.1", "2025.1"),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user supplies existing SoundBank Definition TSV files and asks connected Authoring to process them.",
                ),
                avoid_when=(
                    "The user directly describes inclusion rows and the Agent would need to invent a TSV.",
                ),
                choose_instead=(
                    ("soundbank.setInclusions", "the requested inclusion changes are expressed directly"),
                    ("waapi.call", "explicit WwiseConsole or CLI Definition-file processing intent selects the versioned CLI route"),
                ),
            ),
        ),
    }


def prepare_oracle(
    plan: Mapping[str, Any],
    *,
    version: str,
    roles: dict[str, ResolvedObject],
    read: ReadCall,
) -> dict[str, Any]:
    raw_banks = plan.get("soundbanks")
    if not isinstance(raw_banks, list) or not all(isinstance(row, Mapping) for row in raw_banks):
        raise OperationContractError("INVALID_PREVIEW", "Definition plan lacks derived SoundBank rows.")
    target_names = {str(bank.get("name")).casefold() for bank in raw_banks}
    banks: list[dict[str, Any]] = []
    for bank_index, raw_bank in enumerate(raw_banks):
        name = _non_empty_string(raw_bank.get("name"), field=f"definition.soundbanks[{bank_index}].name")
        query, rows = _read_named_type_rows("SoundBank", name, read=read, take=2)
        if len(rows) > 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "A Definition target SoundBank name resolves to more than one object.",
                details={"name": name, "rows": rows},
            )
        preexisting_id: Any = None
        before_inclusions: list[dict[str, Any]] = []
        before_map: dict[str, dict[str, Any]] = {}
        if rows:
            resolved_bank = _resolved_waql_row(query, rows[0])
            preexisting_id = resolved_bank.object
            roles[f"definition.bank[{bank_index}]"] = resolved_bank
            before_result = read(SOUNDBANK_GET_INCLUSIONS_URI, {"soundbank": preexisting_id}, {})
            before_map = _inclusion_map(before_result)
            before_inclusions = _inclusion_rows(before_map)

        expected_map: dict[str, dict[str, Any]] = {}
        declared_inclusions: list[dict[str, Any]] = []
        boundary_reasons = list(raw_bank.get("verification_boundary_reasons", []))
        if before_map:
            boundary_reasons.append("nonempty_preexisting_inclusions")
        raw_inclusions = raw_bank.get("expected_inclusions")
        if not isinstance(raw_inclusions, list):
            raise OperationContractError("INVALID_PREVIEW", "A Definition target lacks inclusion declarations.")
        for exclusion_index, exclusion in enumerate(raw_bank.get("exclusions", [])):
            role = f"definition.bank[{bank_index}].exclusion[{exclusion_index}]"
            kind = exclusion["object_type"]
            if kind == "Trigger":
                identity = {"kind": "exact-type-name", "type": kind, "name": exclusion["name"]}
            else:
                group = _resolve_identity({"kind": "exact-type-name", "type": kind + "Group",
                    "name": exclusion["group_name"]}, role=role + ".group", read=read)
                roles[role + ".group"] = group
                identity = {"kind": "scoped-name", "type": kind, "name": exclusion["name"],
                    "parent": {"kind": "id", "value": group.object}}
            roles[role] = _resolve_identity(identity, role=role, read=read)
        for inclusion_index, raw_inclusion in enumerate(raw_inclusions):
            if not isinstance(raw_inclusion, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "A Definition inclusion is malformed.")
            expected_type = _non_empty_string(
                raw_inclusion.get("object_type"),
                field=f"definition.soundbanks[{bank_index}].inclusions[{inclusion_index}].object_type",
            )
            identity = raw_inclusion.get("identity")
            resolved = _resolve_definition_identity(
                identity,
                expected_type=expected_type,
                version=version,
                role=f"definition.bank[{bank_index}].inclusion[{inclusion_index}]",
                read=read,
            )
            roles[f"definition.bank[{bank_index}].inclusion[{inclusion_index}]"] = resolved
            key = _identity_key(resolved.object)
            if key in expected_map:
                boundary_reasons.append("repeated_resolved_object")
            filters = raw_inclusion.get("filters")
            normalized_filters = _closed_inclusion_filters(filters, field="definition.filters")
            declared_inclusions.append({"object": resolved.object, "filters": list(normalized_filters)})
            expected_map[key] = {"object": resolved.object, "filters": set(normalized_filters)}
        definition_inclusions = _inclusion_rows(expected_map)
        # getInclusions exposes no exclusions, and the available sources do not
        # establish cross-file merge, filter precedence or old-row preservation.
        expected_after = None if boundary_reasons else definition_inclusions
        banks.append(
            {
                "name": name,
                "query": query,
                "pre_state_rows": rows,
                "preexisting_id": preexisting_id,
                "before_inclusions": before_inclusions,
                "definition_inclusions": declared_inclusions if boundary_reasons else definition_inclusions,
                "expected_inclusions": expected_after,
                "verification_boundary_reasons": sorted(set(boundary_reasons)),
            }
        )

    all_query = "from type SoundBank take 257"
    all_result = read(OBJECT_GET_URI, {"waql": all_query}, {"return": list(IDENTITY_RETURN_FIELDS)})
    all_rows = _rows(all_result)
    if len(all_rows) >= 257:
        raise OperationContractError(
            "RESULT_LIMIT_EXCEEDED",
            "The closed Definition route cannot select a bounded unrelated control SoundBank.",
            details={"limit": 256, "returned": len(all_rows)},
        )
    controls = sorted(
        (row for row in all_rows if str(row.get("name", "")).casefold() not in target_names),
        key=lambda row: (str(row.get("path", "")), str(row.get("id", ""))),
    )
    control: dict[str, Any] | None = None
    if controls:
        row = controls[0]
        control_id = row.get("id")
        if not _valid_object_id(control_id):
            raise OperationContractError("INVALID_READBACK", "Control SoundBank lacks a canonical GUID.")
        roles["definition.control_bank"] = _resolved_waql_row(all_query, row)
        before_result = read(SOUNDBANK_GET_INCLUSIONS_URI, {"soundbank": control_id}, {})
        control = {
            "id": control_id,
            "name": row.get("name"),
            "row": row,
            "inclusions": _inclusion_rows(_inclusion_map(before_result)),
        }
    return {"banks": banks, "control": control, "all_soundbanks_query": all_query}


def _resolve_definition_identity(
    identity: Any,
    *,
    expected_type: str,
    version: str,
    role: str,
    read: ReadCall,
) -> ResolvedObject:
    if not isinstance(identity, Mapping):
        raise OperationContractError("INVALID_PREVIEW", f"{role} identity is malformed.")
    kind = identity.get("kind")
    if kind == "guid":
        resolved = _resolve_identity({"kind": "id", "value": identity.get("value")}, role=role, read=read)
    elif kind == "short_id":
        value = identity.get("value")
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF:
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"{role} short ID is not a uint32.",
            )
        from wwise_waapi.short_id_query_sources import short_id_query
        definition_kinds = {"Event": "event", "DialogueEvent": "dialogue-event", "AuxBus": "aux-bus", "Effect": "effect"}
        if expected_type not in definition_kinds:
            raise OperationContractError("INVALID_PREVIEW", "Definition Short ID type is not a closed directive type.")
        args, options = short_id_query(version, number=value, kind=definition_kinds[expected_type], unique=True)
        result = read(OBJECT_GET_URI, args, options)
        rows = _rows(result)
        if len(rows) != 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "Every Definition Short ID must resolve live to exactly one object before dispatch.",
                details={
                    "role": role,
                    "expected_type": expected_type,
                    "short_id": value,
                    "rows": rows,
                },
            )
        row = rows[0]
        live_short_id = row.get("shortId")
        object_id = row.get("id")
        from wwise_waapi.builders.query import STRUCTURED_GUID_PATTERN
        canonical_guid = isinstance(object_id, str) and re.fullmatch(STRUCTURED_GUID_PATTERN, object_id) is not None
        if type(live_short_id) is not int or live_short_id != value or not canonical_guid:
            raise OperationContractError(
                "IDENTITY_MISMATCH",
                "A Definition Short ID readback did not preserve the requested numeric identity.",
                details={"short_id": value, "row": row},
            )
        resolved = ResolvedObject(
            identity=ObjectIdentity(id=object_id),
            object=object_id,
            resolution="live-short-id",
            row=dict(row),
        )
    elif kind == "name":
        name = _non_empty_string(identity.get("value"), field=f"{role}.name")
        query, rows = _read_named_type_rows(expected_type, name, read=read, take=2)
        if len(rows) != 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "Every Definition name must resolve live to exactly one typed object before dispatch.",
                details={"role": role, "expected_type": expected_type, "name": name, "rows": rows},
            )
        resolved = _resolved_waql_row(query, rows[0])
    else:
        raise OperationContractError("INVALID_PREVIEW", f"{role} uses an unsupported derived identity kind.")
    allowed_types = {
        "Event": {"Event"},
        "DialogueEvent": {"DialogueEvent"},
        "AuxBus": {"AuxBus"},
        "Effect": {"Effect", "EffectShareSet"},
    }.get(expected_type, {expected_type})
    if resolved.row.get("type") not in allowed_types:
        raise OperationContractError(
            "INVALID_TARGET_TYPE",
            f"{role} does not match the Definition directive object type.",
            details={"expected": sorted(allowed_types), "actual": resolved.row.get("type"), "row": dict(resolved.row)},
        )
    return resolved


def bind_verification(verification: dict[str, Any], definition_oracle: Mapping[str, Any]) -> None:
    verification["definition_oracle"] = _json_mapping(definition_oracle)
    weak_banks = [bank for bank in definition_oracle["banks"] if bank["expected_inclusions"] is None]
    verification["verification_scope"] = {
        "mode": "result_schema_only" if weak_banks else "exact_inclusion_readback",
        "business_state_verification_available": not bool(weak_banks),
        "unverified_banks": [{"name": bank["name"], "reasons": bank["verification_boundary_reasons"]} for bank in weak_banks],
        "boundary": "Repeated-file merge, repeated-object filter precedence, preexisting inclusion preservation/removal and GameSync exclusion effects are not independently verified; a successful empty result does not establish those effects.",
    }


def guard(definition_oracle: Mapping[str, Any], *, soundbank_read: ReadCall, assertions) -> None:
    raw_banks = definition_oracle.get("banks")
    if not isinstance(raw_banks, list):
        raise OperationContractError("INVALID_PREVIEW", "Definition guard bank rows are malformed.")
    for index, raw_bank in enumerate(raw_banks):
        if not isinstance(raw_bank, Mapping):
            raise OperationContractError("INVALID_PREVIEW", "Definition guard bank row is malformed.")
        name = raw_bank.get("name")
        expected_rows = raw_bank.get("pre_state_rows")
        if not isinstance(name, str) or not isinstance(expected_rows, list):
            raise OperationContractError("INVALID_PREVIEW", "Definition guard bank identity is malformed.")
        _, actual_rows = _read_named_type_rows("SoundBank", name, read=soundbank_read, take=2)
        assertions.append(
            {
                "name": f"Definition target SoundBank {index} identity pre-state is unchanged",
                "passed": actual_rows == expected_rows,
                "evidence": {"name": name, "expected": expected_rows, "actual": actual_rows},
            }
        )
        existing_id = raw_bank.get("preexisting_id")
        if existing_id is not None:
            inclusion_result = soundbank_read(
                SOUNDBANK_GET_INCLUSIONS_URI,
                {"soundbank": existing_id},
                {},
            )
            actual_inclusions = _inclusion_rows(_inclusion_map(inclusion_result))
            expected_inclusions = raw_bank.get("before_inclusions")
            assertions.append(
                {
                    "name": f"Definition target SoundBank {index} inclusions are unchanged",
                    "passed": actual_inclusions == expected_inclusions,
                    "evidence": {"expected": expected_inclusions, "actual": actual_inclusions},
                }
            )
    control = definition_oracle.get("control")
    if isinstance(control, Mapping):
        result = soundbank_read(
            SOUNDBANK_GET_INCLUSIONS_URI,
            {"soundbank": control.get("id")},
            {},
        )
        actual = _inclusion_rows(_inclusion_map(result))
        expected = control.get("inclusions")
        assertions.append(
            {
                "name": "unrelated control SoundBank inclusions are unchanged before dispatch",
                "passed": actual == expected,
                "evidence": {"expected": expected, "actual": actual},
            }
        )


def verify(
    *, operation: str, plan: Mapping[str, Any], read_call: ReadCall,
    assertions, readbacks, check, check_result_schema,
) -> VerificationResult:
    success_status = "verified"
    verification_strength = "operation_specific_readback"
    business_state_verified = True
    source_operation = plan.get("source_operation")
    version = plan.get("version")
    uri = plan.get("uri")
    oracle = plan.get("definition_oracle")
    closed_plan = plan.get("plan")
    if (
        source_operation != "soundbank.processDefinitionFiles"
        or operation != source_operation
        or uri != "ak.wwise.core.soundbank.processDefinitionFiles"
        or version not in {"2022.1", "2023.1", "2024.1", "2025.1"}
        or not isinstance(oracle, Mapping)
        or not isinstance(closed_plan, Mapping)
    ):
        raise OperationContractError("INVALID_PREVIEW", "Closed Definition verification plan is malformed.")
    check_result_schema(str(uri), str(version))
    for proof_index, proof in enumerate(_soundbank_input_file_proofs(closed_plan, include_project=False)):
        try:
            actual_proof = verify_soundbank_file_proof(proof, field=f"definition.input_proof[{proof_index}]")
        except SoundBankContractError as exc:
            check(f"Definition input file proof {proof_index} is unchanged after execution", False, exc.as_dict())
        else:
            check(
                f"Definition input file proof {proof_index} is unchanged after execution",
                True,
                {"expected": dict(proof), "actual": actual_proof},
            )
    raw_banks = oracle.get("banks")
    if not isinstance(raw_banks, list) or not raw_banks:
        raise OperationContractError("INVALID_PREVIEW", "Closed Definition verification lacks target banks.")
    for index, raw_bank in enumerate(raw_banks):
        if not isinstance(raw_bank, Mapping) or not isinstance(raw_bank.get("name"), str):
            raise OperationContractError("INVALID_PREVIEW", "Closed Definition target Bank is malformed.")
        if raw_bank.get("expected_inclusions") is None:
            success_status = "result_schema_checked"
            verification_strength = "result_schema_only"
            business_state_verified = False
            check(f"Definition target SoundBank {index} has an explicit result-only boundary", True,
                {"name": raw_bank["name"], "reasons": raw_bank.get("verification_boundary_reasons")})
            continue
        name = str(raw_bank["name"])
        query = f"from type SoundBank where name = {json.dumps(name, ensure_ascii=False)} take 2"
        args = {"waql": query}
        options = {"return": list(IDENTITY_RETURN_FIELDS)}
        result = read_call(OBJECT_GET_URI, args, options)
        if not isinstance(result, Mapping):
            raise OperationContractError("INVALID_READBACK", "Definition target SoundBank readback must be an object.")
        rows = _rows(result)
        readbacks.append({"uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
        check(f"Definition target SoundBank {index} resolves exactly once", len(rows) == 1, {"name": name, "rows": rows})
        if len(rows) != 1:
            continue
        bank_id = rows[0].get("id")
        check(f"Definition target SoundBank {index} returned a canonical GUID", _valid_object_id(bank_id), bank_id)
        preexisting_id = raw_bank.get("preexisting_id")
        if preexisting_id is not None:
            check(
                f"Definition target SoundBank {index} preserved its existing GUID",
                _same_identity(bank_id, preexisting_id),
                {"expected": preexisting_id, "actual": bank_id},
            )
        if not _valid_object_id(bank_id):
            continue
        inclusion_result = read_call(SOUNDBANK_GET_INCLUSIONS_URI, {"soundbank": bank_id}, {})
        if not isinstance(inclusion_result, Mapping):
            raise OperationContractError("INVALID_READBACK", "Definition getInclusions readback must be an object.")
        readbacks.append(
            {
                "uri": SOUNDBANK_GET_INCLUSIONS_URI,
                "args": {"soundbank": bank_id},
                "options": {},
                "result": dict(inclusion_result),
            }
        )
        actual = _inclusion_rows(_inclusion_map(inclusion_result))
        expected = raw_bank.get("expected_inclusions")
        check(
            f"Definition target SoundBank {index} has the exact inclusion set",
            actual == expected,
            {"expected": expected, "actual": actual},
        )
    control = oracle.get("control")
    if isinstance(control, Mapping):
        control_id = control.get("id")
        result = read_call(SOUNDBANK_GET_INCLUSIONS_URI, {"soundbank": control_id}, {})
        if not isinstance(result, Mapping):
            raise OperationContractError("INVALID_READBACK", "Control SoundBank getInclusions readback must be an object.")
        readbacks.append(
            {
                "uri": SOUNDBANK_GET_INCLUSIONS_URI,
                "args": {"soundbank": control_id},
                "options": {},
                "result": dict(result),
            }
        )
        actual = _inclusion_rows(_inclusion_map(result))
        expected = control.get("inclusions")
        check("unrelated control SoundBank inclusions are unchanged", actual == expected, {"expected": expected, "actual": actual})

    outcome = _verification(
        operation,
        assertions,
        readbacks,
        success_status=success_status,
        verification_strength=verification_strength,
        business_state_verified=business_state_verified,
        verification_scope=plan.get("verification_scope"),
    )
    if plan.get("verification_scope", {}).get("mode") == "result_schema_only":
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions, outcome.readbacks,
            "The bounded native result and input/control safety checks were checked. Definition merge, inclusion preservation/removal and GameSync exclusion effects remain unverified. Do not replay the executed import.",
            outcome.verification_strength, False, plan.get("verification_scope"))
    return outcome
