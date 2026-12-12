"""Prepare and persist a canonical request after host, policy and live-state checks."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from . import gateway_config
from .canonical import canonical_sha256
from .design_preview import design_preview, design_receipt
from .dispatcher import WwiseDispatcher
from .draft_authorization import PreviewAuthorization
from .execution_contracts import PROJECT_GUARD_INVARIANT
from .gateway_boundaries import (
    live_authoring_transaction_boundary,
    local_filesystem_transaction_boundary,
)
from .gateway_business_context import (
    _runtime_game_object_context_from_live,
    _runtime_transport_context_from_live,
)
from .gateway_config import (
    load_gateway_config,
    require_runtime_directory_outside_project,
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from .gateway_connection import attest_draft_live_connection
from .gateway_errors import GatewayInputError, GatewayResultShapeError, require_mapping
from .gateway_project_guard import gateway_history_resolver, transaction_project_guard_spec
from .gateway_reads import current_project, transaction_read_call
from .gateway_response import dispatch_call_summary
from .gateway_source_copy_context import source_copy_preview_context
from .gateway_transaction_evidence import transaction_agent_result, transaction_cleanup_payload
from .gateway_transaction_limits import transaction_verify_terminal_budget
from .gateway_transaction_policy import sealed_read_transaction_contract
from .gateway_transaction_preview_authority import advance_preview, preview_continuation
from .gateway_transaction_replay import _resume_reserved_transaction_preview
from .gateway_transaction_review import transaction_show_summary
from .gateway_transport import GatewayConnection
from .metadata_discovery import ReadCall
from .operation_drafts import (
    OperationDraftBindingDrift,
    OperationDraftRecord,
    OperationDraftSealReplayMismatch,
)
from .operation_registry import PREPARED_OPERATION_CONTRACT, parse_operation_request
from .runtime_transport_handles import runtime_transport_authority_snapshot
from .soundengine_business_contracts import soundengine_control_business_operations
from .soundengine_lifecycle import soundengine_authority_snapshot
from .transaction_runtime import (
    TRANSACTION_PREVIEW_CONTRACT,
    build_project_guard,
    build_transaction_preview_artifact,
)
from .transactions import (
    PreviewAlreadyExists,
    TransactionNotFound,
    TransactionState,
    TransactionStore,
    new_transaction_id,
)


def create_transaction_preview(
    request_payload: Mapping[str, Any],
    *,
    args: argparse.Namespace,
    env: Mapping[str, str],
    metadata_cached_read_call: Callable[..., ReadCall],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    reserved_transaction_id: str | None = None,
    reserve_transaction_id: Callable[[], str] | None = None,
    expected_project_guard: Mapping[str, Any] | None = None,
    expected_policy: str | None = None,
    expected_prepared_digest: str | None = None,
    expected_runtime_guard_fingerprint: str | None = None,
    existing_preview_required: bool = False,
    expected_artifact_hash: str | None = None,
    expected_transaction_state: str | None = None,
    preview_draft: OperationDraftRecord | None = None,
    request_digest: str | None = None,
) -> dict[str, Any]:
    """Create one durable Preview from raw canonical operation-request JSON.

    This is the single production ingress shared by every current or future
    request Adapter.  It owns the complete fail-fast host/locality checks,
    project and runtime guards, canonical reparse/preparation, immutable store
    write, authorization state, and bounded review result.
    """

    if reserved_transaction_id is not None and reserve_transaction_id is not None:
        raise ValueError(
            "reserved_transaction_id and reserve_transaction_id are mutually exclusive"
        )
    if not isinstance(request_payload, Mapping) or (
        request_payload.get("contract")
        in {PREPARED_OPERATION_CONTRACT, TRANSACTION_PREVIEW_CONTRACT}
        or "prepared_operation" in request_payload
    ):
        raise GatewayInputError(
            "Transaction preview ingress requires one raw canonical "
            "operation-request JSON object; parsed, prepared, and Preview "
            "objects cannot bypass canonical reparse."
        )

    authoring_boundary = live_authoring_transaction_boundary(
        request_payload,
        command=args.command,
        live_info=live_info,
        common=common,
    )
    if authoring_boundary is not None:
        return authoring_boundary
    locality_boundary = local_filesystem_transaction_boundary(
        request_payload,
        command=args.command,
        endpoint_host=connection.host,
        common=common,
    )
    if locality_boundary is not None:
        return locality_boundary

    # Every request that reaches Preview construction is reparsed here.  The
    # artifact builder below repeats that parse at the immutable seam.  The
    # raw host/locality boundaries intentionally precede semantic parsing so
    # unavailable-host and remote-filesystem failures remain fail-fast.
    canonical_request = parse_operation_request(
        request_payload,
        expected_version=detected_version,
    ).as_dict()
    transaction_verify_terminal_budget(canonical_request)
    project_guard_mode, target_project_path = transaction_project_guard_spec(
        canonical_request,
        version=detected_version,
    )
    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
        allow_none=project_guard_mode != PROJECT_GUARD_INVARIANT,
        no_project_operation=canonical_request.get("arguments", {}).get("api") if canonical_request.get("operation") == "waapi.call" else None,
        live_info=live_info,
    )
    config_resolution = load_gateway_config(env)
    configuration = selected_connection_binding(env, resolution=config_resolution)
    attest_draft_live_connection(
        args, env=env, live_info=live_info, project=project, configuration=configuration,
    )
    state_dir = resolve_transaction_state_directory(args, env=env)
    if project is not None:
        require_runtime_directory_outside_project(state_dir, project=project)
    if target_project_path is not None:
        require_runtime_directory_outside_project(
            state_dir,
            project={"path": target_project_path},
        )
    project_guard = build_project_guard(
        endpoint=common["endpoint"],
        version=detected_version,
        live_info=live_info,
        project=project,
        project_guard_mode=project_guard_mode,
        target_project_path=target_project_path,
    )
    if expected_project_guard is not None and (
        not isinstance(expected_project_guard, Mapping)
        or dict(expected_project_guard) != project_guard
    ):
        raise OperationDraftBindingDrift(
            "Live project/runtime context changed after the Operation Draft check."
        )
    current_policy = config_resolution.config.project_modification_policy
    if expected_policy is not None and current_policy != expected_policy:
        raise OperationDraftSealReplayMismatch(
            "Project modification policy changed after the seal reservation.",
            details={
                "reserved_policy": expected_policy,
                "current_policy": current_policy,
            },
        )
    if args.apply and current_policy == "read_only":
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction "
            "requested project change"
        )
    store = TransactionStore(state_dir)
    if reserved_transaction_id is not None:
        try:
            existing_snapshot = store.load_snapshot(reserved_transaction_id)
        except TransactionNotFound:
            existing_snapshot = None
        if existing_snapshot is not None:
            return _resume_reserved_transaction_preview(
                snapshot=existing_snapshot,
                configuration=configuration,
                store=store,
                canonical_request=canonical_request,
                project_guard=project_guard,
                ttl_seconds=args.ttl,
                apply=bool(args.apply),
                policy=current_policy,
                common=common,
                project_call=project_call,
                continuation_state_dir=args.state_dir,
                expected_prepared_digest=expected_prepared_digest,
                expected_runtime_guard_fingerprint=(
                    expected_runtime_guard_fingerprint
                ),
                expected_artifact_hash=expected_artifact_hash,
                expected_transaction_state=expected_transaction_state,
            )
        if existing_preview_required:
            raise OperationDraftSealReplayMismatch(
                "Sealed Operation Draft cannot be replayed because its immutable "
                "transaction Preview is missing."
            )
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    read_call = metadata_cached_read_call(
        read_call,
        preparing_operation=True,
        connection=connection,
        version=detected_version,
        live_info=live_info,
        project=project,
        state_dir=state_dir,
    )
    artifact = build_transaction_preview_artifact(
        request_payload,
        live_version=detected_version,
        read_call=read_call,
        project_guard=project_guard,
        history_resolver=gateway_history_resolver(store, project_guard),
        copy_proof_context=source_copy_preview_context(request=canonical_request, configuration=configuration,
            project_guard=project_guard, state_dir=state_dir, draft=preview_draft, request_digest=request_digest),
        skill_root=gateway_config.SKILL_ROOT,
        ttl_seconds=args.ttl,
    ).as_dict()
    if canonical_request.get("arguments", {}).get("api") in soundengine_control_business_operations():
        artifact["prepared_operation"]["pre_state"]["soundengine_authority"] = soundengine_authority_snapshot(
            canonical_request, state_dir=state_dir,
            context=_runtime_game_object_context_from_live(
                endpoint=common["endpoint"], project=project,
                detected_version=detected_version, live_info=live_info,
            ),
        )
    if str(canonical_request.get("arguments", {}).get("api")).startswith("ak.wwise.core.transport."):
        artifact["prepared_operation"]["pre_state"]["transport_authority"] = runtime_transport_authority_snapshot(
            canonical_request, state_dir=state_dir,
            context=_runtime_transport_context_from_live(endpoint=common["endpoint"], project=project,
                detected_version=detected_version, live_info=live_info))
    artifact["connection_configuration"] = configuration
    prepared = require_mapping(
        artifact.get("prepared_operation"),
        "prepared operation",
    )
    pre_state = require_mapping(
        prepared.get("pre_state"),
        "prepared pre-state",
    )
    if getattr(args, "design", False):
        operation = canonical_request["operation"]
        if operation == "waapi.call":
            operation = canonical_request["arguments"]["api"]
        review = design_preview(operation, prepared)
        review["limitations"].append(
            "No Draft retained. A later explicit change requires a fresh typed request "
            "and fresh selection of any targets."
        )
        return design_receipt(args.command, review)
    if pre_state.get('source_copy_saved_proof', {}).get('status') == 'baseline_save_pending':
        raise GatewayInputError('Selected project documents are dirty; follow the checked Draft baseline Save continuation or explicitly decline it before copy Preview.')
    sealed_contract = pre_state.get("execution_contract")
    if (
        isinstance(sealed_contract, Mapping)
        and sealed_contract.get("effect") == "read"
    ):
        if sealed_read_transaction_contract(artifact) is None:
            raise GatewayInputError(
                "Read transaction preview did not match its current packaged "
                "execution contract."
            )
        if args.apply:
            raise GatewayInputError(
                "preview --apply is reserved for project or process changes; "
                "omit --apply for this read transaction."
            )
    if (
        expected_prepared_digest is not None
        and canonical_sha256(prepared) != expected_prepared_digest
    ):
        raise OperationDraftBindingDrift(
            "Live identity, metadata, or pre-state changed after the Operation Draft check."
        )
    runtime_guard = require_mapping(artifact.get("runtime_guard"), "runtime guard")
    if (
        expected_runtime_guard_fingerprint is not None
        and runtime_guard.get("fingerprint") != expected_runtime_guard_fingerprint
    ):
        raise OperationDraftBindingDrift(
            "Packaged runtime changed after the Operation Draft check."
        )
    decision = PreviewAuthorization.for_artifact(artifact)
    transaction_id = (
        reserved_transaction_id
        or (reserve_transaction_id() if reserve_transaction_id is not None else None)
        or new_transaction_id()
    )
    try:
        created = store.create_preview(transaction_id, artifact)
    except PreviewAlreadyExists:
        if reserved_transaction_id is None:
            raise
        existing_snapshot = store.load_snapshot(transaction_id)
        return _resume_reserved_transaction_preview(
            snapshot=existing_snapshot,
            configuration=configuration,
            store=store,
            canonical_request=canonical_request,
            project_guard=project_guard,
            ttl_seconds=args.ttl,
            apply=bool(args.apply),
            policy=current_policy,
            common=common,
            project_call=project_call,
            continuation_state_dir=args.state_dir,
            candidate_artifact=artifact,
            expected_prepared_digest=expected_prepared_digest,
            expected_runtime_guard_fingerprint=(
                expected_runtime_guard_fingerprint
            ),
        )
    desired_state = TransactionState(decision.preview_state(apply=args.apply, policy=current_policy))
    transaction = advance_preview(store, transaction_id, desired_state)
    authorization, next_command = preview_continuation(
        transaction_id, desired_state=desired_state, decision=decision,
        policy=current_policy, continuation_state_dir=args.state_dir,
    )
    status = desired_state.value
    cleanup = transaction_cleanup_payload(prepared, phase="preview")
    try:
        review = transaction_show_summary(
            artifact,
            store.read_events(transaction_id),
            state_dir=store.state_dir,
        )
    except GatewayResultShapeError as exc:
        exc.details.update(
            {
                "transaction_id": transaction_id,
                "state": transaction.state.value,
                "artifact_hash": created.artifact_hash,
            }
        )
        raise
    project_call_summary = (
        dispatch_call_summary(project_call)
        if isinstance(project_call, Mapping)
        else None
    )
    agent_result = transaction_agent_result(
        request=require_mapping(artifact.get("request"), "transaction request"),
        transaction_id=transaction_id,
        artifact_hash=created.artifact_hash,
        state=transaction.state.value,
        executed=False,
        authorization=authorization,
        cleanup=cleanup,
        next_command=next_command,
    )
    return {
        "ok": True,
        "status": status,
        **common,
        "transaction_id": transaction_id,
        "state": transaction.state.value,
        "artifact_hash": created.artifact_hash,
        **review,
        "project_call": project_call_summary,
        "executed": False,
        "verified": False,
        "change_requested": bool(args.apply),
        "authorization": authorization,
        "cleanup": cleanup,
        "next_command": next_command,
        "agent_result": agent_result,
    }
