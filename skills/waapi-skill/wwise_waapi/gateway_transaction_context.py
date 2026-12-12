"""Inputs that belong to a single leased transaction."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any, Mapping

from .builders.schema import SchemaValidationResult
from .capabilities import CapabilityRecord
from .dispatcher import WwiseDispatcher
from .gateway_transport import GatewayConnection
from .metadata_discovery import ReadCall
from .transactions import PreviewArtifact, TransactionRecord, TransactionStore


@dataclass(frozen=True)
class LeasedTransaction:
    """One live command and its sealed inputs, loaded under the execution lease."""

    args: argparse.Namespace
    env: Mapping[str, str]
    connection: GatewayConnection
    detected_version: str
    live_info: Mapping[str, Any]
    dispatcher: WwiseDispatcher
    common: Mapping[str, Any]
    store: TransactionStore
    read_call: ReadCall
    transaction_id: str
    record: TransactionRecord
    preview: PreviewArtifact
    artifact: Mapping[str, Any]
    prepared: Mapping[str, Any]
    sealed_request: Mapping[str, Any]


@dataclass(frozen=True)
class ExecutionPlan:
    """Authorization, project and role checks for the sealed dispatch."""

    authorization_events: tuple[Mapping[str, Any], ...]
    request_payload: Mapping[str, Any]
    operation: str
    project: Mapping[str, Any] | None
    project_call: Mapping[str, Any] | None
    current_guard: Mapping[str, Any]
    guard_validation: Mapping[str, Any]
    role_validation: Mapping[str, Any]
    dispatch_payload: Mapping[str, Any]
    call_uri: str
    capability: CapabilityRecord
    read_transaction_contract: Mapping[str, Any] | None


@dataclass(frozen=True)
class CheckedCall:
    """Schema-validated native input for a single operation."""

    call_args: Mapping[str, Any]
    call_options: Mapping[str, Any]
    schema_validation: SchemaValidationResult
