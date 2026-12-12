"""Validate metadata scopes, selections and versioned attenuation roles before connecting."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .builders.common import ManifestSchemaLoader
from .business_declarations import resolve_semantic_kind
from .gateway_config import resolve_catalog_versions
from .gateway_errors import BusinessFieldInputError, GatewayInputError
from .gateway_identity import _business_object_path_from_segments, _canonical_guid
from .metadata_discovery import (
    DEFAULT_METADATA_DISCOVERY_LIMIT,
    MAX_METADATA_DISCOVERY_NAME_CHARS,
    MAX_METADATA_DISCOVERY_QUERIES,
    MAX_METADATA_DISCOVERY_QUERY_CHARS,
    MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS,
)
from .object_query_schema import QUERY_FIXED_KIND_TYPES


MAX_METADATA_PLATFORM_NAME_CHARS = 256
METADATA_CURVE_ROLES: Mapping[str, str] = {
    "volume-dry": "VolumeDryUsage",
    "game-defined-aux-send-volume": "VolumeWetGameUsage",
    "user-defined-aux-send-volume": "VolumeWetUserUsage",
    "low-pass-filter": "LowPassFilterUsage",
    "high-pass-filter": "HighPassFilterUsage",
    "spread": "SpreadUsage",
    "focus": "FocusUsage",
    "obstruction-volume": "ObstructionVolumeUsage",
    "obstruction-low-pass-filter": "ObstructionLPFUsage",
    "obstruction-high-pass-filter": "ObstructionHPFUsage",
    "occlusion-volume": "OcclusionVolumeUsage",
    "occlusion-low-pass-filter": "OcclusionLPFUsage",
    "occlusion-high-pass-filter": "OcclusionHPFUsage",
    "diffraction-volume": "DiffractionVolumeUsage",
    "diffraction-low-pass-filter": "DiffractionLPFUsage",
    "diffraction-high-pass-filter": "DiffractionHPFUsage",
    "transmission-volume": "TransmissionVolumeUsage",
    "transmission-low-pass-filter": "TransmissionLPFUsage",
    "transmission-high-pass-filter": "TransmissionHPFUsage",
    # GET's 2025 reflection names DualShelf/DSF; SET names HighShelf/HSF.
    # These are read meanings only, with no implied setter equivalence.
    "dual-shelf": "DualShelfUsage",
    "obstruction-dual-shelf": "ObstructionDSFUsage",
    "occlusion-dual-shelf": "OcclusionDSFUsage",
    "diffraction-dual-shelf": "DiffractionDSFUsage",
    "transmission-dual-shelf": "TransmissionDSFUsage",
}


def metadata_attenuation_curve_roles(version: str) -> dict[str, str]:
    """Bind read meanings to the exact getter reflection, independently of SET."""
    schema = ManifestSchemaLoader().schema_for(
        "ak.wwise.core.object.getAttenuationCurve", version)
    native_choices = schema["argsSchema"]["properties"]["curveType"]["enum"]
    if set(native_choices) - set(METADATA_CURVE_ROLES.values()):
        raise GatewayInputError("The attenuation read contract has an unmapped reflected curve role")
    return {role: native for role, native in METADATA_CURVE_ROLES.items()
            if native in native_choices}


def preflight_metadata_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Compile business metadata scope and meaning into fixed live reads."""

    path_segments = getattr(args, "metadata_path_segments", None)
    semantic_kind = getattr(args, "metadata_semantic_kind", None)
    custom_kind_meaning = getattr(args, "metadata_custom_kind_meaning", None)
    exact_id = getattr(args, "metadata_exact_id", None)
    type_selection = getattr(args, "metadata_type_selection", None)
    meanings = list(getattr(args, "metadata_meanings", None) or ())
    if path_segments:
        args.object = _business_object_path_from_segments(path_segments)
    if semantic_kind is not None:
        (version,) = resolve_catalog_versions(args, env=env)
        if semantic_kind in QUERY_FIXED_KIND_TYPES:
            args.object_type = QUERY_FIXED_KIND_TYPES[semantic_kind]
        else:
            args.object_type = resolve_semantic_kind(
                semantic_kind,
                version=version,
            ).metadata_object_type
    if custom_kind_meaning is not None and (
        not isinstance(custom_kind_meaning, str)
        or not custom_kind_meaning
        or custom_kind_meaning != custom_kind_meaning.strip()
        or len(custom_kind_meaning) > MAX_METADATA_DISCOVERY_NAME_CHARS
    ):
        raise GatewayInputError(
            "metadata --custom-kind must be one bounded, trimmed user-facing meaning"
        )
    if exact_id is not None:
        if not _canonical_guid(exact_id):
            raise GatewayInputError("metadata --exact-id must be a canonical GUID")
        args.object = exact_id
    args.queries = meanings or None
    args.limit = DEFAULT_METADATA_DISCOVERY_LIMIT
    args.detail = False

    if (args.detail_page is not None or args.detail_view != "raw" or args.detail_item is not None) and args.operation not in {"detail", "media-pool-fields", "types"}:
        raise GatewayInputError("metadata --detail-page requires detail --selection")
    if args.detail_item is not None and (args.detail_view == "raw" or args.detail_item < 0):
        raise GatewayInputError("metadata --detail-item requires a nonnegative typed choices/dependencies item index")

    if args.operation in {"types", "media-pool-fields"}:
        if args.operation == "types" and args.selection is not None and meanings:
            raise GatewayInputError("metadata types --selection cannot also filter the inventory with --meaning")
        if args.operation == "media-pool-fields" and resolve_catalog_versions(args, env=env) != ("2025.1",):
            raise GatewayInputError("Media Pool field discovery requires the Wwise 2025.1 contract")
        if (
            path_segments
            or semantic_kind is not None
            or custom_kind_meaning is not None
            or exact_id is not None
            or type_selection is not None
            or args.platform
            or args.curve_role
        ):
            raise GatewayInputError(f"metadata {args.operation} accepts no business input")
        if (not 1 <= args.page_size <= 64
                or args.selection is not None and args.page is not None
                or args.detail_page is not None and args.selection is None
                or args.detail_view != "raw" or args.detail_item is not None):
            raise GatewayInputError(f"metadata {args.operation} requires --page-size 1..64 and compatible paging/selection inputs")
        if len(meanings) > MAX_METADATA_DISCOVERY_QUERIES or any(
            not meaning.strip() or meaning != meaning.strip()
            or len(meaning) > MAX_METADATA_DISCOVERY_QUERY_CHARS for meaning in meanings
        ) or sum(map(len, meanings)) > MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS:
            raise GatewayInputError(f"metadata {args.operation} --meaning must contain bounded, trimmed lexical filters")
        return

    selected_property_state = args.operation == "property-state" and args.selection is not None
    if args.operation in {"discover", "property-state"} and not selected_property_state:
        if not 1 <= len(meanings) <= MAX_METADATA_DISCOVERY_QUERIES:
            raise GatewayInputError(
                f"metadata {args.operation} requires 1.."
                f"{MAX_METADATA_DISCOVERY_QUERIES} --meaning values"
            )
        total_chars = 0
        seen: set[str] = set()
        for meaning in meanings:
            if (
                not isinstance(meaning, str)
                or not meaning.strip()
                or meaning != meaning.strip()
                or len(meaning) > MAX_METADATA_DISCOVERY_QUERY_CHARS
            ):
                raise GatewayInputError(
                    "each metadata --meaning must be non-empty, trimmed, and "
                    f"contain at most {MAX_METADATA_DISCOVERY_QUERY_CHARS} characters"
                )
            total_chars += len(meaning)
            folded = " ".join(meaning.split()).casefold()
            if folded in seen:
                raise GatewayInputError("metadata --meaning values must be distinct")
            seen.add(folded)
        if total_chars > MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS:
            raise GatewayInputError(
                "metadata meaning text exceeds the combined "
                f"{MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS}-character limit"
            )

    if args.operation in {"list", "detail"}:
        if meanings or args.platform or args.curve_role:
            raise GatewayInputError("metadata list/detail accepts only a scope and pagination/selection")
        if not 1 <= args.page_size <= 64:
            raise GatewayInputError("metadata --page-size must be 1..64")
        if (args.operation == "detail") != (args.selection is not None) or (args.selection and args.page):
            raise GatewayInputError("metadata detail requires --selection; metadata list accepts --page")
    elif args.page or (args.selection and not selected_property_state) or args.page_size != 20:
        raise GatewayInputError("metadata pagination requires list/detail; exact field selection also permits property-state")

    if args.operation in {"discover", "list", "detail"}:
        if sum(
            value is not None
            for value in (path_segments, semantic_kind, custom_kind_meaning, exact_id, type_selection)
        ) != 1:
            raise GatewayInputError(
                "metadata discover requires exactly one --path-segment, --kind, "
                "--custom-kind, or --exact-id scope"
            )
        if args.platform is not None or args.curve_role is not None:
            raise GatewayInputError(
                "metadata discover does not accept --platform or --curve-role"
            )
        if type_selection is not None and args.operation not in {"list", "detail"}:
            raise GatewayInputError("metadata --type-selection requires list or detail")
        return

    if args.operation == "property-state":
        if (
            (path_segments is None) == (exact_id is None)
            or semantic_kind is not None
            or custom_kind_meaning is not None
            or type_selection is not None
        ):
            raise GatewayInputError(
                "metadata property-state requires one object --path-segment or "
                "--exact-id scope"
            )
        if not ((args.selection is not None and not meanings) or (args.selection is None and len(meanings) == 1)):
            raise GatewayInputError(
                "metadata property-state requires exactly one --meaning or copied --selection"
            )
        args.platform = validate_metadata_platform_name(args.platform)
        if args.curve_role is not None:
            raise GatewayInputError(
                "metadata property-state does not accept --curve-role"
            )
        return

    if args.operation == "attenuation":
        if (
            (path_segments is None) == (exact_id is None)
            or semantic_kind is not None
            or custom_kind_meaning is not None
        ):
            raise GatewayInputError(
                "metadata attenuation requires one object --path-segment or "
                "--exact-id scope"
            )
        if meanings:
            raise GatewayInputError("metadata attenuation does not accept --meaning")
        (version,) = resolve_catalog_versions(args, env=env)
        curve_roles = metadata_attenuation_curve_roles(version)
        if args.curve_role not in curve_roles:
            raise BusinessFieldInputError(
                "metadata attenuation requires a --curve-role disclosed for the configured Wwise version",
                details={"version": version, "field": "curve_role", "choices": list(curve_roles),
                         "next_command": ["request-schema", "ak.wwise.core.object.getAttenuationCurve"]},
            )
        args.curve_type = curve_roles[args.curve_role]
        if args.platform is not None:
            args.platform = validate_metadata_platform_name(args.platform)
        return

    raise GatewayInputError(f"unsupported metadata operation: {args.operation}")


def validate_metadata_platform_name(value: Any) -> str:
    """Return one exact bounded project-platform name before live dispatch."""

    invalid = (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > MAX_METADATA_PLATFORM_NAME_CHARS
        or any(
            ord(character) < 32
            or ord(character) == 127
            or character in {"\u2028", "\u2029"}
            for character in value
        )
    )
    try:
        value.encode("utf-8") if isinstance(value, str) else None
    except UnicodeEncodeError:
        invalid = True
    if invalid:
        raise GatewayInputError(
            "metadata requires one bounded, trimmed, control-free --platform "
            f"name of at most {MAX_METADATA_PLATFORM_NAME_CHARS} characters"
        )
    return value
