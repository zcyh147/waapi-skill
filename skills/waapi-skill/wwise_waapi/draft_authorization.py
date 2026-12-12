"""Choose the Draft continuation from the exact operation and catalog effect."""

from __future__ import annotations

from enum import Enum

from .authoring_core_manifest import requires_core_supplement
from .authoring_layout_business import LAYOUT_MUTATION_URIS
from .authoring_model_business import MODEL_OPERATIONS
from .business_adapters import business_adapter
from .capabilities import CapabilityCatalog, CapabilityRecord
from .operation_registry import operation_uses_business_declaration


def transaction_capability(version: str, api: str) -> CapabilityRecord:
    """Resolve offline construction/guard facts, not permission to dispatch."""
    catalog = CapabilityCatalog()
    if requires_core_supplement(version, api) or api in LAYOUT_MUTATION_URIS | MODEL_OPERATIONS:
        return catalog.authoring_ui_describe(version, api)
    return catalog.describe(version, api)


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
