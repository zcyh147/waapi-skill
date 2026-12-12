"""Bind read-only discovery and preview metadata reuse to verified session identity."""

from __future__ import annotations

import argparse
import os
import stat
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .builders.common import SemanticValidationError
from .builders.metadata import (
    parse_get_property_info_result,
    parse_get_types_result,
    parse_property_and_reference_names_result,
)
from .gateway_config import (
    require_runtime_directory_outside_project,
    resolve_transaction_state_directory,
)
from .gateway_errors import GatewayInputError
from .gateway_transport import GatewayConnection
from .metadata_cache import (
    DurableMetadataCache,
    GET_PROPERTY_AND_REFERENCE_NAMES_URI,
    GET_PROPERTY_INFO_URI as CACHE_GET_PROPERTY_INFO_URI,
    GET_TYPES_URI as CACHE_GET_TYPES_URI,
    MetadataCacheError,
    MetadataCacheLookup,
    MetadataSessionIdentity,
    SessionMetadataCache,
)
from .metadata_catalog import (
    MetadataCatalogError,
    MetadataCatalogMissingError,
    ObjectTypeCatalogStore,
)
from .operation_contracts import OperationContractError


class GatewayMetadataReads:
    """Cache immutable reads for one Gateway instance and exact live session."""

    def __init__(self) -> None:
        self.session_cache = SessionMetadataCache()

    def cached_read(
        self,
        read_call: Callable[
            [str, Mapping[str, Any], Mapping[str, Any]],
            Mapping[str, Any],
        ],
        *,
        connection: GatewayConnection,
        version: str,
        live_info: Mapping[str, Any],
        project: Mapping[str, Any] | None,
        state_dir: Path | None,
        preparing_operation: bool = False,
    ) -> Callable[
        [str, Mapping[str, Any], Mapping[str, Any]],
        Mapping[str, Any],
    ]:
        """Memoize immutable metadata reads for one exact live Wwise session.

        The cache is never an authority for dynamic values.  Its identity binds the
        endpoint, Wwise build/schema/session/process, project, and packaged
        object-type catalog digest.  If any identity fact is unavailable, the
        gateway safely retains the uncached read path. Discovery may reuse durable
        class and GUID entries. Each Draft check and Preview starts an independent
        cache, so a discovery or earlier design cannot authorize a later change.
        """

        if project is None or not isinstance(state_dir, Path) or not state_dir.is_absolute():
            return read_call
        try:
            catalog = ObjectTypeCatalogStore().load(version)
            identity = MetadataSessionIdentity.from_live_context(
                endpoint=connection.url,
                live_info=live_info,
                project=project,
                resource_digest=catalog.resource_sha256,
            )
        except (
            MetadataCacheError,
            MetadataCatalogError,
            MetadataCatalogMissingError,
        ):
            return read_call
        try:
            durable_cache = None if preparing_operation else DurableMetadataCache(state_dir=state_dir)
        except MetadataCacheError:
            durable_cache = None
        preview_cache = SessionMetadataCache()

        def cached_read(
            uri: str,
            args: Mapping[str, Any],
            options: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            lookup = metadata_cache_lookup(uri, args=args, options=options)
            if lookup is None:
                return read_call(uri, args, options)
            hot_cache = (
                self.session_cache
                if not preparing_operation and lookup.durable_safe
                else preview_cache
            )
            cached = hot_cache.get(identity, lookup)
            if cached is not None:
                if not isinstance(cached, Mapping):  # pragma: no cover - cache invariant
                    raise OperationContractError(
                        "INVALID_METADATA_CACHE",
                        "A cached metadata result is not a JSON object.",
                        details={"uri": uri},
                    )
                return dict(cached)
            durable = (
                durable_cache.get(identity, lookup)
                if durable_cache is not None
                else None
            )
            if isinstance(durable, Mapping) and valid_metadata_cache_result(
                lookup,
                durable,
            ):
                try:
                    hot_cache.put(identity, lookup, durable)
                except MetadataCacheError:
                    pass
                return dict(durable)
            result = read_call(uri, args, options)
            if not valid_metadata_cache_result(lookup, result):
                return result
            try:
                hot_cache.put(identity, lookup, result)
            except MetadataCacheError:
                # Oversized or otherwise uncacheable results still remain valid
                # live evidence for this transaction; caching is only an
                # optimization and must not block the operation.
                pass
            else:
                if durable_cache is not None:
                    durable_cache.put(identity, lookup, result)
            return result

        return cached_read


def valid_metadata_cache_result(
    lookup: MetadataCacheLookup,
    result: Mapping[str, Any],
) -> bool:
    """Accept only parsed metadata successes into either cache layer."""

    try:
        if lookup.uri == CACHE_GET_TYPES_URI:
            return bool(parse_get_types_result(result))
        if lookup.uri == GET_PROPERTY_AND_REFERENCE_NAMES_URI:
            parse_property_and_reference_names_result(result)
            return True
        if lookup.uri == CACHE_GET_PROPERTY_INFO_URI:
            info = parse_get_property_info_result(result)
            return info.name == lookup.property_name
    except (SemanticValidationError, TypeError, ValueError):
        return False
    return False


def metadata_cache_lookup(
    uri: str,
    *,
    args: Mapping[str, Any],
    options: Mapping[str, Any],
) -> MetadataCacheLookup | None:
    """Translate only exact reviewed metadata calls into cache keys."""

    if options or not isinstance(args, Mapping):
        return None
    try:
        if uri == CACHE_GET_TYPES_URI and not args:
            return MetadataCacheLookup.types()
        if uri == GET_PROPERTY_AND_REFERENCE_NAMES_URI:
            if set(args) == {"classId"}:
                return MetadataCacheLookup.names(class_id=args["classId"])
            if set(args) == {"object"}:
                return MetadataCacheLookup.names(object_id=args["object"])
            return None
        if uri == CACHE_GET_PROPERTY_INFO_URI:
            if set(args) == {"classId", "property"}:
                # These class facts can authorize new GameParameter values.
                # Every discovery/check/Preview must consult current metadata.
                if args["property"] in {"Min", "Max", "BindToBuiltInParam"}:
                    return None
                return MetadataCacheLookup.property_info(
                    class_id=args["classId"],
                    property_name=args["property"],
                )
            if set(args) == {"object", "property"}:
                return MetadataCacheLookup.property_info(
                    object_id=args["object"],
                    property_name=args["property"],
                )
    except MetadataCacheError:
        return None
    return None


def prepare_read_only_metadata_cache_state_directory(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    project: Mapping[str, Any] | None,
) -> Path | None:
    """Best-effort durable-cache root for a read-only metadata command.

    Metadata discovery must remain usable when local state is unavailable.  It
    therefore creates only the external state root needed by
    :class:`DurableMetadataCache`; it never constructs a transaction store or
    turns a cache/configuration problem into a discovery failure.
    """

    if project is None:
        return None
    try:
        state_dir = resolve_transaction_state_directory(args, env=env)
        require_runtime_directory_outside_project(state_dir, project=project)
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        state_stat = state_dir.lstat()
    except (GatewayInputError, OSError):
        return None
    if (
        stat.S_ISLNK(state_stat.st_mode)
        or not stat.S_ISDIR(state_stat.st_mode)
        or (
            os.name != "nt"
            and bool(state_stat.st_mode & (stat.S_IWGRP | stat.S_IWOTH))
        )
    ):
        return None
    return state_dir


def metadata_call_evidence_projection(
    calls: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Keep metadata stdout bounded while pointing to complete dispatcher evidence."""

    return {
        "metadata_call_count": len(calls),
        "calls": [dict(calls[-1])] if calls else [],
        "metadata_evidence_scope": "all calls retained in dispatcher evidence directory",
    }
