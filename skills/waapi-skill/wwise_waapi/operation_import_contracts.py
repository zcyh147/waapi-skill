"""Declare the closed ordinary and tab-delimited import operations."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from .operation_contracts import (
    json_mapping as _json_mapping,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_graph_arguments import (
    _OBJECT_PROPERTY_ARGUMENT_SCHEMA,
    _OBJECT_REFERENCE_ARGUMENT_SCHEMA,
)
from .operation_identity import IDENTITY_ARGUMENT_SCHEMA
from .operation_import import (
    AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS,
    MAX_AUDIO_IMPORT_BASE64_ENCODED_CHARS,
    _AUDIO_FILE_BASE64_VERBATIM_CONTRACT,
    allowed_import_hierarchy_roots,
)
from .versions import SUPPORTED_WWISE_VERSION_KEYS


IMPORT_ITEM_REQUIRED_FIELDS: tuple[str, ...] = ()
IMPORT_ITEM_OPTIONAL_FIELDS = (
    "object_path",
    "object_type",
    "audio_file",
    "audio_file_base64",
    "import_language",
    "import_location",
    "originals_subfolder",
    "notes",
    "audio_source_notes",
    "event",
    "dialogue_event",
    "switch_assignment",
    "properties",
    "references",
)


_IMPORT_EVENT_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["path"],
    "optional": ["action"],
    "additionalProperties": False,
    "properties": {
        "path": {"type": "string", "pattern": r"^\\Events\\"},
        "action": {
            "type": "string",
            "enum": ["Play", "Stop", "Pause", "Resume", "Break", "Seek"],
        },
    },
}
_AUDIO_IMPORT_OBJECT_TYPE_TOKEN_DESCRIPTION = (
    "Exact Wwise audio.import objectType wire token. Natural mappings: "
    "Sound SFX / SFX 声音 -> Sound SFX (do not shorten an explicitly requested "
    "Sound SFX to Sound); Random Container / 随机容器 -> "
    "RandomSequenceContainer (never RandomContainer). These spellings are "
    "request-shape guidance; RandomContainer and SequenceContainer remain "
    "distinct and are not semantic aliases."
)
_AUDIO_IMPORT_OBJECT_TYPE_TOKEN_SCHEMA: Mapping[str, Any] = {
    "type": "string",
    "minLength": 1,
    "maxLength": 128,
    "description": _AUDIO_IMPORT_OBJECT_TYPE_TOKEN_DESCRIPTION,
}
_AUDIO_IMPORT_SWITCH_ASSIGNMENT_DESCRIPTION = (
    "One exact Switch/State value name under the actual container group, or "
    "a closed bound group identity with an optional exact value name. Group-only "
    "associates that existing group with the imported SwitchContainer; earlier "
    "typed container declarations supply the group for their direct children. "
    "Gateway owns directive construction, metadata, group and full pair readback. Supports "
    "create/reuse/replace and localized owner/media reuse with groups below "
    "Default Work Unit, including VirtualFolders. Replacement removes old-owner "
    "pairs and verifies the requested new-owner pairs; an explicit whole-container "
    "replacement may replace its occupied group. Native directive grammar, "
    "object paths and GUIDs are not caller inputs."
)
_AUDIO_IMPORT_SWITCH_ASSIGNMENT_SCHEMA: Mapping[str, Any] = {
    "oneOf": [
        {"type": "string", "minLength": 1, "maxLength": 16 * 1024},
        {"type": "object", "additionalProperties": False, "required": ["group"],
         "properties": {"group": IDENTITY_ARGUMENT_SCHEMA, "value": {"type": "string", "minLength": 1, "maxLength": 255}}},
    ],
    "description": _AUDIO_IMPORT_SWITCH_ASSIGNMENT_DESCRIPTION,
}
_IMPORT_COMMON_ARGUMENT_PROPERTIES: Mapping[str, Any] = {
    "object_path": {"type": "string", "minLength": 1},
    "object_type": _AUDIO_IMPORT_OBJECT_TYPE_TOKEN_SCHEMA,
    "audio_file": {"type": "string", "absoluteRegularFile": True},
    "audio_file_base64": {
        "type": "string",
        "minLength": 17,
        "maxLength": 256 * 1024,
        "description": (
            "A relative .wav path below Project Originals, a vertical bar, and "
            "canonical RIFF/WAVE base64 data. Treat caller-provided inline data "
            "as opaque: copy the complete value character-for-character and "
            "stop before preview if exact preservation is uncertain."
        ),
        "verbatim_contract": _AUDIO_FILE_BASE64_VERBATIM_CONTRACT,
    },
    "import_language": {"type": "string", "minLength": 1},
    "import_location": IDENTITY_ARGUMENT_SCHEMA,
    "originals_subfolder": {
        "type": "string",
        "description": (
            "Optional relative Originals destination supplied explicitly by "
            "the user. Copy an exact requested value; otherwise omit this "
            "field. Never infer it from the source directory, media category, "
            "object path, or examples."
        ),
    },
    "notes": {"type": "string"},
    "audio_source_notes": {"type": "string"},
    "event": _IMPORT_EVENT_ARGUMENT_SCHEMA,
    "dialogue_event": {
        "type": "object", "additionalProperties": False, "required": ["path"],
        "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 4096},
            "existing_id": {"type":"string", "description":"Gateway-bound exact existing DialogueEvent GUID; omitted for new Event creation."},
            "conditions": {"type":"array", "minItems":1, "maxItems":32, "items":{
                "type":"object", "additionalProperties":False, "required":["group","value"],
                "properties":{"group":IDENTITY_ARGUMENT_SCHEMA, "value":{"oneOf":[IDENTITY_ARGUMENT_SCHEMA, {"const":"*"}]}}}},
            "probability":{"type":"number","minimum":0,"maximum":100},
            "weight":{"type":"number","minimum":0,"maximum":100}},
        "description": "Gateway-derived DialogueEvent path from either a bound existing Event handle or a Dynamic Dialogue parent and exact new name; name/path alone requests Event creation or identity reuse, not a decision-path association. Optional ordered bound group/value or wildcard conditions request an association; Probability/Weight require that path. Entry owner/AudioNode and supplied numeric values are checked; exact decision-path sequence is not read back. Existing Events require useExisting; replace the Sound first without that directive, then bind the resulting Sound for a separately previewed existing-Event update.",
    },
    "switch_assignment": _AUDIO_IMPORT_SWITCH_ASSIGNMENT_SCHEMA,
    "properties": {
        "type": "array",
        "maxItems": 64,
        "items": _OBJECT_PROPERTY_ARGUMENT_SCHEMA,
    },
    "references": {
        "type": "array",
        "maxItems": 64,
        "items": _OBJECT_REFERENCE_ARGUMENT_SCHEMA,
    },
}
_IMPORT_DEFAULT_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": [],
    "optional": list(_IMPORT_COMMON_ARGUMENT_PROPERTIES),
    "additionalProperties": False,
    "properties": dict(_IMPORT_COMMON_ARGUMENT_PROPERTIES),
    "description": (
        "For a multi-row batch, put each supported fixed field and each property/"
        "reference here once when the user explicitly states it as the batch/default/"
        "common baseline (including natural wording such as 默认/统一/共同), with "
        "exceptional rows carrying exact overrides, or when the same effective value "
        "applies to every row. A value merely repeated by a subset without baseline "
        "intent stays in those rows; keep imports[] to row-specific fields and exact "
        "overrides so the request stays compact."
    ),
}
_IMPORT_OPERATION_DESCRIPTION = (
    "Batch mode at $.arguments.import_operation. Map meaning rather than "
    "requiring literal tokens: createNew creates objects; useExisting must "
    "preserve the existing object's identity while updating its media and may "
    "also create missing rows. Use replaceExisting only when the user authorizes "
    "replacing the object, not merely its media. When mode is unstated, omission "
    "means createNew. Never place it inside an imports[] row or TSV."
)
_IMPORT_OPERATION_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "string",
    "enum": ["createNew", "useExisting", "replaceExisting"],
    "default": "createNew",
    "description": _IMPORT_OPERATION_DESCRIPTION,
}
_IMPORT_OPERATION_INTENT_CONTRACT: Mapping[str, Any] = {
    "contract": "waapi-skill.import-operation-intent/v1",
    "path": "$.arguments.import_operation",
    "matching": "semantic_user_intent_not_literal_token",
    "required_when_user_intent_is_explicit": True,
    "omission_value_when_user_intent_is_unstated": "createNew",
    "explicit_intent_values": [
        {
            "intent": "create_or_new",
            "semantic_examples": [
                "create",
                "new",
                "createNew",
                "新建",
                "创建",
            ],
            "value": "createNew",
        },
        {
            "intent": "reuse_existing",
            "semantic_examples": [
                "reuse",
                "use existing",
                "useExisting",
                "使用现有",
                "复用",
            ],
            "value": "useExisting",
        },
        {
            "intent": "replace_existing",
            "semantic_examples": [
                "replace",
                "replace existing",
                "replaceExisting",
                "替换",
                "覆盖现有",
            ],
            "value": "replaceExisting",
        },
    ],
}
_LIVE_METADATA_DEPENDENCY_CLOSURE_CONTRACT: Mapping[str, Any] = {
    "contract": "waapi-skill.live-metadata-dependency-closure/v1",
    "selection": {
        "source": "current_operation_request",
        "kinds": ["property", "reference"],
        "selected_fields_only": True,
    },
    "metadata_source": {
        "command": "metadata discover",
        "authority": "live-waapi",
        "same_result_required": True,
        "candidate_collections": [
            "$.agent_result.candidates",
            "$.agent_result.dependency_candidates",
        ],
        "requirements_field": "dependency_requirements",
        "unresolved_dependencies_path": (
            "$.agent_result.unresolved_dependencies"
        ),
    },
    "traversal": {
        "recursive": True,
        "dependency_identity": "exact_returned_property_name",
    },
    "materialization": {
        "ordinary_dependencies": {
            "owner": "request",
            "required_values_count": 1,
            "kind": "property",
            "copy_name_from": "dependency_requirements[].property",
            "copy_value_from": (
                "dependency_requirements[].required_values[0]"
            ),
            "scope": {
                "inherit_selected_owner_scope": True,
                "defaults": "$.arguments.defaults.properties",
                "row": (
                    "$.arguments.imports[owner_row_index].properties"
                ),
            },
        },
        "supported_reference_activation": {
            "owner": "gateway",
            "supported_shape": {
                "dependency_type": "override",
                "action": "Enable",
                "context": "Self",
                "property_type": ["bool", "boolean"],
                "required_value": True,
            },
            "request_forms": {
                "omitted": "accepted_and_derived_before_dispatch",
                "explicit_required_value": "accepted_and_deduplicated",
                "explicit_conflict": "rejected",
            },
            "conditional_property_shape": {
                "dependency_type": "property", "action": "Enable", "context": "Self",
                "conditions": "one restriction enum containing one exact Boolean value",
                "unknown_or_ambiguous_conditions": "rejected",
            },
            "closure": {"maximum_depth": 8, "maximum_fields": 16,
                        "duplicates": "deduplicated", "cycles_or_conflicts": "rejected"},
            "scope": "same_object_as_reference",
        },
    },
    "failure_policy": {
        "phase": "before_preview",
        "action": "stop",
        "conditions": [
            "required_values_missing",
            "required_values_multiple",
            "dependency_candidate_missing",
            "dependency_unresolved",
        ],
        "guessing_allowed": False,
    },
}
_AUDIO_IMPORT_REQUEST_COMPOSITION_CONTRACT: Mapping[str, Any] = {
    "contract": "waapi-skill.audio-import-request-composition/v1",
    "shared_values": {
        "placement": "$.arguments.defaults",
        "occurrences": "once",
        "promotion_conditions": [
            {
                "kind": "explicit_batch_baseline",
                "source": "explicit_user_semantics",
                "matching": "semantic_intent_not_literal_token",
                "semantic_examples": [
                    "default",
                    "common",
                    "默认",
                    "统一",
                    "共同",
                ],
                "row_overrides": {
                    "allowed": True,
                    "fixed_fields_match": "field_name",
                    "properties_references_match": "exact_name",
                },
            },
            {
                "kind": "identical_effective_value",
                "coverage": "all_import_rows",
                "applies_identically_to_every_import_row": True,
                "row_overrides": {"allowed": False},
            },
        ],
        "subset_shared_without_explicit_baseline": (
            "keep_in_each_applicable_import_row"
        ),
        "defaults_scope": {
            "applies_to": "every_imports_row",
            "object_type_filtering": False,
            "mixed_structure_and_sound_rows": {
                "sound_only_fields": [
                    "import_language",
                    "properties",
                    "references",
                    "event",
                ],
                "placement": "keep_on_each_applicable_sound_row",
                "defaults_placement": "forbidden",
            },
            "rule": (
                "defaults has no object-type filter and affects every imports "
                "row; when structure-only and Sound rows are mixed, keep "
                "import_language, properties, references, and event on each "
                "applicable Sound row instead of defaults"
            ),
        },
        "fixed_fields": [
            name
            for name in _IMPORT_COMMON_ARGUMENT_PROPERTIES
            if name not in {"properties", "references"}
        ],
        "named_fields": ["properties", "references"],
        "imports_row_policy": "row_specific_fields_and_exact_overrides_only",
        "named_override_key": "name",
    },
    "metadata_dependency_closure": (
        _LIVE_METADATA_DEPENDENCY_CLOSURE_CONTRACT
    ),
    "import_operation": _IMPORT_OPERATION_INTENT_CONTRACT,
}


_IMPORT_AUTO_CHECK_OUT_SCHEMA: Mapping[str, Any] = {
    "type": "boolean",
    "default": False,
    "supported_versions": list(AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS),
    "description": (
        "Ask Wwise to check out affected source-control files before import. "
        "Omission defaults to false; explicit use is accepted only in Wwise 2023.1-2025.1."
    ),
}


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "audio.import": spec(
            "audio.import",
            "ak.wwise.core.audio.import",
            "import",
            "Import media or object structure with validated properties/references and a closed createNew/useExisting/replaceExisting policy.",
            ("imports",),
            (
                "defaults",
                "import_operation",
                "auto_add_to_source_control",
                "auto_check_out_to_source_control",
            ),
            argument_contract={
                **_object_contract(
                    ("imports",),
                    {
                        "imports": {
                            "type": "array",
                            "minItems": 1,
                            "items": _object_contract(
                                IMPORT_ITEM_REQUIRED_FIELDS,
                                {
                                    **_IMPORT_COMMON_ARGUMENT_PROPERTIES,
                                },
                                optional=IMPORT_ITEM_OPTIONAL_FIELDS,
                            ),
                        },
                        "defaults": _IMPORT_DEFAULT_ARGUMENT_SCHEMA,
                        "import_operation": _IMPORT_OPERATION_ARGUMENT_SCHEMA,
                        "auto_add_to_source_control": {"type": "boolean", "default": False},
                        "auto_check_out_to_source_control": _IMPORT_AUTO_CHECK_OUT_SCHEMA,
                    },
                    optional=(
                        "defaults",
                        "import_operation",
                        "auto_add_to_source_control",
                        "auto_check_out_to_source_control",
                    ),
                ),
                "maximumEffectiveAudioFileBase64EncodedCharacters": (
                    MAX_AUDIO_IMPORT_BASE64_ENCODED_CHARS
                ),
                "request_composition_contract": (
                    _AUDIO_IMPORT_REQUEST_COMPOSITION_CONTRACT
                ),
            },
            constraints=(
                "all source files and targets are preflighted before the single dispatch",
                "defaults are expanded into sealed per-row values; row properties/references override defaults by exact token",
                "after defaults expansion, the sum of canonical audio_file_base64 strings is limited to 262144 encoded characters",
                "dynamic @ fields are produced only after live object-type and getPropertyInfo validation",
                "each row accepts one regular audio_file, one bounded RIFF/WAVE audio_file_base64, or a typed structure-only import",
                "useExisting preserves an existing target GUID; replaceExisting requires the old GUID to disappear",
                "ordinary localized useExisting preserves the exact Voice and language-scoped Source identities; Gateway-owned typed owner/Source paths and the 2025.1 exact existing Source GUID binding support metadata-proven owner properties/references and regular or bounded inline WAV media, including an absent language Source; AudioSourceNotes uses an explicit Source row, while Notes, Originals placement and new Events retain independent verification; localized Dialogue/Switch directives and explicit row import_location remain outside the closed preparation path",
                "replaceExisting is irreversible; replaced objects and media have no automatic restoration",
                "auto_add_to_source_control is explicit and defaults to false",
                "auto_check_out_to_source_control defaults to false and is accepted only in Wwise 2023.1-2025.1; explicit use on 2021.1/2022.1 fails before connection",
            ),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user describes media, object paths, properties, references, Events, or import defaults directly, for one row or a batch.",
                    "Media import is the primary business outcome, including create, reuse, or replace of target objects.",
                    "Structure-only rows are part of the same explicit import manifest.",
                    "Event or Switch Assignation creation is an explicit side effect of those same imported rows.",
                ),
                avoid_when=(
                    "The user already supplied a tab-delimited file or explicitly requested that existing table workflow.",
                    "The request is only a new object hierarchy with no media or import-manifest intent.",
                    "In Wwise 2023.1 or later, media import is only one subordinate part of a broader atomic mutation of existing objects.",
                ),
                preferred_over=(
                    (
                        "audio.importTabDelimited",
                        "the Agent would otherwise have to invent an intermediate TSV, or batch size is the only reason to choose a table",
                    ),
                    (
                        "object.create",
                        "media import is the primary requested outcome",
                    ),
                    (
                        "object.set",
                        "the request is only an import rather than a broader existing-object mutation",
                    ),
                    (
                        "switchContainer.addAssignment",
                        "the Switch Assignation is part of the same media import rather than an independent edit to existing objects",
                    ),
                ),
                choose_instead=(
                    (
                        "audio.importTabDelimited",
                        "the caller owns an existing TSV or explicitly requests that file-based workflow",
                    ),
                    (
                        "object.create",
                        "the request is a pure new object tree with no media",
                    ),
                    (
                        "object.set",
                        "Wwise is 2023.1 or later and the import belongs inside a broader atomic mutation of existing targets",
                    ),
                ),
            ),
        ),
        "audio.importTabDelimited": spec(
            "audio.importTabDelimited",
            "ak.wwise.core.audio.importTabDelimited",
            "import",
            "Import a bounded strict-UTF-8 tab-delimited file with native property/reference, base64, Event, Dialogue Event, and Switch Assignation columns.",
            ("import_file", "import_location", "import_language"),
            (
                "import_operation",
                "auto_add_to_source_control",
                "auto_check_out_to_source_control",
            ),
            argument_contract={
                **_object_contract(
                    ("import_file", "import_location", "import_language"),
                    {
                        "import_file": {
                            "type": "string",
                            "absoluteRegularFile": True,
                        },
                        "import_location": IDENTITY_ARGUMENT_SCHEMA,
                        "import_language": {"type": "string", "minLength": 1},
                        "import_operation": _IMPORT_OPERATION_ARGUMENT_SCHEMA,
                        "auto_add_to_source_control": {
                            "type": "boolean",
                            "default": False,
                        },
                        "auto_check_out_to_source_control": (
                            _IMPORT_AUTO_CHECK_OUT_SCHEMA
                        ),
                    },
                    optional=(
                        "import_operation",
                        "auto_add_to_source_control",
                        "auto_check_out_to_source_control",
                    ),
                ),
                "import_operation_contract": _IMPORT_OPERATION_INTENT_CONTRACT,
            },
            identity_arguments=("import_location",),
            constraints=(
                "OriginalsSubFolder is a TSV column from Wwise 2023.1 (WG-60834); ordinary audio.import Originals placement remains separate",
                "Switch Assignation binds an exact existing group and optional exact values; group-only descriptors associate a typed SwitchContainer without creating a group or adding a child pair; explicitly typed new direct containers use the same single-import path and full group/pair readback",
                "Existing Dialogue Event paths require useExisting; preserve create/replace intent by first importing the owner without that existing-Event directive, then bind the resulting owner and Event for a separately previewed audio.import useExisting update",
                "TSV Notes verifies target-object notes independently from Audio Source Notes; the exact user table is never rewritten",
                "explicit Sound-owned AudioFileSource media rows support createNew/useExisting/replaceExisting with exact absent-or-selected Source paths across languages; a missing Sound kind is bound by its typed parent or same-table typed owner row; unchanged owners and unplanned Source identities/files are preserved, while an explicitly declared Sound replacement retires the complete sealed child set and rebinds requested Sources; regular or bounded inline WAV media and live metadata-proven Source fields retain independent verification; table bytes are never rewritten",
                "Audio File cells retain their native spelling and bind a hashed local file; relative paths resolve from the table directory, including parent navigation; proven Wine hosts require Windows absolute or table-relative media cells",
                "canonical GUID Object Path cells resolve exact existing identities under the shared typed-TSV target class and root policy before preview; supplied GUID spelling and table bytes remain unchanged, with the same class, parent, language, drift and media verification boundaries",
                "fixed and dynamic native headers are parsed under bounded grammar; importLanguage remains a call argument",
                "the parser hashes the TSV, regular media, and decoded inline base64 before preview",
                "a missing or invalid row rejects the whole request before dispatch",
                "auto_add_to_source_control is explicit and defaults to false",
                "auto_check_out_to_source_control defaults to false and is accepted only in Wwise 2023.1-2025.1; explicit use on 2021.1/2022.1 fails before connection",
            ),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user supplies an existing absolute TSV and asks Wwise Authoring to process it.",
                    "The user explicitly requests the native tab-delimited import workflow, replay, or externally maintained import manifest.",
                ),
                avoid_when=(
                    "The Agent would need to create a TSV solely to translate natural-language parameters.",
                    "The only reason for choosing this operation is that the import contains many rows.",
                ),
                choose_instead=(
                    (
                        "audio.import",
                        "the import rows are expressed directly by the user or can be represented directly in the closed request",
                    ),
                    (
                        "waapi.call",
                        "the user explicitly requests WwiseConsole or CLI tab-delimited import rather than the connected Authoring project",
                    ),
                ),
            ),
            file_read_policy="pass_path_without_reading",
            next_step="preview",
            preview_owns=(
                "tsv_parsing",
                "tsv_hash_validation",
                "inline_base64_validation",
                "media_validation",
                "exact_path_conflict_validation",
            ),
        ),
    }


def project_paths(contract: dict[str, Any], *, version: str | None) -> dict[str, Any]:
    path_contract = _audio_import_object_path_contract(version=version)
    try:
        properties = contract["properties"]
        item_properties = properties["imports"]["items"]["properties"]
        default_properties = properties["defaults"]["properties"]
        item_properties["object_path"]["path_contract"] = _json_mapping(
            path_contract
        )
        default_properties["object_path"]["path_contract"] = _json_mapping(
            path_contract
        )
    except (KeyError, TypeError) as exc:
        raise RuntimeError(
            "audio.import operation schema no longer exposes both object_path fields"
        ) from exc
    return contract


def _audio_import_object_path_contract(
    *,
    version: str | None,
) -> dict[str, Any]:
    resolved_target: dict[str, Any] = {
        "minimum_segments": 3,
        "hierarchy_root_case_sensitive": True,
    }
    if version is None:
        resolved_target["allowed_hierarchy_roots_by_version"] = {
            lane: list(allowed_import_hierarchy_roots(lane))
            for lane in SUPPORTED_WWISE_VERSION_KEYS
        }
    else:
        resolved_target["wwise_version"] = version
        resolved_target["allowed_hierarchy_roots"] = list(
            allowed_import_hierarchy_roots(version)
        )
    return {
        "contract": "waapi-skill.audio-import-object-path/v1",
        "resolved_target": resolved_target,
        "absolute_form": True,
        "import_location_selection": {
            "wire_significant": True,
            "absolute_object_path": {
                "ordinary_action": "omit",
                "infer_from_common_parent": False,
                "include_only_when_user_explicitly_requests_native_field": True,
            },
            "relative_object_path": {
                "requires_effective_import_location": True,
                "effective_sources": [
                    "$.arguments.imports[].import_location",
                    "$.arguments.defaults.import_location",
                ],
            },
        },
        "relative_form": {
            "allowed": True,
            "requires_effective_import_location": True,
        },
    }
