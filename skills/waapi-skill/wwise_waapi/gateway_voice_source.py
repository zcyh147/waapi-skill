"""Offer separate Voice and Source stages and resume only after independent verification."""

from __future__ import annotations

from typing import Mapping

from . import gateway_copy
from .business_declaration_state import BusinessDeclarationSession
from .gateway_business_context import _business_context_from_live
from .gateway_config import resolve_transaction_state_directory, selected_connection_binding
from .gateway_created_root import _verified_created_root_identity
from .gateway_draft_view import operation_draft_payload
from .gateway_errors import GatewayInputError
from .gateway_reads import current_project, transaction_read_call
from .gateway_schema_binding import operation_draft_schema_digest
from .operation_composer import operation_composer_digest
from .operation_drafts import OperationDraftState, OperationDraftStore
from .transaction_runtime import build_project_guard
from .transactions import TransactionState, TransactionStore


def voice_source_boundary(args, inspected, materialized, *, request_payload, detected_version, live_info):
    if (inspected.operation == "object.set" and detected_version == "2025.1"
            and request_payload.get("operation") == "object.set"
            and "voice_source_staging" not in request_payload.get("arguments", {})):
        from wwise_waapi.voice_source_staging import observed_atomic_boundary
        if observed_atomic_boundary(request_payload, live_info):
            if inspected.intent == "design":
                raise GatewayInputError(
                    "Design limitation: this Console build cannot prove atomic Voice and localized "
                    "Source creation. Separate changes would be required. Nothing was created."
                )
            session = BusinessDeclarationSession.from_dict(inspected.composition["business_session"])
            atomic_required = session.settings.get("voice_source_completion") == "atomic-required"
            payload = operation_draft_payload(args.command, inspected, offline=False, state_dir=args.state_dir,
                task_authority=args.task_authority)
            payload.update(ok=False, status="incomplete", error_code="VOICE_SOURCE_ATOMIC_UNRESOLVED" if atomic_required else "VOICE_SOURCE_STAGED_COMPLETION_REQUIRED",
                message="This atomic localized Source request is unresolved in the observed Console build and default view. Your complete Voice and Source intent remains in this Draft; choose two separately authorized Previews to continue.",
                original_request_sha256=materialized.request_digest,
                staged_completion={"complete": False, "atomic_requirement": atomic_required, "declarations_preserved": True})
            if not atomic_required:
                payload["next_command"] = gateway_copy.transaction_next_command("draft-business-configure", ["draft-business-configure",
                    inspected.draft_id, "--task-authority", args.task_authority, "--expected-revision", str(inspected.revision),
                    "--voice-source-completion", "separate-previews"], state_dir=args.state_dir)
            return payload
    return None


