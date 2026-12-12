"""Offline single- and multi-version envelopes for the object query views."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .builders.query import ADVANCED_QUERY_CONTRACT
from .gateway_config import resolve_catalog_versions
from .gateway_contracts import GATEWAY_RESULT_CONTRACT
from .object_query_schema import BUSINESS_QUERY_CONTRACT, query_business_schema_payload


def describe_query_schema(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    versions = resolve_catalog_versions(args, env=env)
    contracts = {
        version: query_business_schema_payload(
            version,
            advanced=args.advanced,
            output=args.output,
            view=args.schema_view or "summary",
        )
        for version in versions
    }
    if len(versions) == 1:
        return {
            **contracts[versions[0]],
            "offline": True,
            "versions": list(versions),
        }
    return {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": "ok",
        "command": "query-schema",
        "offline": True,
        "query_layer": (
            "advanced-native-waql" if args.advanced else "business-declaration"
        ),
        "query_contract": (
            ADVANCED_QUERY_CONTRACT if args.advanced else BUSINESS_QUERY_CONTRACT
        ),
        "versions": list(versions),
        "contracts": contracts,
    }
