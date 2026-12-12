"""Validate the exact compiled dispatch before sealing a semantic preview."""

from __future__ import annotations

from typing import Any, Mapping

from .builders.common import SemanticEnvelope, SemanticPreview
from .builders.schema import validate_resolved_semantic_payload, validate_semantic_payload


OBJECT_SET_URI = "ak.wwise.core.object.set"


def _closed_operation_preview(
    *,
    uri: str,
    args: Mapping[str, Any],
    options: Mapping[str, Any],
    version: str,
    family: str,
    metadata: Mapping[str, Any],
) -> SemanticPreview:
    """Build a reviewed registry-owned preview and validate its exact dispatch."""

    # These graph requests contain recursive nodes and dynamic @field values
    # whose native constraints live in the pinned definition documents.  A
    # conservative inspection result cannot certify the compiled dispatch.
    validator = (
        validate_resolved_semantic_payload
        if uri in {"ak.wwise.core.object.create", OBJECT_SET_URI}
        else validate_semantic_payload
    )
    validation = validator(uri, args, options, version=version)
    return SemanticPreview(
        envelope=SemanticEnvelope(
            uri=uri,
            args=dict(args),
            options=dict(options),
            metadata={
                "schema_validation": validation.as_dict(),
                "request_validation_strength": (
                    "partial_reflected_schema"
                    if validation.unresolved_refs
                    else "complete_reflected_schema"
                ),
                "model_authored_code": False,
                **dict(metadata),
            },
        ),
        source_note_family=family,
        version=version,
        requires_destructive_gate=True,
        raw_dispatch_allowed=False,
    )
