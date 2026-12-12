"""Choose the Draft continuation from the exact operation and catalog effect."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .authoring_core_manifest import requires_core_supplement
from .authoring_layout_business import LAYOUT_MUTATION_URIS
from .authoring_model_business import MODEL_OPERATIONS
from .authorization import (
    AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,
    AUTHORIZATION_MODE_POLICY,
    accepted_authorization_modes_for_operation,
)
from .business_adapters import business_adapter
from .capabilities import CapabilityCatalog, CapabilityRecord
from .operation_registry import operation_uses_business_declaration
from .versions import SUPPORTED_WWISE_VERSION_KEYS


def transaction_capability(version: str, api: str) -> CapabilityRecord:
    """Resolve offline construction/guard facts, not permission to dispatch."""
    catalog = CapabilityCatalog()
    if requires_core_supplement(version, api) or api in LAYOUT_MUTATION_URIS | MODEL_OPERATIONS:
        return catalog.authoring_ui_describe(version, api)
    return catalog.describe(version, api)


@dataclass(frozen=True)
class PreviewAuthorization:
    """The same decision for live preparation, durable seal and recovery."""

    modes: tuple[str, ...]
    read: bool

    @classmethod
    def for_request(cls, request: Mapping[str, Any]) -> PreviewAuthorization:
        operation = request["operation"]
        if operation != "waapi.call":
            return cls(accepted_authorization_modes_for_operation(operation), False)
        capability = transaction_capability(request["version"], request["arguments"]["api"])
        contract = capability.execution_contract
        modes = tuple(contract["accepted_authorization_modes"])
        if AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION not in modes:
            raise ValueError("This operation has no current transaction authority. Recreate the Preview.")
        return cls(modes, contract["effect"] == "read")

    @classmethod
    def for_artifact(
        cls, artifact: Mapping[str, Any], *, policy_authorized: bool = False,
    ) -> PreviewAuthorization:
        request = artifact.get("request")
        if (
            not isinstance(request, Mapping)
            or request.get("version") not in SUPPORTED_WWISE_VERSION_KEYS
            or not isinstance(request.get("operation"), str)
            or not isinstance(request.get("arguments"), Mapping)
        ):
            raise ValueError("Missing operation binding. Recreate the Preview.")
        decision = cls.for_request(request)
        policy = artifact.get("execution_policy")
        if (
            not isinstance(policy, Mapping)
            or policy.get("requires_authorization") is not True
            or policy.get("authorization_selected_at_preview") is not True
            or policy.get("automatic_retry_allowed") is not False
            or policy.get("accepted_authorization_modes") != list(decision.modes)
            or (policy_authorized and decision.confirmation_only)
        ):
            raise ValueError("Preview authority differs from the current operation. Recreate the Preview.")
        if request["operation"] == "waapi.call":
            sealed = artifact["prepared_operation"]["pre_state"].get("execution_contract")
            if (
                not isinstance(sealed, Mapping)
                or sealed.get("accepted_authorization_modes") != list(decision.modes)
                or (sealed.get("effect") == "read") != decision.read
            ):
                raise ValueError("Missing or stale sealed authority. Recreate the Preview.")
        return decision

    @property
    def confirmation_only(self) -> bool:
        return AUTHORIZATION_MODE_POLICY not in self.modes or self.read

    def preview_state(self, *, apply: bool, policy: str) -> str:
        if apply and policy == "allow_changes" and not self.confirmation_only:
            return "policy_authorized"
        return "awaiting_confirmation"


class DraftAction(Enum):
    TERMINAL_READ = "terminal_read"
    READ_TRANSACTION = "read_transaction"
    CHANGE = "change"
    CHANGE_WITH_IMPLICIT_APPLY = "change_with_implicit_apply"

    def preview_flags(self) -> list[str]:
        if self is DraftAction.TERMINAL_READ:
            raise ValueError("A terminal Draft read has no Preview.")
        return ["--apply"] if self is DraftAction.CHANGE else []


def draft_action(
    operation: str,
    version: str,
    *,
    live_capability: CapabilityRecord | None = None,
) -> DraftAction:
    """A read of an owned model still needs a sealed, confirmed transaction."""
    if operation.startswith("ak."):
        capability = live_capability or transaction_capability(version, operation)
        if capability.uri != operation or capability.version != version:
            raise ValueError("Draft capability does not match its operation and version.")
        if capability.execution_contract["effect"] == "read":
            if operation in MODEL_OPERATIONS:
                return DraftAction.READ_TRANSACTION
            return DraftAction.TERMINAL_READ
    if (
        operation_uses_business_declaration(operation, version)
        and business_adapter(operation).auto_apply_preview
    ):
        return DraftAction.CHANGE_WITH_IMPLICIT_APPLY
    return DraftAction.CHANGE
