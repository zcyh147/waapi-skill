"""Render Gateway continuations with one authoritative executable command."""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from typing import Any, Sequence

from .gateway_errors import GatewayInputError
from .platform_commands import (
    GATEWAY_SHELL_TOOL_TIMEOUT_MS,
    PlatformCommandError,
    WINDOWS_MODEL_COMMAND_FAMILY,
    WINDOWS_POWERSHELL_ENCODED_FAMILY,
    encode_posix_gateway_argv,
    encode_windows_model_argv,
    encode_windows_powershell_argv,
)


GATEWAY_RUNNER_PATH = Path(__file__).resolve().parents[1] / "scripts" / "run.py"
TRANSACTION_NEXT_COMMAND_CONTRACT = "waapi-skill.gateway-next-command/v2"
TRANSACTION_COMMAND_COPY_INSTRUCTION_CONTRACT = (
    "waapi-skill.gateway-command-copy-instruction/v2"
)
OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT = (
    "waapi-skill.operation-draft-command-copy-instruction/v1"
)


def transaction_next_command(
    command: str,
    gateway_argv: Sequence[str],
    *,
    state_dir: str | Path | None = None,
    requires_explicit_user_confirmation: bool = False,
    requires_later_user_message: bool = False,
) -> dict[str, Any]:
    """Return one canonical continuation without model-rebuilt path segments."""

    normalized = [str(value) for value in gateway_argv]
    full_argv = [
        "python",
        GATEWAY_RUNNER_PATH.as_posix(),
        "gateway.py",
    ]
    if state_dir is not None:
        configured_state_dir = Path(state_dir)
        if not configured_state_dir.is_absolute():
            raise GatewayInputError("continuation state directory must be absolute")
        normalized_state_dir = configured_state_dir.resolve(strict=False)
        full_argv.extend(["--state-dir", str(normalized_state_dir)])
    full_argv.extend(normalized)
    payload: dict[str, Any] = {
        "contract": TRANSACTION_NEXT_COMMAND_CONTRACT,
        "command": command,
        "gateway_argv": normalized,
        "full_argv": full_argv,
        "copy_exactly": True,
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
    }
    if requires_explicit_user_confirmation:
        payload["requires_explicit_user_confirmation"] = True
    if requires_later_user_message:
        payload["requires_later_user_message"] = True
    model_command: str | None = None
    if os.name == "nt":
        payload["shell_family"] = WINDOWS_POWERSHELL_ENCODED_FAMILY
        shell_command = encode_windows_powershell_argv(full_argv)
        try:
            model_command = encode_windows_model_argv(full_argv)
        except PlatformCommandError:
            model_command = None
    else:
        payload["shell_family"] = "posix-sh"
        shell_command = encode_posix_gateway_argv(full_argv)
    if model_command is not None:
        payload["shell_command"] = shell_command
        payload["model_shell_family"] = WINDOWS_MODEL_COMMAND_FAMILY
    payload["copy_instruction"] = {
        "contract": TRANSACTION_COMMAND_COPY_INSTRUCTION_CONTRACT,
        "source_field": (
            "model_command" if model_command is not None else "shell_command"
        ),
        "action": "execute_verbatim_as_one_shell_tool_call",
        "forbidden_transformations": [
            "reconstruct",
            "shorten",
            "normalize",
            "substitute_path_segments",
            "select_another_field",
        ],
    }
    if model_command is not None:
        payload["model_command"] = model_command
    else:
        payload["shell_command"] = shell_command
    return payload


def operation_draft_copy_command(
    full_argv: Sequence[str],
    *,
    platform_name: str | None = None,
) -> str:
    """Render one exact compact Draft continuation for the active shell host."""

    active_platform = os.name if platform_name is None else platform_name
    normalized = [str(value) for value in full_argv]
    if active_platform == "nt":
        try:
            return encode_windows_model_argv(normalized)
        except PlatformCommandError:
            return encode_windows_powershell_argv(normalized)
    return shlex.join(normalized)


def operation_draft_prefix_copy_binding(
    full_argv: Sequence[str],
    *,
    append_action: str = "copy_verbatim_then_append_complete_typed_action_groups",
) -> dict[str, Any]:
    """Return one copy-ready Draft prefix plus its closed append policy."""

    normalized = [str(value) for value in full_argv]
    return {
        "fixed_argv_prefix": normalized,
        "fixed_argv_prefix_copy": operation_draft_copy_command(normalized),
        "fixed_argv_prefix_copy_instruction": {
            "contract": OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT,
            "source_field": "fixed_argv_prefix_copy",
            "action": append_action,
            "forbidden_transformations": [
                "reconstruct",
                "shorten",
                "normalize",
                "substitute_path_segments",
                "select_another_field",
            ],
            "opaque_token_guard": {
                "task_authority": {
                    "prefix": "da1-",
                    "hex_characters_after_prefix": 40,
                    "truncate_to_32_hex_characters": "invalid",
                }
            },
        },
    }


def operation_draft_exact_copy_binding(
    full_argv: Sequence[str],
) -> dict[str, Any]:
    """Return one complete Draft command with a closed exact-copy policy."""

    normalized = [str(value) for value in full_argv]
    return {
        "fixed_full_argv": normalized,
        "copy_command": operation_draft_copy_command(normalized),
        "copy_exactly": True,
        "copy_instruction": {
            "contract": OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT,
            "source_field": "copy_command",
            "action": "copy_and_execute_verbatim_once",
            "forbidden_transformations": [
                "reconstruct",
                "shorten",
                "normalize",
                "substitute_path_segments",
                "select_another_field",
            ],
            "opaque_token_guard": {
                "task_authority": {
                    "prefix": "da1-",
                    "hex_characters_after_prefix": 40,
                    "truncate_to_32_hex_characters": "invalid",
                }
            },
        },
    }
