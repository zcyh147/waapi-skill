"""Closed Original file reference matching for Wwise 2025.1."""

from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence

from . import gateway_dispatch
from .builders.query import MAX_QUERY_TAKE, build_object_get_query
from .dispatcher import WwiseDispatcher
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_identity import _canonical_guid, _canonical_wwise_path
from .gateway_response import dispatch_call_summary, strict_object_get_rows
from .gateway_transport import GatewayConnection
from .host_paths import host_path_comparison_key


ORIGINAL_FILE_REFERENCE_MATCH_CONTRACT = (
    "waapi-skill.original-file-reference-match/v1"
)
ORIGINAL_FILE_REFERENCE_MATCH_VERSION = "2025.1"
ORIGINAL_FILE_REFERENCE_MATCH_TYPE = "AudioFileSource"
ORIGINAL_FILE_REFERENCE_RETURN_FIELDS = ("id", "path", "originalFilePath")
MAX_ORIGINAL_FILE_PATH_CANDIDATES = 64
MAX_ORIGINAL_FILE_PATH_BYTES = 1024
MAX_ORIGINAL_FILE_REFERENCE_PATH_BYTES = 512
MAX_ORIGINAL_FILE_REFERENCE_DETAILS_PER_CANDIDATE = 4
MAX_ORIGINAL_FILE_REFERENCE_DETAILS = (
    MAX_ORIGINAL_FILE_PATH_CANDIDATES
    * MAX_ORIGINAL_FILE_REFERENCE_DETAILS_PER_CANDIDATE
)


def original_file_reference_match_requested(args: argparse.Namespace) -> bool:
    """Return whether the caller selected the closed candidate-match mode."""

    return bool(getattr(args, "match_original_file_paths", None))


def validate_original_file_reference_match_input(
    args: argparse.Namespace,
    *,
    version: str,
) -> None:
    """Bind candidate matching to one reviewed, complete object.get request."""

    if version != ORIGINAL_FILE_REFERENCE_MATCH_VERSION:
        raise GatewayInputError(
            "--match-original-file-path is currently supported only for Wwise "
            f"{ORIGINAL_FILE_REFERENCE_MATCH_VERSION}"
        )
    if any(
        (
            args.path is not None,
            args.object_id is not None,
            args.object_type is not None,
            getattr(args, "custom_kind_meaning", None) is not None,
            getattr(args, "query_type_selection", None) is not None,
            args.search is not None,
            args.query is not None,
        )
    ):
        raise GatewayInputError(
            "--match-original-file-path owns its Audio File Source query and "
            "cannot be combined with another query source"
        )
    if args.where or args.query_field_conditions:
        raise GatewayInputError(
            "--match-original-file-path owns its fixed query and cannot be combined with predicates or --where-field"
        )
    if args.select:
        raise GatewayInputError(
            "--match-original-file-path cannot be combined with --relationship"
        )
    if args.all_results:
        raise GatewayInputError(
            "--match-original-file-path cannot be combined with --all-results"
        )
    if args.max_results != MAX_QUERY_TAKE:
        raise GatewayInputError(
            "--match-original-file-path requires exactly "
            f"--max-results {MAX_QUERY_TAKE}"
        )
    normalized_original_file_candidates(args)


def normalized_original_file_candidates(
    args: argparse.Namespace,
) -> list[tuple[str, tuple[str, ...]]]:
    """Validate, normalize, and de-duplicate candidate paths in caller order."""

    raw_candidates = tuple(getattr(args, "match_original_file_paths", None) or ())
    if not 1 <= len(raw_candidates) <= MAX_ORIGINAL_FILE_PATH_CANDIDATES:
        raise GatewayInputError(
            "--match-original-file-path must be repeated between 1 and "
            f"{MAX_ORIGINAL_FILE_PATH_CANDIDATES} times"
        )
    candidates: list[tuple[str, tuple[str, ...]]] = []
    seen: dict[tuple[str, ...], int] = {}
    for index, raw_path in enumerate(raw_candidates):
        try:
            key = normalize_original_file_system_path(raw_path)
        except ValueError as exc:
            raise GatewayInputError(
                f"--match-original-file-path value {index + 1} is invalid: {exc}"
            ) from exc
        previous = seen.get(key)
        if previous is not None:
            raise GatewayInputError(
                "--match-original-file-path values must remain unique after "
                f"normalization; values {previous + 1} and {index + 1} collide"
            )
        seen[key] = index
        candidates.append((raw_path, key))
    return candidates


