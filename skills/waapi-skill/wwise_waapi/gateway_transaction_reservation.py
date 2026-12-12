"""Reserve a checked Draft and seal it against one immutable transaction."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from .dispatcher import WwiseDispatcher
from .draft_authorization import DraftAction, draft_action
from .gateway_config import load_gateway_config, resolve_transaction_state_directory
from .gateway_errors import GatewayInputError
from .gateway_schema_binding import operation_draft_schema_digest
from .gateway_transaction_preview import create_transaction_preview
from .gateway_transaction_replay import _validate_draft_transaction_snapshot
from .gateway_transport import GatewayConnection
from .metadata_discovery import ReadCall
from .operation_composer import operation_composer_digest
from .operation_drafts import (
    OperationDraftBindingDrift,
    OperationDraftCheckRequired,
    OperationDraftSealReplayMismatch,
    OperationDraftState,
    OperationDraftStore,
)
from .transactions import TransactionNotFound, TransactionStore, new_transaction_id


def dispatch_operation_draft_preview(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    metadata_cached_read_call: Callable[..., ReadCall],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Reserve, create/resume through canonical ingress, then commit the seal."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    draft_store = OperationDraftStore(state_dir)
    inspected = draft_store.inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if (
        inspected.composition is not None
        and inspected.composition.get("compound_parent") is not None
    ):
        raise GatewayInputError(
            "Compound Undo child Drafts return to their parent and cannot be "
            "previewed independently"
        )
    schema_digest = operation_draft_schema_digest(
        inspected.operation, inspected.version
    )
    composer_digest = operation_composer_digest(
        inspected.operation,
        inspected.version,
    )
    if inspected.version != detected_version:
        raise OperationDraftBindingDrift(
            "Operation Draft version does not match the connected Wwise version.",
            details={
                "draft_version": inspected.version,
                "live_version": detected_version,
            },
        )
    inspected.require_standard_intent()
    # Some checked Business Drafts are themselves closed requests to preview a
    # project change.  Do not make the caller restate that fact with the easily
    # misread generic ``--apply`` transport flag.
    action = draft_action(inspected.operation, inspected.version)
    if action is DraftAction.CHANGE_WITH_IMPLICIT_APPLY:
        args.apply = True
    elif action is DraftAction.CHANGE and not args.apply:
        raise GatewayInputError("Change intent is missing. Follow the exact checked continuation.")
    policy = load_gateway_config(env).config.project_modification_policy
    reservation: Any | None = None
    reserve_transaction_id: Callable[[], str] | None = None
    if inspected.state is OperationDraftState.EDITABLE:
        materialized = draft_store.materialize_request(
            args.draft_id,
            task_authority=args.task_authority,
            expected_revision=args.expected_revision,
            schema_digest=schema_digest,
            composer_digest=composer_digest,
        )
        check = inspected.check
        if (
            not isinstance(check, Mapping)
            or check.get("source_revision") != inspected.revision - 1
            or check.get("request_digest") != materialized.request_digest
            or check.get("schema_digest") != inspected.schema_digest
            or check.get("composer_digest") != inspected.composer_digest
            or check.get("live_version") != inspected.version
            or not isinstance(check.get("project_guard"), Mapping)
            or not isinstance(check.get("prepared_digest"), str)
            or not isinstance(check.get("runtime_guard_fingerprint"), str)
        ):
            raise OperationDraftCheckRequired(
                "The current Operation Draft revision needs matching successful "
                "live-check evidence before Preview."
            )
        request_payload = materialized.request
        preview_draft = materialized.record
        request_digest = materialized.request_digest
        expected_project_guard = check["project_guard"]
        expected_prepared_digest = check["prepared_digest"]
        expected_runtime_guard_fingerprint = check[
            "runtime_guard_fingerprint"
        ]

        def reserve_after_live_validation() -> str:
            nonlocal reservation
            reservation = draft_store.reserve_seal(
                args.draft_id,
                task_authority=args.task_authority,
                expected_revision=args.expected_revision,
                schema_digest=schema_digest,
                composer_digest=composer_digest,
                transaction_id=new_transaction_id(),
                apply=bool(args.apply),
                ttl_seconds=args.ttl,
                policy=policy,
            )
            return reservation.transaction_id

        reserve_transaction_id = reserve_after_live_validation
    else:
        reservation = draft_store.reserve_seal(
            args.draft_id,
            task_authority=args.task_authority,
            expected_revision=args.expected_revision,
            schema_digest=schema_digest,
            composer_digest=composer_digest,
            transaction_id=new_transaction_id(),
            apply=bool(args.apply),
            ttl_seconds=args.ttl,
            policy=policy,
        )
        request_payload = reservation.request
        preview_draft = reservation.record
        request_digest = reservation.record.check["request_digest"]
        expected_project_guard = reservation.project_guard
        expected_prepared_digest = reservation.check_prepared_digest
        expected_runtime_guard_fingerprint = (
            reservation.check_runtime_guard_fingerprint
        )
    sealed_transaction_state: str | None = None
    sealed_artifact_hash: str | None = None
    if (
        reservation is not None
        and reservation.record.state is OperationDraftState.SEALED
    ):
        seal = reservation.record.seal
        if not isinstance(seal, Mapping):
            raise OperationDraftSealReplayMismatch(
                "Sealed Operation Draft is missing its durable Preview binding."
            )
        sealed_transaction_state = seal.get("transaction_state")
        sealed_artifact_hash = seal.get("artifact_hash")
        if not isinstance(sealed_transaction_state, str) or not isinstance(
            sealed_artifact_hash, str
        ):
            raise OperationDraftSealReplayMismatch(
                "Sealed Operation Draft has an incomplete durable Preview binding."
            )
        transaction_store = TransactionStore(state_dir)
        try:
            sealed_snapshot = transaction_store.load_snapshot(
                reservation.transaction_id
            )
        except TransactionNotFound as exc:
            raise OperationDraftSealReplayMismatch(
                "Sealed Operation Draft cannot be replayed because its immutable "
                "transaction Preview is missing."
            ) from exc
        _validate_draft_transaction_snapshot(
            snapshot=sealed_snapshot,
            reservation=reservation,
            artifact_hash=sealed_artifact_hash,
            transaction_state=sealed_transaction_state,
            ttl_seconds=args.ttl,
        )
    previewed = create_transaction_preview(
        request_payload,
        args=args,
        env=env,
        metadata_cached_read_call=metadata_cached_read_call,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
        common=common,
        reserved_transaction_id=(
            None if reservation is None else reservation.transaction_id
        ),
        reserve_transaction_id=reserve_transaction_id,
        expected_project_guard=expected_project_guard,
        expected_policy=policy,
        expected_prepared_digest=expected_prepared_digest,
        expected_runtime_guard_fingerprint=expected_runtime_guard_fingerprint,
        existing_preview_required=(
            reservation is not None
            and reservation.record.state is OperationDraftState.SEALED
        ),
        expected_artifact_hash=sealed_artifact_hash,
        expected_transaction_state=sealed_transaction_state,
        preview_draft=preview_draft,
        request_digest=request_digest,
    )
    if previewed.get("ok") is not True:
        return previewed
    if reservation is None:
        raise OperationDraftSealReplayMismatch(
            "Canonical ingress completed without publishing the Draft seal reservation."
        )
    transaction_id = previewed.get("transaction_id")
    artifact_hash = previewed.get("artifact_hash")
    transaction_state = previewed.get("state")
    if (
        transaction_id != reservation.transaction_id
        or not isinstance(artifact_hash, str)
        or not isinstance(transaction_state, str)
    ):
        raise OperationDraftSealReplayMismatch(
            "Canonical ingress returned a different reserved Preview binding."
        )
    transaction_store = TransactionStore(state_dir)
    snapshot = transaction_store.load_snapshot(reservation.transaction_id)
    _validate_draft_transaction_snapshot(
        snapshot=snapshot,
        reservation=reservation,
        artifact_hash=artifact_hash,
        transaction_state=transaction_state,
        ttl_seconds=args.ttl,
    )
    draft_store.commit_seal(
        args.draft_id,
        task_authority=args.task_authority,
        source_revision=reservation.source_revision,
        transaction_id=reservation.transaction_id,
        artifact_hash=artifact_hash,
        transaction_state=transaction_state,
    )
    return previewed
