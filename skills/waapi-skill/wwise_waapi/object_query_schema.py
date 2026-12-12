"""Versioned offline discovery for the Gateway's closed object query views."""
from __future__ import annotations

from typing import Any, Mapping

from .builders.identity import OBJECT_GET_URI
from .builders.query import (
    ADVANCED_QUERY_CONTRACT,
    MAX_QUERY_RETURN_SCOPE_BYTES,
    MAX_QUERY_TAKE,
    advanced_query_schema,
)
from .business_declarations import SUPPORTED_BUSINESS_KINDS
from .object_query_outputs import (
    available_query_outputs,
    override_source_value_contract,
    query_output_detail,
    reference_value_source_contract,
)
from .object_query_related import related_query_contract

SELECTED_REQUIRED_RETURN_FIELDS = ("id", "name", "type", "path")
QUERY_BUSINESS_PREDICATES: Mapping[str, tuple[str, str, str]] = {
    "name-is": ("name", "=", "string"),
    "name-contains": ("name", ":", "string"),
    "notes-contain": ("notes", ":", "string"),
    "volume-db-at-most": ("@Volume", "<=", "number"),
    "volume-db-at-least": ("@Volume", ">=", "number"),
    "included-is": ("isIncluded", "=", "boolean"),
    "playable-is": ("isPlayable", "=", "boolean"),
    "explicitly-muted-is": ("isExplicitMute", "=", "boolean"),
    "explicitly-soloed-is": ("isExplicitSolo", "=", "boolean"),
    "children-at-least": ("childrenCount", ">=", "integer"),
    "plugin-name-is": ("pluginName", "=", "string"),
    "category-is": ("category", "=", "string"),
}
QUERY_BUSINESS_KIND_PREDICATE = "kind-is"
QUERY_FIXED_KIND_TYPES: Mapping[str, str] = {
    "all-sounds": "Sound",
    "sound": "Sound",
    "project": "Project",
    "saved-query": "Query",
}
QUERY_BUSINESS_KINDS = tuple(
    sorted({*SUPPORTED_BUSINESS_KINDS, *QUERY_FIXED_KIND_TYPES})
)
QUERY_BUSINESS_RELATIONSHIPS: Mapping[str, str] = {
    "descendants": "descendants",
    "ancestors": "ancestors",
    "references-to": "referencesTo",
    "children": "children",
    "event-actions": "children",
    "parent": "parent",
}
QUERY_BUSINESS_VIEWS: Mapping[str, tuple[str, ...]] = {
    "sound-routing-diagnostics": (
        "override-output",
        "active-source",
        "output-bus",
    ),
}
MAX_QUERY_BUSINESS_OUTPUTS = 32
MAX_QUERY_CUSTOM_OUTPUTS = 16
MAX_QUERY_CUSTOM_FIELD_CHARS = 128
MAX_QUERY_PAGE_BYTES = 32 * 1024
BUSINESS_QUERY_CONTRACT = "waapi-skill.object-query-business/v1"
BUSINESS_QUERY_SCHEMA_CONTRACT = "waapi-skill.object-query-business-schema/v1"
ADVANCED_QUERY_SCHEMA_CONTRACT = (
    "waapi-skill.advanced-object-query-business-schema/v1"
)


def _query_return_scope_contract() -> dict[str, Any]:
    return {
        "platform": {"cli": "--platform <exact name or GUID>", "omitted": "current Wwise platform"},
        "language": {"cli": "--language <exact name or GUID>", "omitted": "native Wwise language default; Gateway supplies no language"},
        "max_utf8_bytes": MAX_QUERY_RETURN_SCOPE_BYTES,
        "literal_identity": True,
        "native_options_authored_by": "Gateway",
    }