def normalize_original_file_system_path(value: Any) -> tuple[str, ...]:
    """Return a lexical comparison key for one absolute native or drive path."""

    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("expected a nonempty absolute path without outer whitespace")
    try:
        encoded_size = len(value.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ValueError("path is not valid UTF-8 text") from exc
    if encoded_size > MAX_ORIGINAL_FILE_PATH_BYTES:
        raise ValueError(
            f"path exceeds the {MAX_ORIGINAL_FILE_PATH_BYTES}-byte limit"
        )
    if any(
        ord(character) < 32
        or ord(character) == 127
        or character in {"\u2028", "\u2029"}
        for character in value
    ):
        raise ValueError("path contains a control character")

    return host_path_comparison_key(value)


def dispatch_original_file_reference_match(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Match a closed candidate set against one complete AudioFileSource scan."""

    validate_original_file_reference_match_input(args, version=detected_version)
    candidates = normalized_original_file_candidates(args)
    preview = build_object_get_query(
        type=ORIGINAL_FILE_REFERENCE_MATCH_TYPE,
        take=MAX_QUERY_TAKE,
        return_fields=ORIGINAL_FILE_REFERENCE_RETURN_FIELDS,
        version=detected_version,
        platform=args.query_platform,
        language=args.query_language,
    )
    envelope = preview.envelope
    result = gateway_dispatch.dispatch(
        dispatcher,
        envelope.uri,
        connection=connection,
        version=detected_version,
        args=envelope.args,
        options=envelope.options,
    )
    query_bound = {
        "mode": "take",
        "value": MAX_QUERY_TAKE,
        "source": "original-file-reference-match-fixed",
    }
    base: dict[str, Any] = {
        **common,
        "semantic_preview": preview.as_dict(),
        "query_bound": query_bound,
        "call": dispatch_call_summary(result),
    }
    if not result.get("ok"):
        return {
            "ok": False,
            "status": "error",
            **base,
            "original_file_reference_match": original_file_reference_match_audit(
                status="not_applied",
                candidate_count=len(candidates),
            ),
        }

    rows = strict_object_get_rows(
        result,
        command="query-object original-file reference match",
        maximum_rows=MAX_QUERY_TAKE,
        required_string_fields=ORIGINAL_FILE_REFERENCE_RETURN_FIELDS,
        error_code="INVALID_ORIGINAL_FILE_REFERENCE_RESULT",
    )
    matches = index_original_file_reference_rows(
        rows,
        candidates=candidates,
        evidence_path=result.get("evidence_path"),
    )
    reference_count = sum(len(values) for values in matches.values())
    referenced_candidate_count = sum(bool(values) for values in matches.values())

    if len(rows) == MAX_QUERY_TAKE:
        return {
            "ok": False,
            "status": "incomplete_boundary",
            **base,
            "error_code": "ORIGINAL_FILE_REFERENCE_SCAN_INCOMPLETE",
            "message": (
                "The AudioFileSource response reached take 1000, so candidate "
                "reference classifications cannot be proven complete."
            ),
            "details": {
                "scan_count": len(rows),
                "scan_take": MAX_QUERY_TAKE,
                "evidence_path": result.get("evidence_path"),
            },
            "original_file_reference_match": original_file_reference_match_audit(
                status="scan_limit_reached",
                candidate_count=len(candidates),
                scan_count=len(rows),
                scan_complete=False,
            ),
        }

    candidate_results: list[dict[str, Any]] = []
    returned_reference_detail_count = 0
    for original_path, key in candidates:
        references = sorted(
            matches[key],
            key=lambda reference: (
                reference["path"].casefold(),
                reference["id"].casefold(),
            ),
        )
        returned_references = references[
            :MAX_ORIGINAL_FILE_REFERENCE_DETAILS_PER_CANDIDATE
        ]
        returned_reference_detail_count += len(returned_references)
        candidate_results.append(
            {
                "originalFilePath": original_path,
                "classification": "referenced" if references else "unreferenced",
                "reference_count": len(references),
                "references": returned_references,
                "references_truncated": (
                    len(references)
                    > MAX_ORIGINAL_FILE_REFERENCE_DETAILS_PER_CANDIDATE
                ),
            }
        )
    payload = {
        "ok": True,
        "status": "ok",
        **base,
        "original_file_reference_match": original_file_reference_match_audit(
            status="complete",
            candidate_count=len(candidates),
            scan_count=len(rows),
            scan_complete=True,
            referenced_candidate_count=referenced_candidate_count,
            reference_count=reference_count,
            returned_reference_detail_count=returned_reference_detail_count,
        ),
    }
    payload["agent_result"] = {
        "contract": ORIGINAL_FILE_REFERENCE_MATCH_CONTRACT,
        "scan_complete": True,
        "scanned_audio_source_count": len(rows),
        "scan_limit": MAX_QUERY_TAKE,
        "candidates": candidate_results,
    }
    return payload


def original_file_reference_match_audit(
    *,
    status: str,
    candidate_count: int,
    scan_count: int | None = None,
    scan_complete: bool = False,
    referenced_candidate_count: int | None = None,
    reference_count: int | None = None,
    returned_reference_detail_count: int | None = None,
) -> dict[str, Any]:
    """Build the bounded completeness audit for candidate path matching."""

    return {
        "contract": ORIGINAL_FILE_REFERENCE_MATCH_CONTRACT,
        "status": status,
        "version": ORIGINAL_FILE_REFERENCE_MATCH_VERSION,
        "source_type": ORIGINAL_FILE_REFERENCE_MATCH_TYPE,
        "return_fields": list(ORIGINAL_FILE_REFERENCE_RETURN_FIELDS),
        "candidate_count": candidate_count,
        "candidate_limit": MAX_ORIGINAL_FILE_PATH_CANDIDATES,
        "scan_take": MAX_QUERY_TAKE,
        "scan_count": scan_count,
        "scan_complete": scan_complete,
        "referenced_candidate_count": referenced_candidate_count,
        "unreferenced_candidate_count": (
            None
            if referenced_candidate_count is None
            else candidate_count - referenced_candidate_count
        ),
        "reference_count": reference_count,
        "returned_reference_detail_count": returned_reference_detail_count,
        "reference_detail_limit_per_candidate": (
            MAX_ORIGINAL_FILE_REFERENCE_DETAILS_PER_CANDIDATE
        ),
        "reference_detail_limit": MAX_ORIGINAL_FILE_REFERENCE_DETAILS,
    }


def index_original_file_reference_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    candidates: Sequence[tuple[str, tuple[str, ...]]],
    evidence_path: Any,
) -> dict[tuple[str, ...], list[dict[str, str]]]:
    """Validate all returned rows and index only exact normalized candidate hits."""

    matches: dict[tuple[str, ...], list[dict[str, str]]] = {
        key: [] for _, key in candidates
    }
    seen_ids: dict[str, int] = {}
    for index, row in enumerate(rows):
        object_id = row["id"]
        hierarchy_path = row["path"]
        original_file_path = row["originalFilePath"]
        if not _canonical_guid(object_id):
            raise_invalid_original_file_reference_row(
                index=index,
                field="id",
                reason="expected a canonical braced GUID",
                evidence_path=evidence_path,
            )
        identity_key = object_id.casefold()
        previous = seen_ids.get(identity_key)
        if previous is not None:
            raise GatewayResultShapeError(
                "query-object original-file reference match returned a duplicate object id.",
                details={
                    "command": "query-object original-file reference match",
                    "duplicate_id": object_id,
                    "first_index": previous,
                    "duplicate_index": index,
                    "evidence_path": evidence_path,
                },
                error_code="INVALID_ORIGINAL_FILE_REFERENCE_RESULT",
            )
        seen_ids[identity_key] = index
        if not _canonical_wwise_path(hierarchy_path):
            raise_invalid_original_file_reference_row(
                index=index,
                field="path",
                reason="expected a canonical absolute Wwise hierarchy path",
                evidence_path=evidence_path,
            )
        try:
            hierarchy_path_size = len(hierarchy_path.encode("utf-8"))
        except UnicodeEncodeError:
            hierarchy_path_size = MAX_ORIGINAL_FILE_REFERENCE_PATH_BYTES + 1
        if hierarchy_path_size > MAX_ORIGINAL_FILE_REFERENCE_PATH_BYTES:
            raise_invalid_original_file_reference_row(
                index=index,
                field="path",
                reason=(
                    "path exceeds the closed "
                    f"{MAX_ORIGINAL_FILE_REFERENCE_PATH_BYTES}-byte detail limit"
                ),
                evidence_path=evidence_path,
            )
        try:
            original_key = normalize_original_file_system_path(original_file_path)
        except ValueError as exc:
            raise_invalid_original_file_reference_row(
                index=index,
                field="originalFilePath",
                reason=str(exc),
                evidence_path=evidence_path,
            )
        if original_key in matches:
            matches[original_key].append(
                {
                    "id": object_id,
                    "path": hierarchy_path,
                }
            )
    return matches


def raise_invalid_original_file_reference_row(
    *,
    index: int,
    field: str,
    reason: str,
    evidence_path: Any,
) -> None:
    """Raise one stable fail-closed result error without echoing an arbitrary row."""

    raise GatewayResultShapeError(
        "query-object original-file reference match returned a malformed row.",
        details={
            "command": "query-object original-file reference match",
            "invalid_index": index,
            "field": field,
            "reason": reason,
            "evidence_path": evidence_path,
        },
        error_code="INVALID_ORIGINAL_FILE_REFERENCE_RESULT",
    )
