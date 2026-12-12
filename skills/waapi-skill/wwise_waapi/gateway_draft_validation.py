"""Revalidate bound values, compile the same request and attest runtime authority."""

from __future__ import annotations

from typing import Any, Mapping

from . import gateway_copy
from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import (
    BusinessDeclarationError,
    repair_at_draft_revision,
    revalidate_live_field,
    revalidate_live_objects,
    revalidate_live_types,
)
from .gateway_business_context import (
    _runtime_game_object_context_from_live,
    _runtime_transport_context_from_live,
)
from .gateway_errors import GatewayInputError, GatewayResultShapeError, require_mapping
from .operation_drafts import OperationDraftBindingDrift
from .operation_registry import operation_uses_business_declaration
from .runtime_transport_handles import (
    RuntimeTransportHandleError,
    runtime_transport_authority_snapshot,
)
from .soundengine_business_contracts import soundengine_control_business_operations
from .soundengine_lifecycle import soundengine_authority_snapshot


def validate_business_draft(args, materialized, canonical_request, read_call):
    business_session = None
    compiled_business = None
    raw_business_session = (
        materialized.record.composition.get("business_session")
        if materialized.record.composition is not None
        else None
    )
    business_operation = materialized.record.operation
    if raw_business_session is not None and operation_uses_business_declaration(
        business_operation,
        canonical_request.version,
    ):
        adapter = business_adapter(business_operation)
        business_session = BusinessDeclarationSession.from_dict(raw_business_session)
        bound_objects = tuple(
            business_session.handles.resolve_object(row["handle"])
            for row in business_session.handles.as_dict()["objects"]
        )
        revalidate_live_objects(
            business_session.handles,
            bound_objects,
            read_call=read_call,
        )
        business_session.handles.revalidate_property_targets(read_call)
        if adapter.supports_field_discovery:
            for row in business_session.handles.as_dict()["fields"]:
                bound_field = business_session.handles.bound_field(row["handle"])
                revalidate_live_field(
                    business_session.handles,
                    bound_field,
                    read_call=read_call,
                )
        if adapter.supports_type_discovery:
            bound_types = tuple(
                business_session.handles.resolve_type(row["handle"])
                for row in business_session.handles.as_dict()["types"]
            )
            revalidate_live_types(
                business_session.handles,
                bound_types,
                read_call=read_call,
            )

        def build_business_continuation(
            _request: Mapping[str, Any],
            _request_digest: str,
            deadline: Any,
        ) -> Mapping[str, Any]:
            deadline.checkpoint()
            return gateway_copy.transaction_next_command(
                "preview-from-draft",
                [
                    "preview-from-draft",
                    materialized.record.draft_id,
                    "--task-authority",
                    args.task_authority,
                    "--expected-revision",
                    str(materialized.record.revision + 1),
                ],
                state_dir=args.state_dir,
            )

        try:
            compiled_business = adapter.compile_preview(
                business_session,
                build_continuation=build_business_continuation,
            )
        except BusinessDeclarationError as exc:
            # Internal declaration revisions count rows, not public Draft
            # updates. Report the revision the caller actually supplied.
            raise repair_at_draft_revision(
                exc, draft_revision=materialized.record.revision
            ) from exc
        if compiled_business is not None:
            if (
                compiled_business.request != materialized.request
                or compiled_business.request_digest != materialized.request_digest
            ):
                raise OperationDraftBindingDrift(
                    "Compiled business Preview differs from the Draft canonical request."
                )
    return business_session, compiled_business


def validate_prepared_draft(
    materialized, checked_artifact, *, business_session, compiled_business, request_payload,
    common, project, state_dir, detected_version, live_info,
):
    business_operation = materialized.record.operation
    if business_session is None and (
        business_operation in soundengine_control_business_operations()
        or business_operation.startswith("ak.wwise.core.transport.")
    ):
        raise OperationDraftBindingDrift("Runtime authority requires a bound business session.")
    if business_operation in soundengine_control_business_operations():
        checked_artifact["prepared_operation"]["pre_state"]["soundengine_authority"] = soundengine_authority_snapshot(
            request_payload, state_dir=state_dir,
            context=_runtime_game_object_context_from_live(
                endpoint=common["endpoint"], project=project,
                detected_version=detected_version, live_info=live_info,
            ),
            declared_settings=business_session.settings,
        )
    if str(business_operation).startswith("ak.wwise.core.transport."):
        try:
            checked_artifact["prepared_operation"]["pre_state"]["transport_authority"] = runtime_transport_authority_snapshot(
                request_payload, state_dir=state_dir,
                context=_runtime_transport_context_from_live(endpoint=common["endpoint"], project=project,
                    detected_version=detected_version, live_info=live_info), declared_settings=business_session.settings)
        except RuntimeTransportHandleError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.error_code) from exc
    prepared = require_mapping(
        checked_artifact.get("prepared_operation"),
        "checked prepared operation",
    )
    if business_operation == "audio.import" and compiled_business is not None:
        from wwise_waapi.audio_import_business import validate_audio_import_replacement_scope
        try:
            validate_audio_import_replacement_scope(business_session, compiled_business, prepared)
        except BusinessDeclarationError as exc:
            raise repair_at_draft_revision(exc, draft_revision=materialized.record.revision) from exc
    runtime_guard = require_mapping(
        checked_artifact.get("runtime_guard"),
        "checked runtime guard",
    )
    runtime_fingerprint = runtime_guard.get("fingerprint")
    if not isinstance(runtime_fingerprint, str):
        raise GatewayInputError("Checked runtime guard lacks its fingerprint")
    return prepared, runtime_fingerprint
