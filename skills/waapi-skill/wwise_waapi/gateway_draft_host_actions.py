"""Copy-ready host actions for the current business Draft."""

from __future__ import annotations

from typing import Any, Mapping

from .gateway_copy import operation_draft_prefix_copy_binding
from .gateway_draft_continuation import DraftContinuation
from .operation_registry import operation_business_contract
from .platform_commands import GATEWAY_SHELL_TOOL_TIMEOUT_MS


def debug_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_debug_intent_prefix = context.prefix("draft-declare-debug-intent")
    forbidden_inputs = context.forbidden_inputs
    record = context.record
    session = context.session
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": business_contract["responsibility_split"],
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "acknowledgement_literal",
            "native_uri",
            "native_request",
            "waapi_args",
            "waapi_options",
            "disconnect_classification",
            "retry_or_reconnect_plan",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is not None and adapter.is_complete(session):
        return {
            **shared,
            "required_next_phase": "check_complete_debug_business_intent",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    append = (
        ["exactly one of --enable or --disable"]
        if record.operation
        in {"debug.setAsserts", "debug.setAutomationMode"}
        else []
    )
    return {
        **shared,
        "required_next_phase": "declare_debug_business_intent",
        "declaration": {
            **operation_draft_prefix_copy_binding(
                declare_debug_intent_prefix,
                append_action=(
                    "copy_verbatim_then_append_the_stable_boolean_outcome"
                    if append
                    else "copy_and_execute_verbatim_once"
                ),
            ),
            "append": append,
            "submit_once": True,
            "native_request_input": "forbidden",
        },
    }


def authoring_ui_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    add_ui_command_prefix = context.prefix("draft-add-ui-command")
    check = context.prefix("draft-check")
    declare_ui_plan_prefix = context.prefix("draft-declare-ui-plan")
    forbidden_inputs = context.forbidden_inputs
    record = context.record
    session = context.session
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": operation_business_contract(
            record.operation,
            record.version,
        )["responsibility_split"],
        "business_contract": operation_business_contract(
            record.operation,
            record.version,
        ),
        "forbidden_inputs": [
            *forbidden_inputs,
            "native_command_id_for_registration",
            "source_authority",
            "host_platform",
            "acknowledgement_literal",
            "native_request",
            "revision_arithmetic",
            "request_fragment",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if record.operation in {
        "ui.commands.execute",
        "ui.commands.register",
        "ui.commands.unregister",
    }:
        shared["fresh_command_inventory"] = {
            "owner": "gateway",
            "agent_action": (
                "declare_the_user_requested_business_choice_without_an_"
                "extra_getCommands_or_request_schema_call"
            ),
            "validation_timing": "immediately_before_dispatch",
        }
    if session is not None and adapter.is_complete(session):
        return {
            **shared,
            "required_next_phase": "check_complete_authoring_ui_plan",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    if record.operation == "ui.commands.register" and session is not None:
        raw_plan = session.settings.get("ui_plan")
        commands = raw_plan.get("commands") if isinstance(raw_plan, Mapping) else None
        expected = raw_plan.get("command_count") if isinstance(raw_plan, Mapping) else None
        next_index = len(commands) if isinstance(commands, list) else 0
        handler_kinds = ["notification", "program"]
        if record.version in {"2023.1", "2024.1", "2025.1"}:
            handler_kinds.append("lua_script")
        return {
            **shared,
            "required_next_phase": "add_next_complete_ui_command",
            "command_index": next_index,
            "expected_command_count": expected,
            "declaration": {
                **operation_draft_prefix_copy_binding(
                    add_ui_command_prefix,
                    append_action="copy_verbatim_then_append_one_complete_ui_command",
                ),
                "append": [
                    "--key <stable-business-command-key>",
                    "--display-name <user-facing-name>",
                    f"--handler-kind {'|'.join(handler_kinds)}",
                    "[--handler-path <exact-user-supplied-existing-path>]",
                    "[--argument-token <one-exact-token>]... (lua_script only)",
                    "[--working-directory <exact-existing-directory>]",
                    "[--start-mode SingleSelectionSingleProcess|MultipleSelectionSingleProcessSpaceSeparated|MultipleSelectionMultipleProcesses]",
                    "[--redirect-outputs] (program/Windows only)",
                    "[--lua-module-directory <exact-existing-directory>]...",
                    "[--lua-selected-return <field>]...",
                    "[--default-shortcut <shortcut>]",
                    "[--context-menu-segment <Wwise-menu-segment>]...",
                    "[--context-visible-for <Wwise-object-type>]...",
                    "[--context-enabled-for <Wwise-object-type>]...",
                    "[--main-menu-segment <Wwise-menu-segment>]...",
                ],
                "submit_once": True,
            },
        }
    shapes = {
        "ui.captureScreen": [
            "[--view-name <exact-Wwise-view-name>]",
            "[--view-channel 1|2|3|4]",
            "[--rect <x> <y> <width> <height>]",
        ],
        "ui.commands.execute": [
            "--command-id <exact-user-requested-command-choice>",
            "[--command-object <exact-object-guid-or-command-operand>]...",
            "[--command-platform <exact-project-platform>]...",
            "[--value string|boolean|integer|number|null <exact-value>]",
            "[--command-file <exact-user-supplied-file>]... (2025.1 only)",
        ],
        "ui.commands.register": [
            "--command-count <number-of-user-requested-commands-1-to-32>",
        ],
        "ui.commands.unregister": [
            "either --registered-command-key <Gateway-derived-registration-key> [...]",
            "or --existing-command-id <exact-id-from-fresh-getCommands-choice> [...] --confirm-unknown-ownership",
        ],
    }
    return {
        **shared,
        "required_next_phase": "declare_authoring_ui_business_plan",
        "declaration": {
            **operation_draft_prefix_copy_binding(
                declare_ui_plan_prefix,
                append_action="copy_verbatim_then_append_one_complete_ui_business_plan",
            ),
            "append": shapes[record.operation],
            "submit_once": True,
        },
    }


def authoring_resource_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    base = context.base
    binding = context.binding
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    forbidden_inputs = context.forbidden_inputs
    session = context.session
    declaration = business_contract['declaration']
    shared = {'contract': 'waapi-skill.business-draft-next-action/v1',
        'responsibility_split': business_contract['responsibility_split'],
        'business_contract': business_contract, 'forbidden_inputs': forbidden_inputs,
        'shell_tool_timeout_ms': GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        'then_read_next_response': True, 'precompute_or_increment_revision': False}
    if session is not None and adapter.is_complete(session):
        return {**shared, 'required_next_phase': 'check_complete_layout_plan',
            'check': {**operation_draft_prefix_copy_binding(check), 'append': []}}
    return {**shared, 'required_next_phase': 'declare_complete_layout_plan',
        'declaration': {**operation_draft_prefix_copy_binding([*base, declaration['subcommand'], *binding],
            append_action='copy_verbatim_then_append_disclosed_layout_fields'),
            'required_fields': declaration['required_fields'], 'optional_fields': declaration['optional_fields'],
            'input_forms': declaration['input_forms'], 'submit_once': True, 'native_request_input': 'forbidden'}}


def host_control_next_action(context: DraftContinuation) -> dict[str, Any]:
    adapter = context.adapter
    business_contract = context.business_contract
    check = context.prefix("draft-check")
    declare_host_plan_prefix = context.prefix("draft-declare-host-plan")
    forbidden_inputs = context.forbidden_inputs
    session = context.session
    declaration = business_contract["declaration"]
    shared = {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "responsibility_split": business_contract["responsibility_split"],
        "business_contract": business_contract,
        "forbidden_inputs": [
            *forbidden_inputs,
            "native_request",
            "waapi_args",
            "waapi_options",
            "waveform_channel_mask",
            "native_project_policy_field",
            "request_fragment",
        ],
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }
    if session is not None and adapter.is_complete(session):
        return {
            **shared,
            "required_next_phase": "check_complete_host_plan",
            "check": {
                **operation_draft_prefix_copy_binding(check),
                "append": [],
            },
        }
    return {
        **shared,
        "required_next_phase": "declare_complete_host_plan",
        "declaration": {
            **operation_draft_prefix_copy_binding(
                declare_host_plan_prefix,
                append_action=(
                    "copy_verbatim_then_append_one_complete_host_plan"
                ),
            ),
            "required_fields": list(declaration["required_fields"]),
            "optional_fields": list(declaration["optional_fields"]),
            "input_forms": dict(declaration["input_forms"]),
            "submit_once": True,
            "native_request_input": "forbidden",
        },
    }
