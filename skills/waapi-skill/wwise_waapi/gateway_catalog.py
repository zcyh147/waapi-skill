"""Offline native inventory, execution profiles and packaged object type discovery."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .capabilities import CapabilityCatalog, CapabilityNotFoundError
from .execution_contracts import AUTHORING_UI_EXECUTION_PROFILE, CONSOLE_EXECUTION_PROFILE
from .gateway_config import resolve_catalog_versions
from .gateway_contracts import GATEWAY_RESULT_CONTRACT
from .gateway_errors import GatewayInputError
from .metadata_catalog import (
    MAX_OBJECT_TYPE_SEARCH_RESULTS,
    MetadataCatalogError,
    MetadataCatalogMissingError,
    ObjectTypeCatalogStore,
)
from .native_catalog import NATIVE_CATALOG_ROOT, load_native_catalog, native_capability


def list_native_capabilities(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    versions = resolve_catalog_versions(args, env=env)
    if args.limit < 0 or args.offset < 0:
        raise GatewayInputError("--limit and --offset must be zero or greater")
    selected = []
    summaries = {}
    for version in versions:
        native = load_native_catalog(version, args.native_host, root=NATIVE_CATALOG_ROOT)
        summaries[version] = {"functions": len(native["functions"]), "topics": len(native["topics"]), "schema_count": len(native["schemas"]), "evidence_kind": "reflection_only", "build": native["provenance"]["build"], "content_sha256": native["content_sha256"]}
        execution_profile = AUTHORING_UI_EXECUTION_PROFILE if args.native_host == "wwise-authoring" else CONSOLE_EXECUTION_PROFILE
        execution_records = {entry.uri: entry for entry in CapabilityCatalog().entries_for_profile(version, profile=execution_profile)}
        for uri in sorted(native["schemas"]):
            row = native_capability(native, uri, compact=not args.detail, execution_records=execution_records)
            if args.item_type and row["item_type"] != args.item_type:
                continue
            if args.query and args.query.casefold() not in uri.casefold():
                continue
            if args.category and row.get("category") != args.category:
                continue
            if args.family and row["interface"].get("semantic_family") != args.family:
                continue
            if args.route and row["interface"].get("preferred_route") != args.route:
                continue
            selected.append(row)
    visible = [] if args.summary_only else selected[args.offset:args.offset + args.limit] if args.limit else selected[args.offset:]
    more = not args.summary_only and args.offset + len(visible) < len(selected)
    continuation = None
    if more:
        next_argv = ([] if args.all_versions else ["--version", versions[0]]) + ["capabilities", "--native-host", args.native_host, "--limit", str(args.limit), "--offset", str(args.offset + len(visible))]
        if args.all_versions:
            next_argv.append("--all-versions")
        for flag, value in (("--item-type", args.item_type), ("--query", args.query), ("--category", args.category), ("--family", args.family), ("--route", args.route)):
            if value:
                next_argv.extend([flag, value])
        if args.detail:
            next_argv.append("--detail")
        continuation = {"gateway_argv": next_argv}
    return {"contract": GATEWAY_RESULT_CONTRACT, "ok": True, "status": "ok", "command": "capabilities", "offline": True, "native_host": args.native_host, "versions": list(versions), "summary": summaries, "match_count": len(selected), "returned_count": len(visible), "truncated": more, "capabilities": visible, "continuation": continuation}


def describe_native_capability(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    versions = resolve_catalog_versions(args, env=env)
    availability = {}
    for version in versions:
        native = load_native_catalog(version, args.native_host, root=NATIVE_CATALOG_ROOT)
        present = args.api in native["functions"] or args.api in native["topics"]
        availability[version] = {"available": present, **({"capability": native_capability(native, args.api, full_schema=args.full_schema)} if present else {"status": "absent_from_attested_native_inventory", "fallback_allowed": False})}
    return {"contract": GATEWAY_RESULT_CONTRACT, "ok": True, "status": "ok", "command": "describe", "offline": True, "native_host": args.native_host, "versions": list(versions), "api": args.api, "availability": availability}


def list_capabilities(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    catalog = CapabilityCatalog()
    versions = resolve_catalog_versions(args, env=env)
    profile = args.profile
    if args.limit < 0 or args.offset < 0:
        raise GatewayInputError("--limit and --offset must be zero or greater")
    selected = []
    for version in versions:
        selected.extend(
            catalog.select_for_profile(
                version,
                profile=profile,
                category=args.category,
                item_type=args.item_type,
                semantic_family=args.family,
                preferred_route=args.route,
                query=args.query,
            )
        )
    total_matches = len(selected)
    visible = selected[args.offset:args.offset + args.limit] if args.limit else selected[args.offset:]
    payload: dict[str, Any] = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": "ok",
        "command": "capabilities",
        "offline": True,
        "profile": profile,
        "versions": list(versions),
        "summary": catalog.summary_for_profile(
            versions,
            profile=profile,
        ),
        "filters": {
            "profile": profile,
            "category": args.category,
            "item_type": args.item_type,
            "semantic_family": args.family,
            "preferred_route": args.route,
            "query": args.query,
        },
        "match_count": total_matches,
        "returned_count": 0 if args.summary_only else len(visible),
        "truncated": (not args.summary_only) and args.offset + len(visible) < total_matches,
    }
    if not args.summary_only:
        payload["capabilities"] = [
            entry.as_dict(detail=False) if args.detail else entry.as_compact_dict()
            for entry in visible
        ]
    return payload


def describe_capability(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    catalog = CapabilityCatalog()
    versions = resolve_catalog_versions(args, env=env)
    profile = args.profile
    availability: dict[str, Any] = {}
    found = 0
    for version in versions:
        try:
            entry = catalog.describe_for_profile(
                version,
                args.api,
                profile=profile,
            )
        except CapabilityNotFoundError:
            availability[version] = {
                "available": False,
                "status": "absent_from_version_manifest",
                "fallback_allowed": False,
            }
        else:
            found += 1
            version_row: dict[str, Any] = {
                "available": True,
                "capability": entry.as_dict(detail=bool(args.full_schema)),
            }
            availability[version] = version_row
    if found == 0:
        raise CapabilityNotFoundError(
            f"WAAPI URI {args.api!r} is not reflected by requested versions: {', '.join(versions)}"
        )
    return {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": "ok",
        "command": "describe",
        "offline": True,
        "profile": profile,
        "api": args.api,
        "versions": list(versions),
        "schema_detail": "full" if args.full_schema else "summary",
        "availability": availability,
    }


def list_object_types(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    if (
        isinstance(args.limit, bool)
        or not isinstance(args.limit, int)
        or not 1 <= args.limit <= MAX_OBJECT_TYPE_SEARCH_RESULTS
    ):
        raise GatewayInputError(
            "object-types --limit must be an integer from 1 to "
            f"{MAX_OBJECT_TYPE_SEARCH_RESULTS}"
        )
    if args.summary_only and (
        args.query is not None or args.object_type is not None
    ):
        raise GatewayInputError(
            "object-types --summary-only cannot be combined with "
            "--query or --object-type because summary counts describe the "
            "complete packaged catalog"
        )
    versions = resolve_catalog_versions(args, env=env)
    store = ObjectTypeCatalogStore()
    catalogs: dict[str, Any] = {}
    total_matches = 0
    total_returned = 0
    for version in versions:
        try:
            catalog = store.load(version)
            matches = (
                ()
                if args.summary_only
                else catalog.search(
                    args.query,
                    object_type=args.object_type,
                    limit=args.limit,
                )
            )
        except (MetadataCatalogError, MetadataCatalogMissingError) as exc:
            raise GatewayInputError(
                f"Packaged object-type metadata is invalid for Wwise "
                f"{version}: {exc}"
            ) from exc
        if args.summary_only:
            match_count: int | None = None
            returned = 0
        else:
            # ``search`` deliberately returns a bounded page.  Report
            # whether the page is full without loading the complete
            # catalog into the agent response.
            match_count = len(matches)
            returned = len(matches)
            total_matches += match_count
            total_returned += returned
        row: dict[str, Any] = {
            **catalog.as_summary(),
            "filters": {
                "query": args.query,
                "object_type": args.object_type,
            },
            "returned_count": returned,
        }
        if match_count is not None:
            row["match_count_in_bounded_page"] = match_count
            row["page_full"] = match_count == args.limit
            row["types"] = [record.as_dict() for record in matches]
        catalogs[version] = row
    return {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": "ok",
        "command": "object-types",
        "offline": True,
        "versions": list(versions),
        "summary_only": bool(args.summary_only),
        "returned_count": total_returned,
        "match_count_in_bounded_pages": total_matches,
        "catalogs": catalogs,
    }