def dispatch_voice_source_continuation(args, *, env, connection, detected_version, live_info, dispatcher, common):
    """Open/reuse one task-bound Source Draft from verified creation only."""
    from wwise_waapi.voice_source_staging import KEY, validate_record, revalidate, child_session
    from wwise_waapi.operation_drafts import OperationDraftRevisionConflict
    state_dir = resolve_transaction_state_directory(args, env=env)
    snapshot = TransactionStore(state_dir).load_snapshot(args.transaction_id)
    artifact = snapshot.preview.artifact
    request = artifact.get("request", {})
    record = request.get("arguments", {}).get(KEY)
    if (snapshot.record.state is not TransactionState.VERIFIED or request.get("operation") != "object.set"
            or not isinstance(record, Mapping) or record.get("stage") != "voice"):
        raise GatewayInputError("Source completion requires fully verified staged Voice creation; never replay uncertain creation.")
    validate_record(record, detected_version)
    if artifact.get("connection_configuration") != selected_connection_binding(env):
        raise GatewayInputError("Staged creation connection configuration changed")
    project, _ = current_project(dispatcher, connection=connection, version=detected_version)
    guard = build_project_guard(endpoint=common["endpoint"], version=detected_version, live_info=live_info, project=project)
    if artifact.get("project_guard") != guard:
        raise GatewayInputError("Staged creation project/runtime changed")
    verifications = [event.get("details", {}).get("verification", {}) for event in snapshot.events if event.get("event_type") == "verification_recorded"]
    if len(verifications) != 1 or verifications[0].get("business_state_verified") is not True:
        raise GatewayInputError("All declared Voice fields require independent successful verification")
    identity = _verified_created_root_identity(verifications[0])
    if identity is None:
        raise GatewayInputError("Staged creation lacks one independently verified root identity")
    origin = {**dict(record), "stage": "source", "origin": {"transaction_id": args.transaction_id,
        "artifact_hash": snapshot.preview.artifact_hash, "identity": identity,
        "languages": artifact["prepared_operation"]["pre_state"][KEY]["languages"]}}
    validate_record(origin, detected_version)
    store = OperationDraftStore(state_dir)
    started = store.start(operation="object.set", version=detected_version,
        schema_digest=operation_draft_schema_digest("object.set", detected_version),
        composer_digest=operation_composer_digest("object.set", detected_version),
        connection_binding={"configuration": selected_connection_binding(env),
            "live": {"version": dict(live_info["version"]), "project_id": project["id"]}},
        voice_source_origin=origin)
    child = started.record
    raw_child_session = child.composition.get("business_session")
    if raw_child_session is None or not raw_child_session["declarations"]:
        read = transaction_read_call(dispatcher, connection=connection, version=detected_version)
        revalidate(origin, read, languages=origin["origin"]["languages"], owner=True, before_source=True)
        context = _business_context_from_live(task_authority=started.task_authority, project=project,
            detected_version=detected_version, live_info=live_info)
        seed = child_session(origin, context)
        # Use ordinary settings/declaration transitions, including resuming an
        # interrupted initialization. Neither transition executes a project write.
        for _ in range(3):
            current = (BusinessDeclarationSession.create(context) if child.composition.get("business_session") is None
                else BusinessDeclarationSession.from_dict(child.composition["business_session"]))
            if current.declarations:
                break
            if current.settings not in ({}, seed.settings):
                raise GatewayInputError("Incomplete Source continuation settings differ from the original intent")
            configure = current.settings != seed.settings
            declaration, = seed.declarations
            def initialize(current):
                bound = (current if current.handles.as_dict() == seed.handles.as_dict()
                    else current.with_handle_registry(seed.handles))
                return (bound.with_settings(seed.settings) if configure else bound.with_new_declaration(
                    declaration_id=declaration.declaration_id, target=declaration.target, fields=declaration.fields))
            try:
                child = store.apply_business_update(child.draft_id, task_authority=started.task_authority,
                    expected_revision=child.revision, schema_digest=child.schema_digest, composer_digest=child.composer_digest,
                    context=context, update=initialize, event_type="settings.revised" if configure else "declaration.added")
            except OperationDraftRevisionConflict:
                child = store.inspect(child.draft_id, task_authority=started.task_authority)
        if not child.composition.get("business_session", {}).get("declarations"):
            raise GatewayInputError("Source continuation initialization did not complete within its bounded transitions")
    payload = operation_draft_payload(args.command, child, offline=False, state_dir=args.state_dir,
        task_authority=started.task_authority)
    source_snapshot = TransactionStore(state_dir).load_snapshot(child.seal["transaction_id"]) if child.seal is not None else None
    complete = source_snapshot is not None and source_snapshot.record.state is TransactionState.VERIFIED
    payload.update(endpoint=dict(common["endpoint"]), detected_version=detected_version,
        task_authority=started.task_authority, staged_completion={"complete": False,
            "current_stage": "Source_Draft_reused" if child.state is not OperationDraftState.EDITABLE else "Source_Preview_required",
            "creation_transaction": args.transaction_id, "repeat_creation": False})
    payload["staged_completion"]["complete"] = complete
    if source_snapshot is not None:
        payload["staged_completion"].update(source_transaction=source_snapshot.record.transaction_id,
            source_state=source_snapshot.record.state.value, current_stage="complete" if complete else "Source_incomplete_no_replay")
    if child.state is OperationDraftState.EDITABLE:
        payload["next_command"] = gateway_copy.transaction_next_command("draft-check", ["draft-check", child.draft_id,
            "--task-authority", started.task_authority, "--expected-revision", str(child.revision)], state_dir=args.state_dir)
    return payload
