"""Require an exact live identity and role before issuing an object handle."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from . import gateway_copy
from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import (
    BusinessHandleRegistry,
    normalize_live_object_identity,
    revalidate_live_objects,
    semantic_kinds_for_live_type,
    stable_bound_business_kind_for_live_type,
)
from .core_business_contracts import core_business_role_live_type
from .dispatcher import WwiseDispatcher
from .gateway_config import resolve_transaction_store, selected_connection_binding
from .gateway_contracts import OBJECT_GET_URI
from .gateway_created_root import _verified_created_root_identity
from .gateway_draft_binding import _open_business_binding
from .gateway_draft_selector import _BusinessObjectSelector
from .gateway_draft_view import operation_draft_payload
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_response import dispatch_call_summary
from .gateway_schema_binding import operation_draft_schema_digest
from .gateway_transport import GatewayConnection
from .operation_composer import operation_composer_digest
from .operation_registry import existing_reference_source_business_kind
from .transaction_runtime import build_project_guard
from .transactions import TransactionState


def dispatch_switch_child_context_binding(args, *, env, connection, detected_version, live_info, dispatcher, common):
    from wwise_waapi.switch_child_context import capture
    binding = _open_business_binding(args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher)
    if binding.record.operation != "object.setProperty":
        raise GatewayInputError("Switch child context targets are reviewed for object.setProperty only")
    session = BusinessDeclarationSession.from_dict(binding.record.composition["business_session"])
    owner = session.handles.resolve_object(args.owner_handle)
    child = session.handles.resolve_object(args.child_handle)
    revalidate_live_objects(session.handles, (owner, child), read_call=binding.read_call)
    proof = capture(detected_version, owner.object_id, child.object_id, read=binding.read_call)
    captured = []
    def bind(current):
        handles = BusinessHandleRegistry.from_dict(current.handles.as_dict())
        captured.append(handles.bind_property_target(proof))
        return current.with_handle_registry(handles)
    record = binding.store.apply_business_update(args.draft_id, task_authority=args.task_authority,
        expected_revision=args.expected_revision, schema_digest=operation_draft_schema_digest(binding.record.operation, detected_version),
        composer_digest=operation_composer_digest(binding.record.operation, detected_version), context=binding.context,
        update=bind, event_type="handles.bound")
    payload = operation_draft_payload(args.command, record, offline=False, state_dir=args.state_dir, task_authority=args.task_authority)
    payload["bound_context"] = {"handle": captured[0].handle, "context_id": proof["context_id"],
        "business_role": "switch_child_context", "native_identity": proof["rows"]["context"]}
    payload["next_actions"] = {"discover_fields": gateway_copy.transaction_next_command("draft-discover-fields", ["draft-discover-fields", record.draft_id,
        "--task-authority", args.task_authority, "--expected-revision", str(record.revision), "--object-handle", captured[0].handle,
        "--meaning", "<requested-property-meaning>"], state_dir=args.state_dir)}
    return payload


def _require_binding_role(args, binding, adapter, detected_version):
    role_declaration = adapter.role_declaration
    if role_declaration is None:
        business_contract = adapter.contract(detected_version)
        contract_binding = business_contract.get("binding")
        contract_roles = (
            tuple(contract_binding.get("roles", ()))
            if isinstance(contract_binding, Mapping)
            else ()
        )
        role_required = (
            contract_binding.get("role_required") is True
            if isinstance(contract_binding, Mapping)
            else False
        )
        if (
            isinstance(contract_binding, Mapping)
            and contract_binding.get("available") is False
        ):
            raise GatewayInputError(
                f"Business object roles are unavailable for {binding.record.operation}"
            )
        if args.role is not None and not contract_roles:
            raise GatewayInputError(
                f"Business object roles are unavailable for {binding.record.operation}"
            )
        if args.role is not None and args.role not in contract_roles:
            raise GatewayInputError(
                "Business object binding requires one disclosed role: "
                + ", ".join(contract_roles)
            )
        if role_required and args.role is None:
            raise GatewayInputError(
                "Business object binding requires one disclosed role: "
                + ", ".join(contract_roles)
            )
    else:
        raw_session = (
            binding.record.composition.get("business_session")
            if binding.record.composition is not None
            else None
        )
        bound_count = (
            0
            if raw_session is None
            else len(
                BusinessDeclarationSession.from_dict(raw_session).handles.as_dict()[
                    "objects"
                ]
            )
        )
        if bound_count >= len(role_declaration.roles):
            raise GatewayInputError(
                "Every business object role is already bound; submit the declaration"
            )
        expected_role = role_declaration.roles[bound_count]
        if args.role != expected_role:
            raise GatewayInputError(
                f"The next business object binding requires --role {expected_role}"
            )


def _read_object_target(args, binding, *, common, detected_version, env, live_info):
    closed_selector = getattr(args, "_business_object_selector", None)
    if not isinstance(closed_selector, _BusinessObjectSelector):
        raise GatewayInputError(
            "Business object selector preflight evidence is unavailable."
        )
    if args.verified_created_from is not None:
        snapshot = resolve_transaction_store(args, env=env).load_snapshot(args.verified_created_from)
        artifact = snapshot.preview.artifact
        request = artifact.get("request", {})
        selected_result = getattr(args, "created_result_handle", None)
        allowed_operations = {"object.create", "object.set"} if selected_result is not None else {"object.create"}
        allowed_states = {TransactionState.VERIFIED} if selected_result is not None else {
            TransactionState.VERIFIED, TransactionState.VERIFICATION_FAILED}
        if request.get("operation") not in allowed_operations or snapshot.record.state not in allowed_states:
            raise GatewayInputError("Staged configuration requires recorded independent creation verification; diagnose uncertainty without replaying creation.")
        if artifact.get("connection_configuration") != selected_connection_binding(env):
            raise GatewayInputError("Creation connection configuration changed; its identity cannot authorize this staged binding.")
        current_guard = build_project_guard(endpoint=common["endpoint"], version=detected_version,
                                            live_info=live_info, project=binding.project)
        if artifact.get("project_guard") != current_guard:
            raise GatewayInputError("Creation project/runtime context changed; stop staged configuration and diagnose the exact object read-only.")
        verifications = [event.get("details", {}).get("verification", {}) for event in snapshot.events
                         if event.get("event_type") == "verification_recorded"]
        if selected_result is None:
            identity = (_verified_created_root_identity(verifications[0]) if len(verifications) == 1 else None)
        else:
            from wwise_waapi.creation_observations import verified_created_occurrence_identity
            identity = (verified_created_occurrence_identity(verifications[0], selected_result) if len(verifications) == 1 else None)
        if identity is None:
            raise GatewayInputError("No independent verified created identity matches this transaction/selection; diagnose the object read-only and never guess or repeat creation.")
        closed_selector = _BusinessObjectSelector(
            request={"from": {"id": [identity["id"]]}}, kind="verified-created-node" if selected_result is not None else "verified-created-root",
            expected_id=identity["id"], expected_name=identity["name"],
            expected_type=identity["type"], expected_path=identity["path"],
            expected_class_id=identity.get("classId"),
        )
    raw = binding.read_call(
        OBJECT_GET_URI,
        closed_selector.request,
        {"return": ["id", "name", "type", "path", "classId"]},
    )
    rows = raw.get("return")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], Mapping):
        candidates = [
            {
                field: row[field]
                for field in ("id", "name", "type", "path")
                if field in row
            }
            for row in (rows[:2] if isinstance(rows, list) else [])
            if isinstance(row, Mapping)
        ]
        raise GatewayResultShapeError(
            "Exact business object binding requires one live Wwise object row.",
            details={
                "actual_count": len(rows) if isinstance(rows, list) else None,
                "candidates": candidates,
            },
            error_code="BUSINESS_OBJECT_NOT_UNIQUE",
        )
    row = dict(rows[0])
    owned_identity = None
    try:
        from wwise_waapi.documented_list_fields import capture_owned_empty_identity
        owned_identity = capture_owned_empty_identity(detected_version, row, read=binding.read_call)
        identity = normalize_live_object_identity(row, owned_identity=owned_identity, version=detected_version)
    except ValueError as exc:
        raise GatewayResultShapeError(
            "Exact business object binding returned a malformed live identity.",
            details={"required_fields": ["id", "name", "type", "path"]},
            error_code="BUSINESS_OBJECT_BINDING_MISMATCH",
        ) from exc
    row.update(
        {
            "id": identity.object_id,
            "name": identity.name,
            "type": identity.object_type,
            "path": identity.path,
        }
    )
    if identity.object_type == "BlendTrack" and not identity.path.startswith("\\") and closed_selector.kind != "id":
        raise GatewayInputError("A BlendTrack relative display identity requires its exact canonical GUID selector")
    if (
        (
            closed_selector.expected_id is not None
            and identity.object_id != closed_selector.expected_id.upper()
        )
        or (
            closed_selector.expected_path is not None
            and identity.path != closed_selector.expected_path
        )
        or (
            closed_selector.expected_type is not None
            and identity.object_type != closed_selector.expected_type
        )
        or (
            closed_selector.expected_name is not None
            and identity.name != closed_selector.expected_name
        )
        or (closed_selector.expected_class_id is not None
            and (type(row.get("classId")) is not int or row["classId"] != closed_selector.expected_class_id))
    ):
        raise GatewayResultShapeError(
            "Live business object row does not match its exact selector.",
            details={"required_fields": ["id", "name", "type", "path"]},
            error_code="BUSINESS_OBJECT_BINDING_MISMATCH",
        )
    return closed_selector, row, identity, owned_identity


def _resolve_business_kind(args, binding, adapter, *, detected_version, closed_selector, row, identity):
    role_live_type = (
        core_business_role_live_type(binding.record.operation, detected_version, args.role)
        if adapter.family == "core-project-object" else None
    )
    if role_live_type is not None and identity.object_type != role_live_type:
        raise GatewayResultShapeError(
            "Live business object class does not match its Gateway-owned role.",
            details={"role": args.role, "expected_type": role_live_type, "actual_type": identity.object_type},
            error_code="BUSINESS_OBJECT_BINDING_MISMATCH",
        )
    compatible_business_kinds = semantic_kinds_for_live_type(
        str(row["type"]),
        version=detected_version,
    )
    semantic_kind: str | None = None
    business_kind_source: str | None = None
    if adapter.requires_sound_subtype and str(row["type"]).casefold() == "sound":
        subtype_raw = binding.read_call(
            OBJECT_GET_URI,
            {"from": {"id": [str(row["id"])]}},
            {"return": ["id", "@IsVoice"]},
        )
        subtype_rows = subtype_raw.get("return")
        if (
            not isinstance(subtype_rows, list)
            or len(subtype_rows) != 1
            or not isinstance(subtype_rows[0], Mapping)
            or str(subtype_rows[0].get("id", "")).upper()
            != str(row["id"]).upper()
            or type(subtype_rows[0].get("@IsVoice")) is not bool
        ):
            raise GatewayResultShapeError(
                "Live Sound binding requires one exact IsVoice readback.",
                details={"required_fields": ["id", "@IsVoice"]},
                error_code="BUSINESS_OBJECT_SUBTYPE_UNRESOLVED",
            )
        semantic_kind = (
            "sound-voice" if subtype_rows[0]["@IsVoice"] else "sound-sfx"
        )
        business_kind_source = "live_sound_voice_discriminator"
    elif set(compatible_business_kinds) == {
        "random-container",
        "sequence-container",
    }:
        subtype_raw = binding.read_call(
            OBJECT_GET_URI,
            {"from": {"id": [str(row["id"])]}},
            {"return": ["id", "@RandomOrSequence"]},
        )
        subtype_rows = subtype_raw.get("return")
        if (
            not isinstance(subtype_rows, list)
            or len(subtype_rows) != 1
            or not isinstance(subtype_rows[0], Mapping)
            or str(subtype_rows[0].get("id", "")).upper()
            != str(row["id"]).upper()
            or type(subtype_rows[0].get("@RandomOrSequence")) is not int
            or subtype_rows[0]["@RandomOrSequence"] not in {0, 1}
        ):
            raise GatewayResultShapeError(
                "Live Random/Sequence binding requires one exact discriminator readback.",
                details={"required_fields": ["id", "@RandomOrSequence"]},
                error_code="BUSINESS_OBJECT_KIND_UNRESOLVED",
            )
        semantic_kind = (
            "random-container"
            if subtype_rows[0]["@RandomOrSequence"] == 1
            else "sequence-container"
        )
        business_kind_source = "live_random_or_sequence_discriminator"
    business_kind_candidates = compatible_business_kinds
    business_kind = (
        semantic_kind
        or (
            business_kind_candidates[0]
            if len(business_kind_candidates) == 1
            else None
        )
    )
    if role_live_type is not None:
        # The contract role and exact live class provide the comparison noun;
        # no user label or global SemanticKind/create-kind table is involved.
        business_kind = args.role
        business_kind_candidates = (args.role,)
        business_kind_source = "closed_role_live_type"
    elif binding.record.operation == "object.setReference" and args.role is None:
        # This adapter's first bound object is the existing field owner. Later
        # reference targets do not inherit its operation-local comparison role.
        raw_session = binding.record.composition.get("business_session")
        source_unbound = raw_session is None or not BusinessDeclarationSession.from_dict(
            raw_session
        ).handles.as_dict()["objects"]
        source_kind = (existing_reference_source_business_kind(
            binding.record.operation, detected_version, str(row["type"])
        ) if source_unbound else None)
        if source_kind is not None:
            business_kind = source_kind
            business_kind_candidates = (source_kind,)
            business_kind_source = "named_reference_source_live_type"
    elif (
        business_kind is None
        and isinstance(args.role, str)
        and closed_selector.expected_type is not None
    ):
        business_kind = args.role
        business_kind_source = "closed_role_exact_type_selector"
    if business_kind is None:
        business_kind = stable_bound_business_kind_for_live_type(
            str(row["type"]),
            version=detected_version,
        )
        if business_kind is not None:
            business_kind_source = "stable_live_type"
    return semantic_kind, business_kind, business_kind_candidates, business_kind_source


def dispatch_business_object_binding(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    _require_binding_role(args, binding, adapter, detected_version)
    closed_selector, row, identity, owned_identity = _read_object_target(
        args, binding, common=common, detected_version=detected_version, env=env, live_info=live_info,
    )
    semantic_kind, business_kind, business_kind_candidates, business_kind_source = _resolve_business_kind(
        args, binding, adapter, detected_version=detected_version,
        closed_selector=closed_selector, row=row, identity=identity,
    )
    captured: list[Any] = []

    def bind(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        handles = BusinessHandleRegistry.from_dict(current.handles.as_dict())
        bound = handles.bind_object(
            object_id=str(row["id"]),
            name=str(row["name"]),
            object_type=str(row["type"]),
            path=str(row["path"]),
            semantic_kind=semantic_kind,
            role=args.role,
            class_id=row.get("classId") if owned_identity is not None or row["type"] == "PluginInnerObject" and row["name"] == "" else None,
            owned_identity=owned_identity,
        )
        captured.append(bound)
        return current.with_handle_registry(handles)

    schema_digest = operation_draft_schema_digest(
        binding.record.operation,
        detected_version,
    )
    composer_digest = operation_composer_digest(
        binding.record.operation,
        detected_version,
    )
    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        context=binding.context,
        update=bind,
        event_type="handles.bound",
    )
    bound = captured[0]
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
            "bound_object": {
                "handle": bound.handle,
                "name": bound.name,
                "type": bound.object_type,
                "business_kind": business_kind,
                "business_kind_resolution": {
                    "status": (
                        "resolved" if business_kind is not None else "ambiguous"
                    ),
                    "candidates": list(business_kind_candidates),
                    "reflected_type": str(row["type"]),
                    **(
                        {}
                        if business_kind_source is None
                        else {"source": business_kind_source}
                    ),
                },
                "semantic_kind": bound.semantic_kind,
                **({} if bound.role is None else {"role": bound.role}),
            },
        }
    )
    if binding.record.operation == "object.set":
        bound_payload = payload.get("bound_object")
        if isinstance(bound_payload, dict):
            bound_payload["path"] = bound.path
        draft = payload.get("draft")
        continuation = (
            draft.get("next_action_binding")
            if isinstance(draft, Mapping)
            else None
        )
        routes = (
            continuation.get("object_binding")
            if isinstance(continuation, dict)
            else None
        )
        selector_route = (
            "by_id"
            if args.object_id is not None
            else "by_path_segments"
            if args.object_path_segment is not None
            else "event_action_by_event_path_segments"
            if args.event_action_of_path_segment is not None
            else None
        )
        if isinstance(continuation, dict):
            continuation.pop("declare_new", None)
            if (
                isinstance(routes, Mapping)
                and selector_route is not None
                and selector_route in routes
            ):
                continuation["object_binding"] = {
                    "repeat_selector_form": selector_route,
                    selector_route: routes[selector_route],
                }
            else:
                continuation.pop("object_binding", None)
    return payload