def _query_result_presence_contract() -> dict[str, Any]:
    return {
        "absent_fields": "unavailable_fields; omitted values are never replaced with null",
        "explicit_null": "preserved",
        "missing_identity": "identity_completeness.complete=false; native_observation retained, optionally as lossless page entries; no mutation authority",
        "delivery": {"canonical_result": "agent_result is exact and terminal; large compact replies omit its duplicate objects with objects_source=agent_result",
            "large_observation": "Copy next_command until projection_complete. Check agent_result.entries_encoding on each page for whole objects or lossless JSON entries. Stop if incomplete without a continuation.",
            "completion": "projection_complete certifies delivery of that observation only, never query exhaustion or mutation selection",
            "continuation": "short Gateway-issued --result-query and --result-page; retain one bounded historical observation for 900 seconds after matching before and after configuration, project and host session; check the current binding before delivering a page",
            "detail": "--detail preserves diagnostics; oversized semantic_preview is retained in page entries",
            "entries_encoding": "complete-objects appends objects in order. For object-json-fragment concatenate fragment.value at each character offset until fragment.complete, then read that one JSON object. For diagnostics or all-oversized observations use json-pointer-entries or concatenate json-document-fragments by character offset. Identity headers alone are incomplete.",
            "page_stdout_utf8_bytes": MAX_QUERY_PAGE_BYTES},
    }


def _related_outputs(version: str) -> dict[str, Any]:
    return related_query_contract(
        version,
        maximum_outputs=MAX_QUERY_BUSINESS_OUTPUTS,
        maximum_custom_outputs=MAX_QUERY_CUSTOM_OUTPUTS,
    )


def _field_conditions(version: str) -> dict[str, Any]:
    from .object_query_field_conditions import field_condition_contract

    return field_condition_contract(version, maximum_conditions=MAX_QUERY_CUSTOM_OUTPUTS)


QUERY_SCHEMA_SECTIONS = {
    "related-outputs": _related_outputs,
    "field-conditions": _field_conditions,
}


def _business_query_documentation(version: str, view: str, command: str) -> dict[str, Any]:
    outputs = {
        "result_presence": _query_result_presence_contract(),
        "business_outputs": list(available_query_outputs(version)),
        "output_detail": f"{command} --output <business-output>",
    }
    if view == "summary":
        return {
            "view": "summary",
            "omissions": "Check details before inferring version support. Use --full for custom outputs.",
            "details": {
                "full": f"{command} --full",
                **{name: f"{command} --section {name}" for name in QUERY_SCHEMA_SECTIONS},
                "output": outputs["output_detail"],
                "advanced": f"{command} --advanced",
            },
            "constraints": {
                "predicates": "Repeated --predicate values mean AND",
                "result_bound": "Supply --max-results for broad sources, short IDs and relationship traversal unless the preset fixes the bound",
                "max_combined_business_outputs": MAX_QUERY_BUSINESS_OUTPUTS,
                "max_custom_field_meanings": MAX_QUERY_CUSTOM_OUTPUTS,
                "max_field_conditions": MAX_QUERY_CUSTOM_OUTPUTS,
            },
            **outputs,
        }

    from .reference_kind_evidence import query_read_kind_contract

    return {
        "field_conditions": _field_conditions(version),
        **outputs,
        "related_outputs": _related_outputs(version),
        "custom_outputs": {
            "field_meaning": "--include-field <user-facing property/reference meaning>",
            "override_source_values": override_source_value_contract(version),
            "local_references": reference_value_source_contract(version),
            "authority": "live WAAPI metadata bound by the Gateway before object.get; the disclosed exact read-only kind source can certify an omitted kind",
            "reference_kind_evidence": query_read_kind_contract(version),
            "repair": "refine the meaning when live discovery is not unique",
        },
    }


