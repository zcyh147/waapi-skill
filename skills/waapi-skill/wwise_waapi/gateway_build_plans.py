"""Bind SoundBank and exact artifact declarations to a live Draft."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .dispatcher import WwiseDispatcher
from .exact_artifact_business import exact_artifact_evidence_from_request
from .exact_artifact_business_cli import (
    ExactArtifactBusinessCliError,
    exact_artifact_plan_from_namespace,
)
from .gateway_boundaries import command_line_host_required_payload
from .gateway_config import resolve_transaction_state_directory
from .gateway_draft_binding import _open_business_binding
from .gateway_errors import GatewayInputError
from .gateway_plan_update import apply_plan_update, load_plan_session
from .gateway_transport import GatewayConnection
from .operation_drafts import OperationDraftStore
from .soundbank_business_cli import SoundBankBusinessCliError, soundbank_plan_from_namespace


def dispatch_business_soundbank_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind and validate one complete SoundBank plan without dispatching it."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if not adapter.accepts_update_command(args.command):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    load_plan_session(binding, scope="SoundBank plan")
    try:
        plan = soundbank_plan_from_namespace(
            args,
            operation=binding.record.operation,
        )
    except SoundBankBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        candidate = current.with_settings({"soundbank_plan": plan})
        adapter.materialize(candidate)
        return candidate

    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )


def dispatch_business_exact_artifact_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind one exact artifact plan without exposing its native loader."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if (
        pending.operation == "lua.executeCliFile"
        and live_info.get("isCommandLine") is not True
    ):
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
    )
    adapter = business_adapter(binding.record.operation)
    if not adapter.accepts_update_command(args.command):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    load_plan_session(binding, scope="artifact plan")
    try:
        plan = exact_artifact_plan_from_namespace(
            args,
            operation=binding.record.operation,
        )
    except ExactArtifactBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        provisional = current.with_settings({"artifact_plan": plan})
        request = adapter.materialize(provisional)
        settings: dict[str, Any] = {"artifact_plan": plan}
        evidence = exact_artifact_evidence_from_request(
            binding.record.operation,
            request,
        )
        if evidence is not None:
            settings["artifact_evidence"] = evidence
        candidate = current.with_settings(settings)
        adapter.materialize(candidate)
        return candidate

    return apply_plan_update(
        args, binding, update=update, detected_version=detected_version, common=common,
    )
