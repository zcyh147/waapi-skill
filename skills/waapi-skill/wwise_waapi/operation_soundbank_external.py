"""Bind External Sources conversions and reject missing or unplanned output changes."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, TypeVar

from .builders.identity import ResolvedObject
from .host_paths import HostPathError, parse_relative_host_path
from .operation_contracts import (
    OperationContractError,
    ReadCall,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_object_reads import _read_object_id_rows
from .operation_readbacks import same_identity as _same_identity
from .operation_soundbank import SoundBankContractError, compare_artifact_trees
from .operation_soundbank_evidence import (
    _artifact_candidate_evidence,
    _read_named_type_rows,
    _resolved_waql_row,
)
from .operation_soundbank_project import _localize_soundbank_project_directory


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "soundbank.convertExternalSources": spec(
            "soundbank.convertExternalSources",
            "ak.wwise.core.soundbank.convertExternalSources",
            "soundbank",
            "Convert strict proven .wsources inputs into exact non-empty WEM artifacts under isolated per-platform output roots.",
            ("sources", "io_root"),
            argument_contract=_object_contract(
                ("sources", "io_root"),
                {
                    "sources": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 32,
                        "items": _object_contract(
                            ("input", "platform"),
                            {
                                "input": {"type": "string", "absoluteRegularFile": True},
                                "platform": {"type": "string", "minLength": 1},
                                "output": {"type": "string", "minLength": 1},
                            },
                            optional=("output",),
                        ),
                    },
                    "io_root": {"type": "string", "minLength": 1},
                },
            ),
            constraints=(
                "every .wsources document and WAV source is parsed and hashed before preview",
                "different platforms cannot share an output root and every derived .wem remains inside io_root",
                "execution rejects input, project, or output-tree drift; verification requires every exact WEM output and rejects partial success",
            ),
            supported_versions=("2022.1", "2023.1", "2024.1", "2025.1"),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user wants the connected Authoring project to convert existing .wsources manifests.",
                ),
                avoid_when=("The user explicitly requests WwiseConsole or CLI conversion.",),
                choose_instead=(
                    ("waapi.call", "explicit CLI intent selects the versioned ak.wwise.cli.convertExternalSource route"),
                ),
            ),
        ),
    }


def _external_source_output_settings(project_info: Mapping[str, Any], arguments: Mapping[str, Any], *,
        io_root: str, read: ReadCall) -> dict[str, Any]:
    """Bind the Project's platform-specific live property, including omission."""
    settings = {}
    for raw in arguments["sources"]:
        if "output" in raw:
            continue
        matches = [row for row in project_info["platforms"]
            if any(row.get(alias) == raw["platform"] for alias in ("id", "name", "baseName"))]
        if len(matches) != 1:
            continue  # The planner retains its exact platform-uniqueness error.
        platform = matches[0]
        if platform["id"] in settings:
            continue
        rows = _read_object_id_rows(project_info["id"],
            fields=["id", "@ExternalSourcesOutputPath"], platform=platform["id"], read=read)
        if (len(rows) != 1 or not _same_identity(rows[0].get("id"), project_info["id"])
                or not isinstance(rows[0].get("@ExternalSourcesOutputPath"), str)):
            raise OperationContractError("INVALID_READBACK", "Project ExternalSourcesOutputPath requires one exact platform-specific string readback.")
        value = rows[0]["@ExternalSourcesOutputPath"]
        if value:
            if any(token in value for token in ("$", "%")) or value.startswith("~"):
                raise OperationContractError("INVALID_PROJECT_CONTEXT", "External Sources output requires a literal owned project path.")
            effective = _localize_soundbank_project_directory(value,
                field="Project.ExternalSourcesOutputPath", project_root=Path(project_info["directories"]["root"]),
                io_root=Path(io_root))
            source = "live_Project_ExternalSourcesOutputPath"
        else:
            # The Core conversion definition documents this literal fallback;
            # it is independent of the configurable converted-media cache.
            name = platform["name"]
            try:
                segment = parse_relative_host_path(name)
            except HostPathError as exc:
                raise OperationContractError("INVALID_PROJECT_CONTEXT", "Default External Sources output needs one safe platform name.") from exc
            if len(segment.components) != 1 or name in {".", ".."}:
                raise OperationContractError("INVALID_PROJECT_CONTEXT", "Default External Sources output needs one safe platform name.")
            effective = Path(project_info["directories"]["root"]) / ".cache" / "ExternalSources" / name
            source = "documented_Core_project_cache_default"
        settings[platform["id"]] = {"raw_value": value, "effective_path": str(effective),
            "platform_id": platform["id"], "source": source}
    return {**project_info, "externalSourcesOutputPaths": settings}


def _resolve_external_source_conversions(
    plan: Mapping[str, Any],
    *,
    roles: dict[str, ResolvedObject],
    read: ReadCall,
) -> None:
    oracle = plan.get("oracle")
    names = oracle.get("explicit_conversion_names_require_live_resolution") if isinstance(oracle, Mapping) else None
    if not isinstance(names, list):
        return
    for index, name in enumerate(names):
        if not isinstance(name, str):
            raise OperationContractError("INVALID_PREVIEW", "External Source conversion name must be a string.")
        query, rows = _read_named_type_rows("Conversion", name, read=read, take=2)
        if len(rows) != 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "Every explicit External Sources Conversion setting must resolve live to exactly one object.",
                details={"name": name, "rows": rows},
            )
        roles[f"conversion[{index}]"] = _resolved_waql_row(query, rows[0])


def verify_outputs(*, closed_plan, before_snapshots, after_snapshots, check) -> None:
    raw_requests = closed_plan.get("requests")
    if not isinstance(raw_requests, list):
        raise OperationContractError("INVALID_PREVIEW", "External Sources output oracle is malformed.")
    allowed_by_root: dict[str, set[str]] = {}
    for request_index, raw_request in enumerate(raw_requests):
        if not isinstance(raw_request, Mapping):
            raise OperationContractError("INVALID_PREVIEW", "External Sources request oracle is malformed.")
        output_root = raw_request.get("output_root")
        outputs = raw_request.get("expected_outputs")
        if not isinstance(output_root, str) or not isinstance(outputs, list):
            raise OperationContractError("INVALID_PREVIEW", "External Sources output rows are malformed.")
        allowed = allowed_by_root.setdefault(str(Path(output_root).resolve(strict=False)), {"Wwise.dat"})
        for output_index, raw_output in enumerate(outputs):
            if not isinstance(raw_output, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "External Sources expected output is malformed.")
            absolute_path = raw_output.get("absolute_path")
            relative_path = raw_output.get("relative_path")
            evidence = _artifact_candidate_evidence(absolute_path, before_snapshots, after_snapshots)
            check(
                f"External Sources output {request_index}:{output_index} was created or modified and is non-empty",
                evidence.get("after_nonempty") is True and evidence.get("created_or_modified") is True,
                evidence,
            )
            if isinstance(relative_path, str):
                allowed.add(relative_path)
    for before, after in zip(before_snapshots, after_snapshots, strict=False):
        root = str(Path(str(before.get("root"))).resolve(strict=False))
        allowed = sorted(allowed_by_root.get(root, {"Wwise.dat"}))
        try:
            delta = compare_artifact_trees(
                before,
                after,
                allowed_relative_paths=allowed,
                require_expected_change=False,
                enforce_no_unexpected_changes=True,
            )
        except SoundBankContractError as exc:
            check(f"External Sources output tree {root} delta is closed", False, exc.as_dict())
        else:
            check(
                f"External Sources output tree {root} changed only at reviewed paths",
                bool(delta.get("verified")),
                delta,
            )
