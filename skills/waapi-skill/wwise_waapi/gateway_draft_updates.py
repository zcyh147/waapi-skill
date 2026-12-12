"""Check adapter and revision authority before committing one business update."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .gateway_config import resolve_transaction_state_directory
from .gateway_draft_field_updates import field_change_update, rtpc_update
from .gateway_draft_import_updates import add_media_update, import_batch_update
from .gateway_draft_object_updates import (
    clear_list_update,
    declare_or_revise_update,
    object_change_update,
    remove_update,
    role_update,
    settings_update,
)
from .gateway_draft_view import operation_draft_payload
from .gateway_errors import GatewayInputError
from .gateway_schema_binding import operation_draft_schema_digest
from .operation_composer import operation_composer_digest
from .operation_drafts import OperationDraftStore
from .operation_registry import operation_uses_business_declaration


def dispatch_offline_business_draft_update(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> dict[str, Any]:
    store = OperationDraftStore(resolve_transaction_state_directory(args, env=env))
    inspected = store.inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if not operation_uses_business_declaration(
        inspected.operation,
        inspected.version,
    ):
        raise GatewayInputError("This Draft has no Business Declaration Adapter")
    adapter = business_adapter(inspected.operation)
    if not adapter.accepts_update_command(args.command):
        raise GatewayInputError(
            f"{inspected.operation} does not expose {args.command}"
        )
    if (
        getattr(args, "switch_value", None) is not None
        and adapter.family != "audio-import"
    ):
        raise GatewayInputError(
            "--switch-value is available only for audio.import business declarations"
        )
    raw_session = (
        inspected.composition.get("business_session")
        if inspected.composition is not None
        else None
    )
    if raw_session is None:
        raise GatewayInputError(
            "Bind one exact live project object before adding business declarations"
        )
    session = BusinessDeclarationSession.from_dict(raw_session)
    role_declaration = adapter.role_declaration
    if args.command == "draft-declare-import-batch":
        update, event_type = import_batch_update(adapter, args, session)
    elif args.command == "draft-add-media":
        update, event_type = add_media_update(adapter, args)
    elif args.command == "draft-clear-object-list":
        update, event_type = clear_list_update(adapter, args, session)
    elif args.command == "draft-declare-field-change":
        update, event_type = field_change_update(adapter, args, inspected, session)
    elif args.command == "draft-declare-rtpc":
        update, event_type = rtpc_update(adapter, args, inspected, session)
    elif args.command == "draft-declare-object-change":
        update, event_type = object_change_update(adapter, args, inspected, session)
    elif (
        role_declaration is not None
        and args.command == role_declaration.command
    ):
        update, event_type = role_update(adapter, args, role_declaration)
    elif args.command == "draft-business-configure":
        update, event_type = settings_update(adapter, args, inspected, session)
    elif args.command == "draft-remove-declaration":
        update, event_type = remove_update(adapter, args, inspected)
    else:
        update, event_type = declare_or_revise_update(adapter, args, inspected, session)
    schema_digest = operation_draft_schema_digest(
        inspected.operation,
        inspected.version,
    )
    composer_digest = operation_composer_digest(
        inspected.operation,
        inspected.version,
    )
    record = store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        context=session.context,
        update=update,
        event_type=event_type,
    )
    return operation_draft_payload(
        args.command,
        record,
        state_dir=args.state_dir,
        prior_record=inspected,
        task_authority=args.task_authority,
    )
