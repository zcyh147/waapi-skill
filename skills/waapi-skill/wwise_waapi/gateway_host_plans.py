"""Enforce host-specific declarations for CLI, Console, Authoring UI and debug controls."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .authoring_ui_business import (
    append_authoring_ui_command,
    validate_authoring_ui_business_session,
)
from .authoring_ui_business_cli import (
    AuthoringUiBusinessCliError,
    authoring_ui_command_from_namespace,
    authoring_ui_plan_from_namespace,
)
from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .cli_console_business_cli import CliConsoleBusinessCliError, cli_console_plan_from_namespace
from .console_project_operations import CONSOLE_PROJECT_LOAD_URIS
from .debug_business_cli import DebugBusinessCliError, debug_intent_from_namespace
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import authoring_host_required_payload, command_line_host_required_payload
from .gateway_config import resolve_transaction_state_directory
from .gateway_draft_binding import _open_business_binding
from .gateway_errors import GatewayInputError
from .gateway_plan_update import apply_plan_update, load_plan_session
from .gateway_transaction_limits import transaction_verify_terminal_budget
from .gateway_transport import GatewayConnection
from .host_ui_debug_business_cli import (
    HostUiDebugBusinessCliError,
    host_ui_debug_plan_from_namespace,
)
from .operation_drafts import OperationDraftStore
from .operation_registry import parse_operation_request


def dispatch_business_cli_console_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind one complete high-level CLI/Console plan to the live host."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if live_info.get("isCommandLine") is not True:
        return command_line_host_required_payload(
            command=args.command,
            live_info=live_info,
            common=common,
            operation=pending.operation,
        )
    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
        allow_no_project=pending.operation in CONSOLE_PROJECT_LOAD_URIS,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "cli-console-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    load_plan_session(binding, scope="CLI/Console plan")
    try:
        plan = cli_console_plan_from_namespace(
            args,
            operation=binding.record.operation,
            version=detected_version,
        )
    except CliConsoleBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        candidate = current.with_settings({"cli_console_plan": plan})
        adapter.materialize(candidate)
        return candidate

    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )


def dispatch_business_host_ui_debug_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind one complete test-tone or Authoring-project business plan."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if (
        pending.operation.startswith("ak.wwise.ui.project.")
        and live_info.get("isCommandLine") is not False
    ):
        return authoring_host_required_payload(
            api=None,
            command=args.command,
            live_info=live_info,
            common=common,
            operation=pending.operation,
        )
    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
        allow_no_project=pending.operation in {
            "ak.wwise.ui.project.create",
            "ak.wwise.ui.project.open",
            "ak.wwise.ui.project.close",
        },
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "host-ui-debug-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    load_plan_session(binding, scope="host/UI/Debug plan")
    try:
        plan = host_ui_debug_plan_from_namespace(
            args,
            operation=binding.record.operation,
            version=detected_version,
        )
    except HostUiDebugBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings({"host_ui_debug_plan": plan})
        materialized = parse_operation_request(
            adapter.materialize(candidate), expected_version=detected_version).as_dict()
        transaction_verify_terminal_budget(materialized)
        return candidate

    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )


def dispatch_business_authoring_ui_update(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one closed Authoring UI plan stage on an Authoring host."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if live_info.get("isCommandLine") is not False:
        return authoring_host_required_payload(
            api=None,
            command=args.command,
            live_info=live_info,
            common=common,
            operation=pending.operation,
        )
    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "authoring-ui-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    load_plan_session(binding, scope="Authoring UI plan")
    try:
        if args.command == "draft-declare-ui-plan":
            plan = authoring_ui_plan_from_namespace(
                args,
                operation=binding.record.operation,
            )

            def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
                candidate = current.with_settings({"ui_plan": plan})
                validate_authoring_ui_business_session(
                    binding.record.operation,
                    candidate,
                )
                if adapter.is_complete(candidate):
                    parse_operation_request(
                        adapter.materialize(candidate),
                        expected_version=detected_version,
                    )
                return candidate

        else:
            if binding.record.operation != "ui.commands.register":
                raise GatewayInputError(
                    "draft-add-ui-command is available only for ui.commands.register"
                )
            command = authoring_ui_command_from_namespace(args)

            def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
                candidate = append_authoring_ui_command(current, command)
                validate_authoring_ui_business_session(
                    binding.record.operation,
                    candidate,
                )
                if adapter.is_complete(candidate):
                    parse_operation_request(
                        adapter.materialize(candidate),
                        expected_version=detected_version,
                    )
                return candidate

    except AuthoringUiBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc
    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )


def dispatch_business_debug_intent(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one closed Debug business intent without native request fields."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "debug-host-control" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    load_plan_session(binding, scope="Debug intent")
    try:
        intent = debug_intent_from_namespace(
            args,
            operation=binding.record.operation,
        )
    except DebugBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings({"debug_intent": intent})
        parse_operation_request(
            adapter.materialize(candidate),
            expected_version=detected_version,
        )
        return candidate

    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )
