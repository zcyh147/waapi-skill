"""User-supplied Lua declarations, source and IO proofs, and result-only boundaries."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from .builders.common import SemanticPreview
from .builders.debug_lua import (
    CLI_LUA_RESERVED_FIELDS,
    CORE_LUA_RESERVED_FIELDS,
    DebugLuaContractError,
    LUA_SOURCE_AUTHORITY,
    MAX_LUA_SOURCE_BYTES,
    MAX_LUA_WA_ARGS_BYTES,
    MAX_LUA_WA_ARGS_KEYS,
    normalize_lua_wa_args,
    seal_inline_lua_source,
    seal_isolated_lua_file,
)
from .io_policy import IOPolicyError, validate_isolated_io
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_preview import _closed_operation_preview


CLI_EXECUTE_LUA_URI = "ak.wwise.cli.executeLuaScript"
CORE_EXECUTE_LUA_URI = "ak.wwise.core.executeLuaScript"


_LUA_SOURCE_AUTHORITY_SCHEMA: Mapping[str, Any] = {
    "const": LUA_SOURCE_AUTHORITY,
    "description": (
        "Caller assertion that the current user message supplied the exact file "
        "path or complete inline Lua verbatim; the runtime cannot independently "
        "prove provenance. Agents must not synthesize, repair, or wrap Lua and "
        "must not use this lane as a fallback."
    ),
}
_LUA_WA_ARGS_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "maxProperties": MAX_LUA_WA_ARGS_KEYS,
    "maximumBytes": MAX_LUA_WA_ARGS_BYTES,
    "x-keyMaximumBytes": 128,
    "description": (
        f"Strict JSON data passed to wa_args, capped at {MAX_LUA_WA_ARGS_BYTES} "
        "bytes. Packaged Lua source/loader fields are reserved."
    ),
}
_LUA_FILE_SCHEMA: Mapping[str, Any] = {
    "type": "string",
    "absoluteRegularFile": True,
    "pattern": r"(?i)\.lua$",
    "maximumBytes": MAX_LUA_SOURCE_BYTES,
}


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "lua.executeCliFile": spec(
            "lua.executeCliFile",
            CLI_EXECUTE_LUA_URI,
            "explicit-user-code",
            "Execute one existing user-supplied Lua file through the Wwise CLI endpoint.",
            ("script_file", "io_root", "source_authority"),
            ("wa_args", "watchdog_seconds"),
            argument_contract=_object_contract(
                ("script_file", "io_root", "source_authority"),
                {
                    "script_file": _LUA_FILE_SCHEMA,
                    "io_root": {
                        "type": "string",
                        "absoluteExistingDirectory": True,
                    },
                    "source_authority": _LUA_SOURCE_AUTHORITY_SCHEMA,
                    "wa_args": _LUA_WA_ARGS_SCHEMA,
                    "watchdog_seconds": {
                        "type": "integer",
                        "minimum": 0,
                        "supported_versions": ["2024.1", "2025.1"],
                    },
                },
                optional=("wa_args", "watchdog_seconds"),
            ),
            constraints=(
                "script_file must be an existing non-symlink .lua file canonically contained by io_root",
                "the complete file size and SHA-256 are sealed at preview and rechecked before execution",
                "source_authority is a caller assertion, not runtime provenance proof, and may be set only for a path supplied verbatim in the current user message",
                "do-file, lua-path, require, migration, project, and arbitrary loader switches are not exposed",
                "watchdog_seconds is accepted only in Wwise 2024.1-2025.1",
                "Lua side effects are not inferred, confined, rolled back, or retried",
            ),
            supported_versions=("2023.1", "2024.1", "2025.1"),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user explicitly asks for WwiseConsole or CLI execution of an existing Lua file and supplies its exact path.",
                ),
                avoid_when=(
                    "The request is for the already connected Authoring project.",
                    "The Agent would have to author, repair, wrap, or synthesize Lua.",
                ),
                choose_instead=(
                    ("lua.executeCoreFile", "the user wants the existing file executed in connected Authoring"),
                    ("lua.executeCoreInline", "Wwise is 2025.1 and the user supplied exact inline Lua rather than a file"),
                ),
            ),
        ),
        "lua.executeCoreFile": spec(
            "lua.executeCoreFile",
            CORE_EXECUTE_LUA_URI,
            "explicit-user-code",
            "Execute one existing user-supplied Lua file in connected Wwise Authoring.",
            ("script_file", "io_root", "source_authority"),
            ("wa_args",),
            argument_contract=_object_contract(
                ("script_file", "io_root", "source_authority"),
                {
                    "script_file": _LUA_FILE_SCHEMA,
                    "io_root": {
                        "type": "string",
                        "absoluteExistingDirectory": True,
                    },
                    "source_authority": _LUA_SOURCE_AUTHORITY_SCHEMA,
                    "wa_args": _LUA_WA_ARGS_SCHEMA,
                },
                optional=("wa_args",),
            ),
            constraints=(
                "script_file must be an existing non-symlink .lua file canonically contained by io_root",
                "the complete file size and SHA-256 are sealed at preview and rechecked before execution",
                "source_authority is a caller assertion, not runtime provenance proof, and may be set only for a path supplied verbatim in the current user message",
                "doFiles, luaPaths, requires, and hidden helper source are not exposed",
                "Lua side effects are not inferred, confined, rolled back, or retried",
            ),
            supported_versions=("2023.1", "2024.1", "2025.1"),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user supplies an existing Lua file and wants it executed in the connected Authoring process.",
                ),
                avoid_when=(
                    "The user explicitly asks for WwiseConsole or CLI execution.",
                    "The Agent would have to author, repair, wrap, or synthesize Lua.",
                ),
                choose_instead=(
                    ("lua.executeCliFile", "the user explicitly requests the CLI host"),
                    ("lua.executeCoreInline", "Wwise is 2025.1 and the user supplied exact inline Lua rather than a file"),
                ),
            ),
        ),
        "lua.executeCoreInline": spec(
            "lua.executeCoreInline",
            CORE_EXECUTE_LUA_URI,
            "explicit-user-code",
            "Execute one exact user-supplied inline Lua string in Wwise 2025.1.",
            ("lua_code", "io_root", "source_authority"),
            ("wa_args",),
            argument_contract=_object_contract(
                ("lua_code", "io_root", "source_authority"),
                {
                    "lua_code": {
                        "type": "string",
                        "minLength": 1,
                        "maximumBytes": MAX_LUA_SOURCE_BYTES,
                    },
                    "io_root": {
                        "type": "string",
                        "absoluteExistingDirectory": True,
                    },
                    "source_authority": _LUA_SOURCE_AUTHORITY_SCHEMA,
                    "wa_args": _LUA_WA_ARGS_SCHEMA,
                },
                optional=("wa_args",),
            ),
            constraints=(
                "source_authority is a caller assertion, not runtime provenance proof; lua_code must be copied byte-for-byte from the current user message and is sealed by size and SHA-256",
                "io_root is an explicit isolated transaction context; Lua's implicit side effects are still not claimed confined",
                "the Skill never generates, repairs, wraps, or augments the Lua string",
                "luaScript, doFiles, luaPaths, requires, and hidden helper source are not exposed",
                "Lua side effects are not inferred, confined, rolled back, or retried",
            ),
            supported_versions=("2025.1",),
            selection_guidance=_selection_guidance(
                use_when=(
                    "Wwise is 2025.1 and the current user message supplies the exact inline Lua to execute in connected Authoring.",
                ),
                avoid_when=(
                    "The user supplied a Lua file path rather than complete inline source.",
                    "The Agent would have to author, repair, wrap, or augment the Lua.",
                ),
                choose_instead=(
                    ("lua.executeCoreFile", "the user supplied an existing file for connected Authoring"),
                    ("lua.executeCliFile", "the user explicitly requests CLI execution of an existing file"),
                ),
            ),
        ),
    }


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any], dict[str, Any]]:
    try:
        if request.operation in {"lua.executeCliFile", "lua.executeCoreFile"}:
            source_proof = seal_isolated_lua_file(
                arguments.get("script_file"),
                io_root=arguments.get("io_root"),
                source_authority=arguments.get("source_authority"),
            )
            reserved = (
                CLI_LUA_RESERVED_FIELDS
                if request.operation == "lua.executeCliFile"
                else CORE_LUA_RESERVED_FIELDS
            )
            wa_args = normalize_lua_wa_args(
                arguments.get("wa_args"),
                reserved_fields=reserved,
            )
            dispatch_args: dict[str, Any] = dict(wa_args)
            dispatch_args[
                "lua-script"
                if request.operation == "lua.executeCliFile"
                else "luaScript"
            ] = source_proof["file"]["path"]
            if "watchdog_seconds" in arguments:
                watchdog = arguments.get("watchdog_seconds")
                if (
                    request.operation != "lua.executeCliFile"
                    or request.version not in {"2024.1", "2025.1"}
                    or isinstance(watchdog, bool)
                    or not isinstance(watchdog, int)
                    or watchdog < 0
                ):
                    raise DebugLuaContractError(
                        "UNAVAILABLE_IN_VERSION",
                        "watchdog_seconds is accepted only as a non-negative integer in Wwise 2024.1-2025.1.",
                        details={"version": request.version},
                    )
                dispatch_args["watchdog-timeout"] = watchdog
        else:
            source_proof = seal_inline_lua_source(
                arguments.get("lua_code"),
                io_root=arguments.get("io_root"),
                source_authority=arguments.get("source_authority"),
            )
            wa_args = normalize_lua_wa_args(
                arguments.get("wa_args"),
                reserved_fields=CORE_LUA_RESERVED_FIELDS,
            )
            dispatch_args = {**wa_args, "luaString": arguments["lua_code"]}
    except DebugLuaContractError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details=exc.details,
        ) from exc

    uri = (
        CLI_EXECUTE_LUA_URI
        if request.operation == "lua.executeCliFile"
        else CORE_EXECUTE_LUA_URI
    )
    try:
        io_audit = validate_isolated_io(
            version=request.version,
            uri=uri,
            args=dispatch_args,
            options={},
            io_root=source_proof["io_root"],
        ).as_dict()
    except IOPolicyError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details={"io_policy": exc.as_dict()},
        ) from exc
    preview = _closed_operation_preview(
        uri=uri,
        args=dispatch_args,
        options={},
        version=request.version,
        family="explicit-user-code",
        metadata={
            "explicit_user_lua": True,
            "source_authority": LUA_SOURCE_AUTHORITY,
            "source_kind": source_proof["kind"],
            "source_sha256": (
                source_proof["file"]["sha256"]
                if source_proof["kind"] == "file"
                else source_proof["sha256"]
            ),
            "io_audit": io_audit,
            "automatic_retry": False,
        },
    )
    state = {
        "lua_source_proof": source_proof,
        "lua_wa_args": wa_args,
        "lua_io_audit": io_audit,
        "implicit_side_effect_confinement": "not_proven",
    }
    verification = {
        "kind": "result-schema",
        "uri": uri,
        "version": request.version,
        "strategy": "explicit-user-lua-result-schema",
        "business_state_verified": False,
    }
    cleanup = {
        "kind": "none",
        "automatic": False,
        "automatic_retry": False,
        "side_effects_reversible": False,
        "note": (
            "Lua may mutate project, runtime, UI, or filesystem state. The "
            "gateway seals source provenance but cannot infer or roll back its effects."
        ),
    }
    return preview, state, verification, cleanup
