"""Compact and detailed operation directories with version-specific routes."""

from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence

from .authoring_layout import LAYOUT_VERSIONS, layout_catalog_rows
from .authoring_layout_business import layout_business_catalog_rows
from .authoring_model_business import model_catalog_rows
from .capabilities import CapabilityCatalog
from .cli_console_business_contracts import cli_console_business_catalog_rows
from .core_business_contracts import core_business_catalog_rows
from .gateway_config import resolve_catalog_versions
from .gateway_contracts import GATEWAY_RESULT_CONTRACT
from .gateway_operation_schema import (
    composer_operation_projection,
    operation_composer_input_contract,
)
from .gateway_schema_binding import public_typed_contract
from .host_ui_debug_business_contracts import host_ui_debug_business_catalog_rows
from .media_build_business_contracts import media_build_business_catalog_rows
from .operation_registry import (
    BUSINESS_DECLARATION_INPUT_MODE,
    COMPOSER_INPUT_MODE,
    INLINE_TYPED_INPUT_MODE,
    list_operation_specs,
    operation_business_contract,
    operation_input_mode,
)
from .project_setting_business_contracts import project_setting_business_catalog_rows
from .runtime_inspection_business_contracts import runtime_inspection_business_catalog_rows
from .soundengine_business_contracts import soundengine_control_business_catalog_rows
from .source_control_business_contracts import source_control_business_catalog_rows
from .versions import SUPPORTED_WWISE_VERSION_KEYS


def discover_business_routes(
    business_rows: Sequence[Mapping[str, Any]], versions: Sequence[str],
) -> list[dict[str, Any]]:
    """Expose business adapters and closed fixed/zero-input routes, not wire schemas."""
    catalog = CapabilityCatalog()
    declared = {row["api"]: row for row in business_rows}
    rows: dict[str, dict[str, Any]] = {}
    for version in versions:
        for entry in catalog.authoring_ui_entries(version):
            if entry.item_type != "function" or entry.preferred_route == "unsupported_boundary":
                continue
            declaration = declared.get(entry.uri)
            if declaration is not None:
                if version not in declaration["supported_versions"]:
                    continue
                intent = declaration["intent"]
            else:
                # Named operations already have their own catalog section.
                if any(name != "waapi.call" for name in entry.transaction_operations):
                    continue
                if entry.preferred_route != "fixed_command":
                    if entry.preferred_route not in {"manifest_dispatch", "transaction_operation"}:
                        continue
                    if public_typed_contract(version, entry.uri).fields:
                        continue
                intent = entry.schema.get("description", entry.uri).split("\n", 1)[0]
            if entry.uri not in rows:
                rows[entry.uri] = {
                    "api": entry.uri,
                    "intent": intent,
                    "supported_versions": [],
                    "next_command": (
                        ["status"] if entry.uri == "ak.wwise.core.getInfo"
                        else ["request-schema", entry.uri]
                    ),
                    "host_surface_by_version": {},
                }
            rows[entry.uri]["supported_versions"].append(version)
            rows[entry.uri]["host_surface_by_version"][version] = (
                entry.host_surface or "live_host_checked"
            )
    for row in rows.values():
        surfaces = set(row["host_surface_by_version"].values())
        row["host_surface"] = next(iter(surfaces)) if len(surfaces) == 1 else "version_dependent"
        if len(surfaces) == 1:
            del row["host_surface_by_version"]
    return [rows[uri] for uri in sorted(rows)]


