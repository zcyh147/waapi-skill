"""Issue scoped handles for bounded object and plug-in type matches."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from .builders.metadata import parse_get_types_result
from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import BusinessHandleRegistry
from .canonical import canonical_sha256
from .dispatcher import WwiseDispatcher
from .gateway_draft_binding import _open_business_binding
from .gateway_draft_view import operation_draft_payload
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_response import dispatch_call_summary
from .gateway_schema_binding import operation_draft_schema_digest
from .gateway_transport import GatewayConnection
from .metadata_cache import GET_TYPES_URI as CACHE_GET_TYPES_URI
from .metadata_discovery import (
    MAX_METADATA_DISCOVERY_LIMIT,
    MAX_METADATA_DISCOVERY_QUERIES,
    MAX_METADATA_DISCOVERY_QUERY_CHARS,
    MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS,
)
from .operation_composer import operation_composer_digest
from .operation_drafts import OperationDraftBindingDrift


def dispatch_business_type_discovery(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    metadata_cached_read_call: Callable[..., Any],
) -> dict[str, Any]:
    """Issue opaque handles for bounded live object or plug-in type matches."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if not adapter.supports_type_discovery:
        raise GatewayInputError(
            f"Business type discovery is unavailable for {binding.record.operation}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    if raw_session is None:
        raise GatewayInputError(
            "Bind the exact object or parent before type discovery"
        )
    session = BusinessDeclarationSession.from_dict(raw_session)
    if binding.context != session.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the business declaration binding."
        )
    meanings = tuple(args.meanings)
    if (
        not 1 <= len(meanings) <= MAX_METADATA_DISCOVERY_QUERIES
        or any(
            not isinstance(value, str)
            or not value.strip()
            or len(value) > MAX_METADATA_DISCOVERY_QUERY_CHARS
            for value in meanings
        )
        or sum(len(value) for value in meanings)
        > MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS
    ):
        raise GatewayInputError("Business type meanings exceed their fixed bounds")
    read_call = metadata_cached_read_call(
        binding.read_call,
        connection=connection,
        version=detected_version,
        live_info=live_info,
        project=binding.project,
        state_dir=binding.state_dir,
    )
    try:
        rows = parse_get_types_result(read_call(CACHE_GET_TYPES_URI, {}, {}))
    except (TypeError, ValueError) as exc:
        raise GatewayResultShapeError(
            "Live object type discovery returned an invalid catalog.",
            details={"api": CACHE_GET_TYPES_URI, "requested_role": str(args.role),
                "required_result": "return array of native type metadata", "cause_type": type(exc).__name__,
                "selection_advanced": False},
            error_code="INVALID_METADATA_RESULT",
        ) from exc
    role = str(args.role)

    def role_matches(type_category: str) -> bool:
        category = type_category.casefold()
        if role == "source":
            return category == "source"
        if role in {"effect", "sink", "metadata", "conversion"}:
            return category == {"effect": "effect", "sink": "audiodevice", "metadata": "metadata", "conversion": "conversion"}[role]
        return category not in {"source", "effect", "audiodevice", "metadata", "conversion"}

    def score(meaning: str, *, name: str, category: str) -> int:
        query = meaning.strip().casefold()
        candidate = name.casefold()
        if query == candidate:
            return 1_000
        if query in candidate:
            return 700 + len(query)
        tokens = tuple(
            token
            for token in "".join(
                character if character.isalnum() else " "
                for character in query
            ).split()
            if token
        )
        searchable = f"{candidate} {category.casefold()}"
        matched = sum(token in searchable for token in tokens)
        return 100 * matched if matched and matched == len(tokens) else 0

    ranked: list[tuple[Any, list[str], int]] = []
    for row in rows:
        if not role_matches(row.type):
            continue
        scores = {
            meaning: score(meaning, name=row.name, category=row.type)
            for meaning in meanings
        }
        matched = [meaning for meaning in meanings if scores[meaning] > 0]
        if matched:
            ranked.append((row, matched, sum(scores.values())))
    ranked.sort(
        key=lambda item: (-item[2], item[0].name.casefold(), item[0].class_id)
    )
    selected = ranked[:MAX_METADATA_DISCOVERY_LIMIT]
    if not selected:
        raise GatewayInputError(
            "Live type discovery found no candidate compatible with this role"
        )
    catalog_digest = canonical_sha256(
        {"return": [row.as_dict() for row in rows]}
    )
    captured: list[Any] = []

    def bind(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        handles = BusinessHandleRegistry.from_dict(current.handles.as_dict())
        for row, _matched, _score in selected:
            captured.append(
                handles.bind_type(
                    class_id=row.class_id,
                    name=row.name,
                    type_category=row.type,
                    catalog_digest=catalog_digest,
                )
            )
        return current.with_handle_registry(handles)

    schema_digest = operation_draft_schema_digest(
        binding.record.operation,
        detected_version,
    )
    composer_digest = operation_composer_digest(
        binding.record.operation,
        detected_version,
    )
    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        context=binding.context,
        update=bind,
        event_type="handles.bound",
    )
    candidates = [
        {
            "handle": bound.handle,
            "label": bound.name,
            "role": role,
            "matched_meanings": list(selected[index][1]),
        }
        for index, bound in enumerate(captured)
    ]
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
            "type_candidates": candidates,
            "candidate_count": len(candidates),
            "selection_required": True,
            "selection_rule": "copy_one_returned_type_candidate.handle",
        }
    )
    return payload
