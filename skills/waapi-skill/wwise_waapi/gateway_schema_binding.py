"""Resolve exact-version typed contracts and bind Drafts to the owning schema."""

from __future__ import annotations

from typing import Any

from .authoring_layout_business import LAYOUT_MUTATION_URIS, layout_business_contract_data
from .authoring_model_business import MODEL_OPERATIONS, model_business_contract
from .canonical import canonical_sha256
from .operation_registry import operation_request_schema_digest
from .typed_operations import DRAFT_TYPED_OPERATIONS, draft_operation_request_contract
from .typed_requests import request_contract


def operation_draft_schema_digest(operation: str, version: str) -> str:
    """Bind named-operation and exact-URI Drafts to their owning schema."""

    if operation in MODEL_OPERATIONS:
        return canonical_sha256(model_business_contract(operation, version))
    if operation in LAYOUT_MUTATION_URIS:
        return canonical_sha256(layout_business_contract_data(operation, version))
    if operation.startswith("ak."):
        return request_contract(version, operation).schema_digest
    if operation in DRAFT_TYPED_OPERATIONS:
        return draft_operation_request_contract(operation, version).schema_digest
    return operation_request_schema_digest(operation, version)


def public_typed_contract(version: str, api: str) -> Any:
    """Resolve one function or query construction contract by exact public key."""

    if api in DRAFT_TYPED_OPERATIONS:
        return draft_operation_request_contract(api, version)
    return request_contract(version, api)