def list_gateway_operations(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    versions = (
        tuple(SUPPORTED_WWISE_VERSION_KEYS)
        if args.detail else resolve_catalog_versions(args, env=env)
    )
    operations: list[dict[str, Any]] = []
    for spec in list_operation_specs():
        if spec.name == "waapi.call" or not set(versions).intersection(spec.supported_versions):
            continue
        modes = {
            version: operation_input_mode(spec.name, version)
            for version in spec.supported_versions
        }
        if not args.detail:
            operations.append(
                {
                    "name": spec.name,
                    "summary": spec.summary,
                }
            )
            continue
        if BUSINESS_DECLARATION_INPUT_MODE in modes.values():
            projection = composer_operation_projection(spec, version=None)
            projection["input_modes_by_version"] = modes
            projection["business_contracts_by_version"] = {
                version: operation_business_contract(spec.name, version)
                for version, mode in modes.items()
                if mode == BUSINESS_DECLARATION_INPUT_MODE
            }
            operations.append(projection)
            continue
        if COMPOSER_INPUT_MODE not in modes.values():
            if INLINE_TYPED_INPUT_MODE in modes.values():
                projection = composer_operation_projection(spec, version=None)
                projection["input_modes_by_version"] = modes
                operations.append(projection)
            else:
                operations.append(spec.as_dict())
            continue
        projection = composer_operation_projection(spec, version=None)
        projection["composer_contracts_by_version"] = {
            version: operation_composer_input_contract(
                spec.name,
                version,
                inventory=True,
            )
            for version, mode in modes.items()
            if mode == COMPOSER_INPUT_MODE
        }
        operations.append(projection)
    request_schema_routes = list(
        (
            *layout_catalog_rows(),
            *layout_business_catalog_rows(),
            *model_catalog_rows(),
            *cli_console_business_catalog_rows(),
            *host_ui_debug_business_catalog_rows(),
            *core_business_catalog_rows(),
            *media_build_business_catalog_rows(),
            *runtime_inspection_business_catalog_rows(),
            *soundengine_control_business_catalog_rows(),
            *project_setting_business_catalog_rows(),
            *source_control_business_catalog_rows(),
        )
    )
    request_schema_routes = discover_business_routes(request_schema_routes, versions)
    payload = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": "ok",
        "command": "operations",
        "offline": True,
        "versions": list(versions),
        "host_scope": (
            "packaged Console plus reviewed Authoring routes; offline discovery "
            "does not prove live availability; live getInfo selects the host"
        ),
        "routing_precedence": {
            "primary_media_import": {
                "match_terms": [
                    "import media",
                    "reimport media",
                    "replace existing media",
                    "replace media source",
                    "导入媒体",
                    "重新导入",
                    "替换媒体",
                ],
                "choose": ["operation-schema", "audio.import"],
                "takes_precedence_over": [
                    "operation-schema",
                    "object.set",
                ],
                "rule": (
                    "a primary media import, reimport, or media "
                    "replacement uses audio.import even when it also "
                    "updates properties, references, Events, or Switch "
                    "assignments"
                ),
            },
            "explicit_cli_soundbank_generation": {
                "match_terms": [
                    "WwiseConsole",
                    "CLI",
                    "command-line",
                    "命令行",
                ],
                "choose": [
                    "request-schema",
                    "ak.wwise.cli.generateSoundbank",
                ],
                "takes_precedence_over": [
                    "operation-schema",
                    "soundbank.generate",
                ],
                "rule": (
                    "explicit command-line SoundBank generation uses the "
                    "exact reflected CLI URI"
                ),
            },
            "exact_authoring_ui_command_id": {
                "match_example": "SaveProject",
                "choose": ["operation-schema", "ui.commands.execute"],
                "takes_precedence_over": [
                    "request-schema",
                    "ak.wwise.core.project.save",
                ],
                "rule": (
                    "an exact CamelCase Wwise Authoring command ID named "
                    "by the user is not a generic connected-project action"
                ),
            },
            "single_existing_object_edit": {
                "choose_by_outcome": {
                    "rename": ["operation-schema", "object.setName"],
                    "notes": ["operation-schema", "object.setNotes"],
                    "scalar_property": [
                        "operation-schema",
                        "object.setProperty",
                    ],
                    "reference": [
                        "operation-schema",
                        "object.setReference",
                    ],
                },
                "takes_precedence_over": [
                    "operation-schema",
                    "object.set",
                ],
                "rule": (
                    "one existing object's one requested edit uses its "
                    "dedicated route; object.set is only for a larger "
                    "atomic outcome"
                ),
            },
        },
        "count": len(operations),
        "implemented_count": sum(
            spec.implemented is True
            for spec in list_operation_specs()
            if spec.name != "waapi.call" and set(versions).intersection(spec.supported_versions)
        ),
        "operations": operations,
        "request_schema_route_count": len(request_schema_routes),
        "request_schema_routes": request_schema_routes,
        "request_schema_command_template": ["request-schema", "<api>"],
        "detail_available": True,
        "selection_guidance": {
            "connected_project_save": {
                "choose": [
                    "request-schema",
                    "ak.wwise.core.project.save",
                ],
                "use_when": (
                    "the user asks to save the connected project without "
                    "naming a UI command ID"
                ),
                "never_substitute": [
                    "operation-schema",
                    "ui.commands.execute",
                ],
            },
            "game_parameter_creation": {
                "choose": ["operation-schema", "object.create"],
                "use_when": "the user asks to create a new Game Parameter, including its minimum, maximum and default value",
                "field_discovery": "discover GameParameter class fields Min, Max and InitialValue before declaring the new object",
                "never_substitute": ["ak.wwise.core.gameParameter.setRange"],
            },
            "game_parameter_range": {
                "choose": [
                    "request-schema",
                    "ak.wwise.core.gameParameter.setRange",
                ],
                "use_when": (
                    "the user asks to change one existing Game Parameter minimum and "
                    "maximum, with dependent-curve handling, on a version that exposes this route"
                ),
                "avoid_when": "creating a new parameter or setting its default InitialValue; setRange does neither",
                "never_substitute": [
                    "operation-schema",
                    "object.setProperty",
                    "object.set",
                ],
            },
            "profiler_data_capture": {
                "choose": [
                    "request-schema",
                    "ak.wwise.core.profiler.enableProfilerData",
                ],
                "use_when": (
                    "the user asks to enable or disable named Profiler "
                    "capture data"
                ),
                "never_guess_uri": True,
            },
            "runtime_event_action": {
                "choose": [
                    "request-schema",
                    "ak.soundengine.executeActionOnEvent",
                ],
                "use_when": (
                    "the user asks to stop, pause, resume, or break one "
                    "runtime Event"
                ),
                "never_substitute": [
                    "operation-schema",
                    "object.set",
                ],
            },
        },
    }
    if not args.detail:
        route_defaults = {
            "supported_versions": list(versions),
            "host_surface": "wwise-console",
        }
        namespace_defaults = {"ak.wwise.ui.layout.": {"host_surface": "wwise-authoring",
            "supported_versions": [version for version in versions if version in LAYOUT_VERSIONS]},
            "ak.wwise.ui.": {"host_surface": "wwise-authoring"},
            "ak.soundengine.": {"intent": "perform one closed SoundEngine runtime business operation"},
            "ak.wwise.core.profiler.": {"intent": "read bounded Profiler state from a named time position and result view",
                "host_requirement": "wwise-console-or-authoring"},
            "ak.wwise.core.remote.": {"intent": "connect Authoring to one exact remote runtime or Profiler capture",
                "host_requirement": "wwise-authoring"},
            "ak.wwise.core.transport.": {"intent": "create, inspect, or control a versioned audition transport",
                "host_requirement": "wwise-authoring"}}
        for prefix, defaults in namespace_defaults.items():
            # Inheritance must not invent optional fields on routes whose
            # full catalog row omitted them.
            matching_rows = [row for row in request_schema_routes if row["api"].startswith(prefix)]
            for key in tuple(defaults):
                if any(key not in row for row in matching_rows):
                    defaults.pop(key)
        def defaults_for_route(api: str) -> dict[str, Any]:
            matching = [prefix for prefix in namespace_defaults if api.startswith(prefix)]
            return {**route_defaults, **(namespace_defaults[max(matching, key=len)] if matching else {})}
        payload["request_schema_routes"] = [
            {
                key: value
                for key, value in row.items()
                if not (
                    (key in defaults_for_route(row["api"]) and value == defaults_for_route(row["api"])[key])
                    or (
                        key == "next_command"
                        and value == ["request-schema", row["api"]]
                    )
                )
            }
            for row in request_schema_routes
        ]
        payload["operation_schema_command_template"] = [
            "operation-schema", "<name>",
        ]
        payload["request_schema_route_defaults"] = route_defaults
        payload["request_schema_route_defaults_by_namespace"] = namespace_defaults
        payload["directory_reading"] = (
            "Rows inherit request_schema_route_defaults, then longest-prefix "
            "request_schema_route_defaults_by_namespace; row fields override. "
            "Use row next_command when present. Otherwise replace only <name> in "
            "operation_schema_command_template or <api> in request_schema_command_template "
            "with the selected name/api. Static schema templates are not typed continuations; "
            "copy typed continuations exactly as instructed."
        )
    return payload
