"""Authoring command declarations, sealed plans and fresh inventory checks."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from .builders.common import SemanticEnvelope, SemanticPreview, SemanticValidationError
from .builders.schema import validate_semantic_result
from .operation_contracts import (
    GET_INFO_URI,
    OperationContractError,
    OperationRequest,
    ReadCall,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_ui_commands import (
    EXECUTE_URI as UI_COMMAND_EXECUTE_URI,
    GET_COMMANDS_URI as UI_COMMAND_GET_COMMANDS_URI,
    LUA_COMMAND_VERSIONS as UI_COMMAND_LUA_VERSIONS,
    MAX_ARGUMENT_TOKEN_CHARS as UI_COMMAND_MAX_ARGUMENT_TOKEN_CHARS,
    MAX_ARGUMENT_TOKENS as UI_COMMAND_MAX_ARGUMENT_TOKENS,
    MAX_COMMAND_ID_CHARS as UI_COMMAND_MAX_ID_CHARS,
    MAX_COMMANDS_PER_PLAN as UI_COMMAND_MAX_COMMANDS,
    MAX_DEFAULT_SHORTCUT_CHARS as UI_COMMAND_MAX_DEFAULT_SHORTCUT_CHARS,
    MAX_DISPLAY_NAME_CHARS as UI_COMMAND_MAX_DISPLAY_NAME_CHARS,
    MAX_LUA_MODULE_DIRECTORIES as UI_COMMAND_MAX_LUA_MODULE_DIRECTORIES,
    MAX_LUA_SELECTED_RETURN_CHARS as UI_COMMAND_MAX_LUA_RETURN_CHARS,
    MAX_LUA_SELECTED_RETURN_FIELDS as UI_COMMAND_MAX_LUA_RETURN_FIELDS,
    MAX_MENU_SEGMENT_CHARS as UI_COMMAND_MAX_MENU_SEGMENT_CHARS,
    MAX_MENU_SEGMENTS as UI_COMMAND_MAX_MENU_SEGMENTS,
    MAX_OBJECT_TYPE_CHARS as UI_COMMAND_MAX_OBJECT_TYPE_CHARS,
    MAX_OBJECT_TYPES as UI_COMMAND_MAX_OBJECT_TYPES,
    MAX_PATH_CHARS as UI_COMMAND_MAX_PATH_CHARS,
    REGISTER_URI as UI_COMMAND_REGISTER_URI,
    START_MODES as UI_COMMAND_START_MODES,
    UNREGISTER_EXISTING_ACKNOWLEDGEMENT,
    UNREGISTER_URI as UI_COMMAND_UNREGISTER_URI,
    USER_SUPPLIED_SOURCE_AUTHORITY as UI_COMMAND_SOURCE_AUTHORITY,
    UiCommandContractError,
    build_ui_command_execute_plan,
    build_ui_commands_register_plan,
    build_ui_commands_unregister_descriptors_plan,
    build_ui_commands_unregister_existing_plan,
    validate_empty_ui_command_result,
    validate_ui_command_plan,
    validate_ui_command_runtime_preconditions,
    verify_ui_command_inventory_postcondition,
)


UI_COMMAND_OPERATIONS = frozenset(
    {
        "ui.commands.execute",
        "ui.commands.register",
        "ui.commands.unregister",
    }
)


def _ui_command_descriptor_contract() -> Mapping[str, Any]:
    """Return the closed item shape shared by register and unregister."""

    start_mode = {
        "type": "string",
        "enum": sorted(UI_COMMAND_START_MODES),
    }
    token_array = {
        "type": "array",
        "maxItems": UI_COMMAND_MAX_ARGUMENT_TOKENS,
        "items": {
            "type": "string",
            "maxLength": UI_COMMAND_MAX_ARGUMENT_TOKEN_CHARS,
        },
    }
    menu_path = {
        "type": "array",
        "minItems": 1,
        "maxItems": UI_COMMAND_MAX_MENU_SEGMENTS,
        "items": {
            "type": "string",
            "minLength": 1,
            "maxLength": UI_COMMAND_MAX_MENU_SEGMENT_CHARS,
            "pattern": r"^[^/\\]+$",
        },
    }
    object_types = {
        "type": "array",
        "maxItems": UI_COMMAND_MAX_OBJECT_TYPES,
        "uniqueItems": True,
        "caseInsensitiveUniqueItems": True,
        "items": {
            "type": "string",
            "minLength": 1,
            "maxLength": UI_COMMAND_MAX_OBJECT_TYPE_CHARS,
            "pattern": r"^[^,]+$",
        },
    }
    handler = {
        "type": "object",
        "discriminator": {"propertyName": "kind"},
        "oneOf": [
            _object_contract(
                ("kind",),
                {"kind": {"const": "notification"}},
            ),
            _object_contract(
                ("kind", "program_path"),
                {
                    "kind": {"const": "program"},
                    "program_path": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": UI_COMMAND_MAX_PATH_CHARS,
                        "absoluteRegularFile": True,
                        "executable": True,
                    },
                    "argument_tokens": {
                        **token_array,
                        "maxItems": 0,
                    },
                    "redirect_outputs": {"type": "boolean"},
                    "start_mode": start_mode,
                    "working_directory": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": UI_COMMAND_MAX_PATH_CHARS,
                        "absoluteDirectory": True,
                    },
                },
                optional=(
                    "argument_tokens",
                    "redirect_outputs",
                    "start_mode",
                    "working_directory",
                ),
            ),
            {
                **_object_contract(
                    ("kind", "lua_script_path"),
                    {
                        "kind": {"const": "lua_script"},
                        "lua_script_path": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": UI_COMMAND_MAX_PATH_CHARS,
                            "absoluteRegularFile": True,
                        },
                        "argument_tokens": token_array,
                        "lua_module_directories": {
                            "type": "array",
                            "maxItems": UI_COMMAND_MAX_LUA_MODULE_DIRECTORIES,
                            "uniqueItems": True,
                            "caseInsensitiveUniqueItems": True,
                            "items": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": UI_COMMAND_MAX_PATH_CHARS,
                                "absoluteDirectory": True,
                            },
                        },
                        "lua_selected_return": {
                            "type": "array",
                            "maxItems": UI_COMMAND_MAX_LUA_RETURN_FIELDS,
                            "uniqueItems": True,
                            "caseInsensitiveUniqueItems": True,
                            "items": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": UI_COMMAND_MAX_LUA_RETURN_CHARS,
                            },
                        },
                        "start_mode": start_mode,
                        "working_directory": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": UI_COMMAND_MAX_PATH_CHARS,
                            "absoluteDirectory": True,
                        },
                    },
                    optional=(
                        "argument_tokens",
                        "lua_module_directories",
                        "lua_selected_return",
                        "start_mode",
                        "working_directory",
                    ),
                ),
                "supported_versions": sorted(UI_COMMAND_LUA_VERSIONS),
            },
        ],
    }
    return _object_contract(
        ("id", "display_name", "handler"),
        {
            "id": {
                "type": "string",
                "minLength": 1,
                "maxLength": UI_COMMAND_MAX_ID_CHARS,
            },
            "display_name": {
                "type": "string",
                "minLength": 1,
                "maxLength": UI_COMMAND_MAX_DISPLAY_NAME_CHARS,
            },
            "handler": handler,
            "context_menu": _object_contract(
                (),
                {
                    "base_path": {**menu_path, "minItems": 0},
                    "enabled_for": object_types,
                    "visible_for": object_types,
                },
                optional=("base_path", "enabled_for", "visible_for"),
            ),
            "default_shortcut": {
                "type": "string",
                "maxLength": UI_COMMAND_MAX_DEFAULT_SHORTCUT_CHARS,
            },
            "main_menu": _object_contract(
                ("base_path",),
                {"base_path": menu_path},
            ),
        },
        optional=("context_menu", "default_shortcut", "main_menu"),
    )


def _ui_command_source_authority_condition() -> Mapping[str, Any]:
    """Require the fixed assertion when any descriptor names a local path."""

    return {
        "if": {
            "properties": {
                "commands": {
                    "contains": {
                        "properties": {
                            "handler": {
                                "properties": {
                                    "kind": {
                                        "enum": ["program", "lua_script"]
                                    }
                                },
                                "required": ["kind"],
                            }
                        },
                        "required": ["handler"],
                    }
                }
            },
            "required": ["commands"],
        },
        "then": {"required": ["source_authority"]},
    }


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "ui.commands.execute": spec(
            "ui.commands.execute",
            UI_COMMAND_EXECUTE_URI,
            "authoring-ui-command",
            (
                "Execute one explicitly named installed Wwise Authoring UI command ID "
                "such as SaveProject without translating it into a similarly named "
                "native API; Gateway checks fresh inventory."
            ),
            ("command",),
            ("objects", "platforms", "value", "files"),
            argument_contract=_object_contract(
                ("command",),
                {
                    "command": {"type": "string", "minLength": 1, "maxLength": 512},
                    "objects": {
                        "type": "array",
                        "maxItems": 64,
                        "items": {"type": "string", "maxLength": 1024},
                    },
                    "platforms": {
                        "type": "array",
                        "maxItems": 16,
                        "items": {"type": "string", "maxLength": 256},
                    },
                    "value": {
                        "description": "Optional finite JSON scalar forwarded as the command value.",
                    },
                    "files": {
                        "type": "array",
                        "maxItems": 64,
                        "items": {"type": "string", "absoluteRegularFile": True},
                        "supported_versions": ["2025.1"],
                    },
                },
                optional=("objects", "platforms", "value", "files"),
            ),
            constraints=(
                "available only when live getInfo.isCommandLine is false",
                "the command ID must be present in a fresh getCommands result immediately before dispatch",
                "files is available only in Wwise 2025.1 and every file identity/content proof is replayed before dispatch",
                "generic command effects have no business-state readback and are never retried automatically",
            ),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user explicitly asks to execute an installed Wwise UI command or perform GUI command automation.",
                    "The user names an installed command ID such as SaveProject, even when a similarly named native WAAPI function exists.",
                    "No dedicated semantic operation owns the requested business outcome.",
                ),
                avoid_when=(
                    "A dedicated operation can express and verify the requested project change.",
                    "The command is being chosen only as a shortcut around a closed semantic boundary.",
                ),
                choose_instead=(
                    (
                        "the matching dedicated operation",
                        "the request names a supported import, object, SoundBank, Switch Container, debug, Lua, or capture outcome",
                    ),
                ),
                preferred_over=(
                    (
                        "request-schema for a similarly named native URI",
                        "the user supplied an installed Wwise UI command ID",
                    ),
                ),
            ),
        ),
        "ui.commands.register": spec(
            "ui.commands.register",
            UI_COMMAND_REGISTER_URI,
            "authoring-ui-command",
            "Register bounded Wwise Authoring UI commands from closed descriptors and verify their IDs appear.",
            ("commands",),
            ("source_authority",),
            argument_contract={
                **_object_contract(
                    ("commands",),
                    {
                        "commands": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": UI_COMMAND_MAX_COMMANDS,
                            "caseInsensitiveUniqueBy": "$.id",
                            "items": _ui_command_descriptor_contract(),
                        },
                        "source_authority": {
                            "const": UI_COMMAND_SOURCE_AUTHORITY,
                            "description": (
                                "Required only for exact existing program or Lua paths supplied "
                                "verbatim by the user."
                            ),
                        },
                    },
                    optional=("source_authority",),
                ),
                "allOf": [_ui_command_source_authority_condition()],
            },
            constraints=(
                "available only when live getInfo.isCommandLine is false",
                "host platform is derived only from live getInfo.platform; callers cannot supply it",
                "x64 and win32 map to Windows, macosx maps to macOS, and every other platform fails closed",
                "all command IDs must be absent immediately before dispatch and present after dispatch",
                "external program/Lua paths are immutable proven local paths; the Skill never authors source code",
                "generic Program descriptors name one final proved executable and require empty argument_tokens",
            ),
        ),
        "ui.commands.unregister": spec(
            "ui.commands.unregister",
            UI_COMMAND_UNREGISTER_URI,
            "authoring-ui-command",
            "Unregister command IDs from closed descriptor evidence or an explicitly acknowledged ID list; both standalone forms have unknown ownership and no inferred inverse.",
            (),
            ("commands", "source_authority", "command_ids", "acknowledgement"),
            argument_contract={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "commands": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": UI_COMMAND_MAX_COMMANDS,
                        "caseInsensitiveUniqueBy": "$.id",
                        "items": _ui_command_descriptor_contract(),
                    },
                    "source_authority": {"const": UI_COMMAND_SOURCE_AUTHORITY},
                    "command_ids": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": UI_COMMAND_MAX_COMMANDS,
                        "uniqueItems": True,
                        "caseInsensitiveUniqueItems": True,
                        "items": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": UI_COMMAND_MAX_ID_CHARS,
                        },
                    },
                    "acknowledgement": {
                        "const": UNREGISTER_EXISTING_ACKNOWLEDGEMENT,
                    },
                },
                "oneOf": [
                    {
                        "required": ["commands"],
                        "forbidden": ["command_ids", "acknowledgement"],
                    },
                    {
                        "required": ["command_ids", "acknowledgement"],
                        "forbidden": ["commands", "source_authority"],
                    },
                ],
                "allOf": [_ui_command_source_authority_condition()],
            },
            constraints=(
                "available only when live getInfo.isCommandLine is false",
                "descriptor-backed mode uses a live-derived host platform and sealed definitions only to derive the requested IDs; it proves neither ownership nor a matching live definition",
                "existing-ID mode requires an exact irreversibility acknowledgement because getCommands exposes no definitions or ownership",
                "all command IDs must be present immediately before dispatch and absent after dispatch",
                "neither standalone mode carries inverse registration cleanup; reversible cleanup is bound to a previously successful register transaction",
            ),
        ),
    }


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any], dict[str, Any]]:
    host_platform: str | None = None
    live_host_info: dict[str, Any] | None = None
    if request.operation == "ui.commands.register" or (
        request.operation == "ui.commands.unregister"
        and "commands" in arguments
    ):
        live_host_info = dict(read(GET_INFO_URI, {}, {}))
        host_platform = _ui_command_host_platform(live_host_info)
    plan = build_plan(
        request,
        arguments=arguments,
        host_platform=host_platform,
    )
    dispatch = plan["dispatch"]
    preview = SemanticPreview(
        envelope=SemanticEnvelope(
            uri=str(dispatch["uri"]),
            args=dict(dispatch["arguments"]),
            options=dict(dispatch["options"]),
            metadata={
                "authoring_host_required": True,
                "host_platform_source": (
                    "live ak.wwise.core.getInfo.platform"
                    if host_platform is not None
                    else None
                ),
                "model_authored_code": False,
                "ui_command_plan_sha256": plan["plan_sha256"],
            },
        ),
        source_note_family="authoring-ui-command",
        version=request.version,
        requires_destructive_gate=True,
        raw_dispatch_allowed=False,
    )
    state: dict[str, Any] = {"ui_command_plan": plan}
    if live_host_info is not None:
        state["ui_command_live_host"] = {
            "isCommandLine": live_host_info.get("isCommandLine"),
            "platform": live_host_info.get("platform"),
            "mapped_host_platform": host_platform,
        }
    verification = {
        "kind": "ui-command-plan",
        "plan": plan,
        "version": request.version,
        "business_state_verified": request.operation
        in {"ui.commands.register", "ui.commands.unregister"},
    }
    return preview, state, verification, dict(plan["cleanup"])


def build_plan(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    host_platform: str | None = None,
) -> dict[str, Any]:
    try:
        if request.operation == "ui.commands.execute":
            optional: dict[str, Any] = {}
            for field_name in ("objects", "platforms", "value", "files"):
                if field_name in arguments:
                    optional[field_name] = arguments[field_name]
            plan = build_ui_command_execute_plan(
                version=request.version,
                command=arguments.get("command"),
                **optional,
            )
        elif request.operation == "ui.commands.register":
            if host_platform is None:
                raise OperationContractError(
                    "HOST_PLATFORM_UNAVAILABLE",
                    "ui.commands.register requires a platform derived from live getInfo.",
                )
            plan = build_ui_commands_register_plan(
                version=request.version,
                host_platform=host_platform,
                commands=arguments.get("commands"),
                source_authority=arguments.get("source_authority"),
            )
        elif request.operation == "ui.commands.unregister":
            if "commands" in arguments:
                if host_platform is None:
                    raise OperationContractError(
                        "HOST_PLATFORM_UNAVAILABLE",
                        "Descriptor-backed ui.commands.unregister requires a platform derived from live getInfo.",
                    )
                plan = build_ui_commands_unregister_descriptors_plan(
                    version=request.version,
                    host_platform=host_platform,
                    commands=arguments.get("commands"),
                    source_authority=arguments.get("source_authority"),
                )
            else:
                plan = build_ui_commands_unregister_existing_plan(
                    version=request.version,
                    command_ids=arguments.get("command_ids"),
                    acknowledgement=arguments.get("acknowledgement"),
                )
        else:  # pragma: no cover - the public operation registry is closed.
            raise OperationContractError(
                "UNKNOWN_OPERATION",
                f"Unknown UI-command operation {request.operation!r}.",
            )
    except UiCommandContractError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details=exc.details,
        ) from exc
    return validate_ui_command_plan(plan)


def _ui_command_host_platform(live_info: Mapping[str, Any]) -> str:
    if live_info.get("isCommandLine") is not False:
        raise OperationContractError(
            "AUTHORING_HOST_REQUIRED",
            "Wwise Authoring UI commands require a live Authoring host, not WwiseConsole.",
            details={
                "is_command_line": live_info.get("isCommandLine"),
                "required_host": "wwise-authoring",
            },
        )
    platform = live_info.get("platform")
    if not isinstance(platform, str):
        raise OperationContractError(
            "HOST_PLATFORM_UNAVAILABLE",
            "Wwise Authoring getInfo did not return a usable platform.",
            details={"platform": platform, "supported": ["x64", "win32", "macosx"]},
        )
    normalized = platform.strip().casefold()
    mapped = {
        "x64": "windows",
        "win32": "windows",
        "macosx": "macos",
    }.get(normalized)
    if mapped is None:
        raise OperationContractError(
            "HOST_PLATFORM_UNAVAILABLE",
            "Wwise Authoring reported a platform that the closed command-registration adapter does not support.",
            details={
                "platform": platform,
                "supported": ["x64", "win32", "macosx"],
            },
        )
    return mapped


def guard(operation, prepared, *, parse_request, read_call, assertions, readbacks):
    request_payload = prepared.get("request")
    dispatch_payload = prepared.get("dispatch")
    pre_state = prepared.get("pre_state")
    if (
        not isinstance(request_payload, Mapping)
        or not isinstance(dispatch_payload, Mapping)
        or not isinstance(pre_state, Mapping)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            f"{operation} preview lacks request, dispatch, or UI-command plan evidence.",
        )
    stored_plan = pre_state.get("ui_command_plan")
    if not isinstance(stored_plan, Mapping):
        raise OperationContractError(
            "INVALID_PREVIEW",
            f"{operation} preview lacks its sealed UI-command plan.",
        )
    replay_request = parse_request(request_payload)
    host_platform: str | None = None
    if operation == "ui.commands.register" or (
        operation == "ui.commands.unregister"
        and "commands" in replay_request.arguments
    ):
        host_result = read_call(GET_INFO_URI, {}, {})
        if not isinstance(host_result, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                "ui.commands.register getInfo execution guard must return an object.",
            )
        host_platform = _ui_command_host_platform(host_result)
        readbacks.append(
            {
                "role": "authoring-host",
                "uri": GET_INFO_URI,
                "args": {},
                "options": {},
                "result": dict(host_result),
            }
        )
    replayed_plan = build_plan(
        replay_request,
        arguments=replay_request.arguments,
        host_platform=host_platform,
    )
    stored_valid = validate_ui_command_plan(stored_plan)
    expected_dispatch = {
        "uri": replayed_plan["dispatch"]["uri"],
        "args": dict(replayed_plan["dispatch"]["arguments"]),
        "options": dict(replayed_plan["dispatch"]["options"]),
    }
    assertions.extend(
        [
            {
                "name": f"{operation} plan still matches the immutable closed request",
                "passed": replayed_plan == stored_valid,
                "evidence": {
                    "expected_plan_sha256": replayed_plan["plan_sha256"],
                    "actual_plan_sha256": stored_valid["plan_sha256"],
                },
            },
            {
                "name": f"{operation} dispatch still matches its sealed UI-command plan",
                "passed": dict(dispatch_payload) == expected_dispatch,
                "evidence": {
                    "expected": expected_dispatch,
                    "actual": dict(dispatch_payload),
                },
            },
        ]
    )
    inventory = read_call(UI_COMMAND_GET_COMMANDS_URI, {}, {})
    if not isinstance(inventory, Mapping):
        raise OperationContractError(
            "INVALID_READBACK",
            "ui.commands.getCommands execution guard must return an object.",
        )
    readbacks.append(
        {
            "role": "ui-command-inventory",
            "uri": UI_COMMAND_GET_COMMANDS_URI,
            "args": {},
            "options": {},
            "result": dict(inventory),
        }
    )
    try:
        runtime_evidence = validate_ui_command_runtime_preconditions(
            stored_valid,
            inventory,
        )
    except UiCommandContractError as exc:
        assertions.append(
            {
                "name": f"{operation} live inventory and file proofs still satisfy the sealed preconditions",
                "passed": False,
                "evidence": exc.as_dict(),
            }
        )
    else:
        assertions.append(
            {
                "name": f"{operation} live inventory and file proofs still satisfy the sealed preconditions",
                "passed": True,
                "evidence": runtime_evidence,
            }
        )


def verify(plan, *, execution_result, check, read_call, readbacks) -> tuple[str, str, bool]:
    raw_ui_plan = plan.get("plan")
    version = plan.get("version")
    if not isinstance(raw_ui_plan, Mapping) or not isinstance(version, str):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "UI-command verification lacks its sealed plan or version.",
        )
    try:
        ui_plan = validate_ui_command_plan(raw_ui_plan)
    except UiCommandContractError as exc:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "UI-command verification plan failed its immutable seal.",
            details=exc.as_dict(),
        ) from exc
    try:
        result_evidence = validate_empty_ui_command_result(
            ui_plan,
            execution_result.get("result"),
        )
    except UiCommandContractError as exc:
        check(
            "UI-command result matches the closed empty-result contract",
            False,
            exc.as_dict(),
        )
    else:
        check(
            "UI-command result matches the closed empty-result contract",
            True,
            result_evidence,
        )
    try:
        reflected = validate_semantic_result(
            str(ui_plan["dispatch"]["uri"]),
            execution_result.get("result"),
            version=version,
            authoring_ui_profile=True,
        )
    except SemanticValidationError as exc:
        check(
            "UI-command result matches the Authoring-profile reflected schema",
            False,
            exc.as_dict(),
        )
    else:
        check(
            "UI-command result matches the Authoring-profile reflected schema",
            True,
            reflected.as_dict(),
        )
    ui_operation = ui_plan.get("operation")
    if ui_operation == "execute":
        success_status = "result_schema_checked"
        verification_strength = "result_schema_only"
        business_state_verified = False
    elif ui_operation in {"register", "unregister"}:
        inventory = read_call(UI_COMMAND_GET_COMMANDS_URI, {}, {})
        if not isinstance(inventory, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                "ui.commands.getCommands postcondition readback must return an object.",
            )
        readbacks.append(
            {
                "uri": UI_COMMAND_GET_COMMANDS_URI,
                "args": {},
                "options": {},
                "result": dict(inventory),
            }
        )
        try:
            inventory_evidence = verify_ui_command_inventory_postcondition(
                raw_ui_plan,
                inventory,
            )
        except UiCommandContractError as exc:
            check(
                f"UI-command {ui_operation} inventory postcondition holds",
                False,
                exc.as_dict(),
            )
        else:
            check(
                f"UI-command {ui_operation} inventory postcondition holds",
                True,
                inventory_evidence,
            )
        success_status = "verified"
        verification_strength = "operation_specific_readback"
        business_state_verified = True
    else:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "UI-command verification plan names an unsupported operation.",
            details={"operation": ui_operation},
        )
    return success_status, verification_strength, business_state_verified