def query_business_schema_payload(
    version: str,
    *,
    advanced: bool,
    output: str | None = None,
    view: str = "full",
) -> dict[str, Any]:
    """Describe a version's query contract. Inventory callers require the full default."""

    if output is not None:
        return {
            "contract": BUSINESS_QUERY_SCHEMA_CONTRACT,
            "ok": True, "status": "ok", "command": "query-schema", "version": version,
            "business_output": query_output_detail(version, output),
        }
    if not advanced and view not in {"full", "summary"}:
        return {
            "contract": BUSINESS_QUERY_SCHEMA_CONTRACT,
            "ok": True,
            "status": "ok",
            "command": "query-schema",
            "version": version,
            "query_layer": "business-declaration",
            "query_contract": BUSINESS_QUERY_CONTRACT,
            "section": view,
            view.replace("-", "_"): QUERY_SCHEMA_SECTIONS[view](version),
        }
    if advanced:
        advanced_schema = advanced_query_schema(version=version)
        waql_schema = advanced_schema["properties"]["waql"]
        return {
            "contract": ADVANCED_QUERY_SCHEMA_CONTRACT,
            "ok": True,
            "status": "ok",
            "command": "query-schema",
            "version": version,
            "query_layer": "advanced-native-waql",
            "query_contract": ADVANCED_QUERY_CONTRACT,
            "input_shape": "business_declaration",
            "identity_projection": list(SELECTED_REQUIRED_RETURN_FIELDS),
            "return_scope": _query_return_scope_contract(),
            "field_conditions": _field_conditions(version),
            "result_presence": _query_result_presence_contract(),
            "business_outputs": [name for name, binding in available_query_outputs(version).items() if binding[0] is not None],
            "output_detail": "query-schema --output <business-output>",
            "related_outputs": _related_outputs(version),
            "custom_outputs": {
                "available": False,
                "reason": "root custom fields require a declared metadata scope; related custom terminals instead prepare their actual native endpoint scopes",
            },
            "continuation": {
                "subcommand": "query-object",
                "query_layer": "advanced-native-waql",
                "exact_expression": (
                    "--advanced-waql <one bounded exact WAQL expression>"
                ),
                "exact_expression_limits": {
                    "max_utf8_bytes": waql_schema["x-maxUtf8Bytes"],
                    "framing": dict(waql_schema["x-framing"]),
                    "description": waql_schema["description"],
                },
                "result_bound": f"--max-results <1..{MAX_QUERY_TAKE}>",
                "business_output": "--include <business-field> (repeat)",
            },
            "boundary": {
                "fixed_api": OBJECT_GET_URI,
                "read_only": True,
                "gateway_appends_final_take": True,
                "all_results_available": False,
                "return_projection": "gateway_compiled_business_projection",
                "arbitrary_uri_args_or_options_accepted": False,
                "fallback_or_retry_on_invalid_query": False,
            },
        }
    command = f"--version {version} query-schema" if view == "summary" else "query-schema"
    return {
        "contract": BUSINESS_QUERY_SCHEMA_CONTRACT,
        "ok": True,
        "status": "ok",
        "command": "query-schema",
        "version": version,
        "query_layer": "business-declaration",
        "query_contract": BUSINESS_QUERY_CONTRACT,
        "input_shape": "business_declaration",
        "identity_projection": list(SELECTED_REQUIRED_RETURN_FIELDS),
        "return_scope": _query_return_scope_contract(),
        **_business_query_documentation(version, view, command),
        "sources": {
            "object_path": "--path-segment <one literal name> (repeat)",
            "exact_object_id": "--exact-id <canonical GUID>",
            "short_id_candidates": "--short-id <uint32> --short-id-kind <business-kind> --max-results <1..1000>",
            "common_kind": "--kind <closed business kind>",
            "custom_kind": "--custom-kind <user-facing type meaning>",
            "selected_native_kind": "--type-selection <Gateway-issued live type selection>",
            "search": "--search-text <literal text>",
            "query_id": "--query-id <canonical GUID>",
            "query_path": "--query-path-segment <one literal name> (repeat)",
        },
        "kind_semantics": {
            "all-sounds": "every Wwise Sound, including SFX and Voice",
            "sound": "alias of all-sounds; every Wwise Sound, including SFX and Voice",
            "sound-sfx": "only Sound objects whose source language is SFX",
            "sound-voice": "only Sound objects whose source language is not SFX",
        },
        "source_rules": {
            "selected_native_kind": {"discovery": "metadata types; copy the disclosed selection, including when a native name is too large to inline",
                "binding": "exact current native name, inventory, endpoint, build, session and 900-second expiry",
                "native_queryability": "getTypes membership does not prove WAQL type support; native errors are retained without alias inference or retry",
                "class_id_and_category": "optional catalog facts are not WAQL type names", "mutation_authority": False},
            "short_id": {"lookup": "Gateway-owned typed shortId predicate for 2021.1 and DialogueEvent; documented native from.id type codes for other 2022.1–2025.1 kinds; at most 65 candidate identities; 65 stops at an explicit 64-source resource boundary",
                         "kind_choices": ["event", "switch-group", "state-group", "effect", "soundbank", "bus", "aux-bus", "game-parameter", "trigger", "audio-device", "dialogue-event"],
                         "mapped_versions": ["2021.1", "2022.1", "2023.1", "2024.1", "2025.1"],
                         "native_type_code_versions": ["2022.1", "2023.1", "2024.1", "2025.1"],
                         "2021.1": "matching SDK shortId accessor and closed Wwise type spellings; no inferred numeric type code",
                         "combined_semantics": "Gateway resolves canonical GUID candidates before applying all requested predicates, relationships, outputs, platform and language",
                         "custom_fields": "requires exactly one resolved GUID; nonunique source requires selecting an exact GUID first",
                         "mutation_authority": False, "later_change": "select and verify canonical GUID through the exact-ID route"},
            "exactly_one_source": True,
            "common_kind_is_a_source": (
                "--kind is valid only when no path, id, search, or Query Editor "
                "source is present"
            ),
            "kind_filter_after_another_source": (
                "--predicate kind-is <business-kind>"
            ),
        },
        "predicates": {
            name: {"value_type": value_type}
            for name, (_field, _operator, value_type) in sorted(
                QUERY_BUSINESS_PREDICATES.items()
            )
        }
        | {
            QUERY_BUSINESS_KIND_PREDICATE: {
                "value_type": "business-kind",
                "choices": list(QUERY_BUSINESS_KINDS),
            }
        },
        "relationships": list(QUERY_BUSINESS_RELATIONSHIPS),
        "views": {
            "sound-routing-diagnostics": {
                "source": (
                    "one exact Sound GUID (--exact-id) OR one exact Sound path "
                    "built from repeated literal --path-segment names"
                ),
                "exact_object_bound": 1,
                "cannot_combine_with": [
                    "--include", "--include-related", "--include-field", "--include-override-source-value", "--include-local-reference", "--relationship", "--predicate", "--max-results",
                ],
                "additional_fields": {
                    "route": "a separate query-object for the same exact GUID or object path",
                    "omit_options": ["--view"],
                    "field_options": ["--include", "--include-related", "--include-field", "--include-override-source-value", "--include-local-reference"],
                },
                "automatic_outputs": [
                    "override-output",
                    "active-source",
                    "output-bus",
                ],
                "native_projection_owned_by_gateway": True,
            }
        },
        "relationship_presets": {
            "event-actions": {
                "source": "one exact Event path or GUID",
                "native_relationship": "children",
                "fixed_max_results": 100,
                "automatic_outputs": ["action-type", "target"],
            }
        },
        "continuation": {
            "subcommand": "query-object",
            "predicate": "--predicate <business-condition> <value>",
            "relationship": "--relationship <business-relationship>",
            "diagnostic_view": "--view <business-view>",
            "result_bound": f"--max-results <1..{MAX_QUERY_TAKE}>",
            "business_output": "--include <business-field> (repeat)",
        },
        "presentation_boundary": {
            "sort_or_group_complete_result": "agent-owned presentation",
            "advanced_required_only_when": (
                "server-side ordering, skip, distinct, regex, or another native "
                "construct changes which rows enter the bounded result"
            ),
        },
        "advanced_fallback": {
            "available": True,
            "disclose_with": f"{command} --advanced",
            "use_only_when": (
                "server-side query semantics require a read-only WAQL construct "
                "that the business declaration cannot express; final answer sorting "
                "or grouping does not qualify"
            ),
        },
    }
