"""Manage one live transport and produce one terminal receipt per Gateway command."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from . import gateway_copy
from .gateway_cleanup import cancel_live_command, close_after_error, close_after_result
from .gateway_config import load_gateway_config, resolve_transaction_state_directory
from .gateway_connection import attach_gateway_session_context, detect_live_host, live_dispatcher
from .gateway_contracts import GATEWAY_RESULT_CONTRACT
from .gateway_encoding import bounded_gateway_label
from .gateway_errors import cleanup_failure_evidence, normalize_gateway_exception, require_mapping
from .gateway_query_originals import original_file_reference_match_requested
from .gateway_query_pages import project_successful_query_object_payload
from .gateway_topic_stream import mark_stream_terminal
from .gateway_transaction_policy import _verify_is_executed_project_transition
from .gateway_transaction_projection import (
    project_successful_transaction_verify_payload,
    transaction_verify_cleanup_projection_safe,
)
from .gateway_transport import ClientFactory, GatewayConnection, GatewayTransport
from .recovery import recovery_receipt
from .transactions import TransactionState


@dataclass
class GatewayCommand:
    """Keep one invocation's host observations and failure evidence through cleanup."""

    args: argparse.Namespace
    env: Mapping[str, str]
    runtime_endpoint: dict[str, Any] | None = None
    runtime_detected_version: str | None = None
    runtime_is_command_line: bool | None = None
    command_routing_started: bool = False
    cleanup_failure: BaseException | None = None

    def run_live(
        self,
        connection: GatewayConnection,
        *,
        client_factory: ClientFactory,
        dispatch_command: Callable[..., dict[str, Any]],
        stream_sink: Callable[[Mapping[str, Any]], None] | None,
    ) -> tuple[int, dict[str, Any]]:
        args = self.args
        self.runtime_endpoint = {
            "host": connection.host,
            "port": connection.port,
            "url": connection.url,
        }
        transport = GatewayTransport(connection.url, client_factory, deadline=connection.deadline)
        try:
            wait_for_project_transition = _verify_is_executed_project_transition(
                args,
                env=self.env,
            )
            live_info, detected_version, runtime_is_command_line = detect_live_host(
                connection, transport, wait_for_project_transition=wait_for_project_transition,
            )
            self.runtime_detected_version = detected_version
            self.runtime_is_command_line = runtime_is_command_line
            dispatcher = live_dispatcher(
                connection, transport, detected_version, runtime_is_command_line,
            )
            self.command_routing_started = True
            payload = dispatch_command(
                args,
                env=self.env,
                connection=connection,
                detected_version=detected_version,
                live_info=require_mapping(live_info, "getInfo response"),
                dispatcher=dispatcher,
                stream_sink=stream_sink,
            )
            if payload.get("ok"):
                connection.deadline.require_remaining(f"finalize {args.command}")
        except KeyboardInterrupt as cancellation:
            return self.finish(130, cancel_live_command(args, connection, transport, cancellation))
        except Exception as primary_exc:
            self.cleanup_failure = close_after_error(transport, primary_exc)
            raise
        else:
            payload, post_result_cleanup_failed = close_after_result(transport, payload)
        # Compact a successful result only once cleanup has proved safe.
        if (
            args.command == "verify"
            and not post_result_cleanup_failed
            and payload.get("ok") is True
            and payload.get("status") in (
                TransactionState.VERIFIED.value,
                TransactionState.RESULT_SCHEMA_CHECKED.value,
            )
            and transaction_verify_cleanup_projection_safe(payload.get("cleanup"))
        ):
            payload = project_successful_transaction_verify_payload(
                payload, state_dir=resolve_transaction_state_directory(args, env=self.env),
            )
        if (
            args.command == "query-object"
            and not original_file_reference_match_requested(args)
            and not post_result_cleanup_failed
        ):
            payload = project_successful_query_object_payload(
                payload,
                detail=args.detail,
            )
        if (
            args.command == "draft-check"
            and payload.get("query_layer") == "structured-builder"
            and not post_result_cleanup_failed
        ):
            payload = project_successful_query_object_payload(
                payload,
                detail=args.detail,
            )
        # ``ok`` describes the completed WAAPI/business operation. A non-zero exit
        # with ``ok: true`` means only post-result cleanup failed; callers must keep
        # mutation execution facts and must not infer that retrying is safe.
        exit_code = 2 if post_result_cleanup_failed else (0 if payload.get("ok") else 2)
        return self.finish(exit_code, payload)

    def failure(self, exc: Exception) -> tuple[int, dict[str, Any]]:
        args = self.args
        cleanup_failure = self.cleanup_failure
        normalized = normalize_gateway_exception(exc)
        details = normalized.get("details")
        if cleanup_failure is not None:
            merged_details = dict(details) if isinstance(details, Mapping) else {}
            merged_details["cleanup_failure"] = cleanup_failure_evidence(cleanup_failure)
            details = merged_details
        error_payload: dict[str, Any] = {
            "contract": GATEWAY_RESULT_CONTRACT,
            "ok": False,
            "status": "error",
            "command": getattr(args, "command", None),
            "error_code": normalized["error_code"],
            "message": normalized["message"],
            "details": details,
        }
        if normalized["error_code"] == "UNKNOWN_PROJECT_LANGUAGE" or (
            isinstance(details, Mapping) and isinstance(details.get("issues"), list) and any(
                isinstance(issue, Mapping) and issue.get("error_code") == "UNKNOWN_PROJECT_LANGUAGE"
                for issue in details["issues"]
            )
        ):
            error_payload["next_command"] = gateway_copy.transaction_next_command(
                "metadata", ["metadata", "types", "--meaning", "Language", "--page-size", "64"],
                state_dir=args.state_dir,
            )
        if getattr(args, "command", None) == "transaction-show" and isinstance(
            details, Mapping
        ):
            for key, maximum in (
                ("transaction_id", 128),
                ("state", 80),
                ("artifact_hash", 128),
            ):
                value = bounded_gateway_label(details.get(key), maximum)
                if value is not None:
                    error_payload[key] = value
        return self.finish(2, error_payload)

    def finish(self, exit_code: int, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        args = self.args
        enriched = dict(payload)
        try:
            recovery_policy = load_gateway_config(self.env).config.project_modification_policy
        except Exception:
            recovery_policy = "unavailable"
        recovery = recovery_receipt(
            enriched, policy=recovery_policy, command_routing_started=self.command_routing_started,
        )
        if recovery is not None:
            if "agent_result" in enriched:
                agent_result = enriched.pop("agent_result")
                enriched["recovery"] = recovery
                enriched["agent_result"] = agent_result
            else:
                enriched["recovery"] = recovery
        if args.command == "stream-topic":
            mark_stream_terminal(enriched)
        if self.runtime_endpoint is not None and "endpoint" not in enriched:
            enriched["endpoint"] = dict(self.runtime_endpoint)
        if self.runtime_detected_version is not None and "detected_version" not in enriched:
            enriched["detected_version"] = self.runtime_detected_version
        if self.runtime_is_command_line is not None and "is_command_line" not in enriched:
            enriched["is_command_line"] = self.runtime_is_command_line
            if "agent_result" in enriched:
                enriched["agent_result"] = enriched.pop("agent_result")
        if (
            (args.command.startswith("draft-") and args.command != "draft-start")
            or args.command == "transaction-show"
        ):
            # Draft and transaction continuations require opaque state emitted
            # by an earlier Gateway result in this conversation. That earlier
            # result already supplied the one-time session introduction.
            # Repeating it can push a complete continuation past the Agent's
            # visible shell frame, so return only the durable delta/review and
            # its exact next action.
            return exit_code, enriched
        return exit_code, attach_gateway_session_context(
            enriched,
            args=args,
            env=self.env,
        )
