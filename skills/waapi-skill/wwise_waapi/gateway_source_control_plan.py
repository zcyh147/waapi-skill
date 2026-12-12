"""Bind source control changes to exact files, objects and project roots."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Mapping

from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .dispatcher import WwiseDispatcher
from .gateway_config import load_gateway_config
from .gateway_draft_binding import _open_business_binding
from .gateway_errors import GatewayInputError
from .gateway_plan_update import apply_plan_update, load_plan_session
from .gateway_source_control_reads import _source_control_roots_from_project
from .gateway_transport import GatewayConnection
from .source_control_business_cli import (
    SourceControlBusinessCliError,
    source_control_plan_from_namespace,
)
from .source_control_business_contracts import SOURCE_CONTROL_SET_PROVIDER_URI


def dispatch_business_source_control_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one closed external source-control plan and sealed live roots."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "source-control-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    session = load_plan_session(binding, scope="source-control")
    try:
        plan = source_control_plan_from_namespace(
            args,
            operation=binding.record.operation,
        )
    except SourceControlBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc
    if binding.record.operation == SOURCE_CONTROL_SET_PROVIDER_URI:
        from wwise_waapi.source_control_profiles import capture_profile
        resolution = load_gateway_config(env)
        configured = resolution.config.source_control_profile
        plan = {"provider_profile_binding": capture_profile(config_file=resolution.external_path,
            profile_file=Path(configured) if configured is not None else None,
            state_root=binding.store.state_dir, project_root=Path(binding.project["path"]).parent)}
    if plan.get("object_files"):
        from wwise_waapi.source_control_object_files import capture_object_file_binding
        try:
            plan["object_file_binding"] = capture_object_file_binding(binding.record.operation, session,
                plan.pop("object_files"), read=binding.read_call)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    if plan.get("object_moves"):
        from wwise_waapi.source_control_object_moves import capture_move_inputs
        try:
            plan["object_move_inputs"] = capture_move_inputs(binding.record.operation, session,
                plan.pop("object_moves"), read=binding.read_call)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    roots = _source_control_roots_from_project(binding.project)

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings(
            {
                "source_control_roots": roots,
                "source_control_plan": plan,
            }
        )
        adapter.materialize(candidate)
        return candidate

    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )
