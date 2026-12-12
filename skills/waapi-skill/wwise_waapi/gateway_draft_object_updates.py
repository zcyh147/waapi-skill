"""Prepare atomic object declaration edits for the current Draft revision."""

from __future__ import annotations

from typing import Any

from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import (
    AnonymousListTarget,
    ExistingObjectTarget,
    NewDescendantTarget,
    business_repair,
)
from .gateway_draft_binding import _object_lifecycle_handles_by_role
from .gateway_draft_values import (
    _parse_audio_import_business_fields,
    _parse_object_graph_business_fields,
)
from .gateway_errors import GatewayInputError
from .object_graph_business import validate_object_graph_draft


def clear_list_update(adapter, args, session):
    existing = [
        row
        for row in session.declarations
        if row.declaration_id == args.declaration_id
    ]
    if len(existing) > 1:  # pragma: no cover - session invariant
        raise RuntimeError("business declaration id is not unique")

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        matches = [
            row
            for row in current.declarations
            if row.declaration_id == args.declaration_id
        ]
        if not matches:
            candidate = current.with_existing_declaration(
                declaration_id=args.declaration_id,
                target=ExistingObjectTarget(args.object_handle),
                fields={
                    "clear_object_lists": [args.list_name],
                    "list_behavior": "replace-all",
                },
            )
        else:
            row = matches[0]
            exact_owner = (
                row.target.object_handle if isinstance(row.target, ExistingObjectTarget) else row.result_handle
            )
            if exact_owner != args.object_handle:
                raise business_repair(
                    "DECLARATION_TARGET_MISMATCH",
                    field="object_handle",
                    draft_revision=current.revision,
                    action="reuse this declaration id only for its exact bound or planned owner",
                )
            fields = dict(row.fields)
            raw_names = fields.get("clear_object_lists", [])
            if not isinstance(raw_names, list):  # pragma: no cover
                raise RuntimeError("clear_object_lists state must be a list")
            fields["clear_object_lists"] = [*raw_names, args.list_name]
            fields["list_behavior"] = "replace-all"
            candidate = current.revise_declaration(
                declaration_id=args.declaration_id,
                fields=fields,
            )
        adapter.materialize(candidate)
        return candidate

    event_type = "declaration.revised" if existing else "declaration.added"
    return update, event_type


def object_change_update(adapter, args, inspected, session):
    lifecycle_contract = adapter.contract(inspected.version)
    lifecycle_roles = list(lifecycle_contract["binding"]["roles"])
    lifecycle_handles = _object_lifecycle_handles_by_role(
        session,
        lifecycle_roles,
    )
    missing_roles = [
        role for role in lifecycle_roles if role not in lifecycle_handles
    ]
    if missing_roles:
        raise GatewayInputError(
            "Bind every disclosed object-lifecycle role before declaration: "
            + ", ".join(missing_roles)
        )
    fields = {
        name: value
        for name, value in (
            ("new_name", args.new_name),
            ("notes", args.notes),
            ("name_conflict", args.name_conflict),
            ("add_to_source_control", args.add_to_source_control),
            ("verify_saved_source", args.verify_saved_source),
            (
                "check_out_from_source_control",
                args.check_out_from_source_control,
            ),
        )
        if value is not None
    }
    if "parent" in lifecycle_handles:
        fields["parent_handle"] = lifecycle_handles["parent"]

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        candidate = current.with_existing_declaration(
            declaration_id="change",
            target=ExistingObjectTarget(lifecycle_handles["object"]),
            fields=fields,
        )
        adapter.materialize(candidate)
        return candidate

    event_type = "declaration.added"
    return update, event_type


def role_update(adapter, args, role_declaration):
    values = {
        name: getattr(args, name)
        for name in role_declaration.required_fields
    }

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        candidate = role_declaration.update(current, values)
        adapter.materialize(candidate)
        return candidate

    event_type = "declaration.added"
    return update, event_type


def settings_update(adapter, args, inspected, session):
    settings: dict[str, Any] = {}
    if adapter.family == "object-creation-graph":
        names = (
            (
                "add_to_source_control",
                "list_behavior",
                "name_conflict",
                "platform",
                "voice_source_completion",
            )
            if inspected.operation == "object.set"
            else (
                "add_to_source_control",
                "name_conflict",
                "platform",
                "replace_owner_handle",
            )
        )
        for name in names:
            value = getattr(args, name)
            if value is not None:
                settings[name] = value
    else:
        defaults = _parse_audio_import_business_fields(
            session,
            args.default,
            field_value_pairs=args.default_field_value,
            event_parent_handle=args.default_event_parent_handle,
            event_name=args.default_event_name,
            event_action=args.default_event_action,
        )
        if args.mode is not None:
            settings["mode"] = args.mode
        if args.add_to_source_control is not None:
            settings["add_to_source_control"] = args.add_to_source_control
        if args.check_out_from_source_control is not None:
            settings["check_out_from_source_control"] = (
                args.check_out_from_source_control
            )
        if defaults:
            settings["defaults"] = defaults
    if not settings:
        raise GatewayInputError(
            "Business configuration requires at least one explicit batch setting"
        )
    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        # Choosing transaction shape must not erase previously supplied
        # graph settings; ordinary configuration replacement stays intact.
        chosen = ({**current.settings, **settings} if "voice_source_completion" in settings else settings)
        candidate = current.with_settings(chosen)
        if adapter.family == "object-creation-graph" and candidate.declarations:
            validate_object_graph_draft(inspected.operation, candidate)
        return candidate

    event_type = "settings.revised"
    return update, event_type


def remove_update(adapter, args, inspected):
    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.remove_declaration(args.declaration_id)
        if adapter.family == "object-creation-graph":
            validate_object_graph_draft(inspected.operation, candidate)
        return candidate

    event_type = "declaration.removed"
    return update, event_type


def declare_or_revise_update(adapter, args, inspected, session):
    fields = (
        _parse_object_graph_business_fields(
            session,
            inspected.operation,
            args.field,
            field_value_pairs=args.field_value,
        )
        if adapter.family == "object-creation-graph"
        else _parse_audio_import_business_fields(
            session,
            args.field,
            switch_value=args.switch_value,
            allow_switch_value_pair=False,
            field_value_pairs=args.field_value,
            dialogue_event_handle=args.dialogue_event_handle,
            dialogue_event_parent_handle=args.dialogue_event_parent_handle,
            dialogue_event_name=args.dialogue_event_name,
            dialogue_condition=args.dialogue_condition,
            dialogue_probability=args.dialogue_probability,
            dialogue_weight=args.dialogue_weight,
            event_parent_handle=args.event_parent_handle,
            event_name=args.event_name,
            event_action=args.event_action,
        )
    )
    if args.command == "draft-declare-new":
        def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
            candidate = current.with_new_declaration(
                declaration_id=args.declaration_id,
                target=(AnonymousListTarget if args.name is None else NewDescendantTarget)(
                    parent_handle=args.parent_handle,
                    name="" if args.name is None else args.name,
                    kind=args.kind,
                ),
                fields=fields,
            )
            if adapter.family == "object-creation-graph":
                validate_object_graph_draft(inspected.operation, candidate)
            return candidate

        event_type = "declaration.added"
    elif args.command == "draft-declare-existing":
        def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
            candidate = current.with_existing_declaration(
                declaration_id=args.declaration_id,
                target=ExistingObjectTarget(args.object_handle),
                fields=fields,
            )
            if adapter.family == "object-creation-graph":
                validate_object_graph_draft(inspected.operation, candidate)
            return candidate

        event_type = "declaration.added"
    else:
        def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
            candidate = current.revise_declaration(
                declaration_id=args.declaration_id,
                fields=fields,
            )
            if adapter.family == "object-creation-graph":
                validate_object_graph_draft(inspected.operation, candidate)
            return candidate

        event_type = "declaration.revised"
    return update, event_type
