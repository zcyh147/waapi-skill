"""Resolve exact state and switch identities and project their declared outputs."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from . import gateway_dispatch
from .builders.schema import validate_semantic_payload, validate_semantic_result
from .business_declarations import normalize_live_object_identity
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import live_capability
from .gateway_business_context import _runtime_game_object_context_from_live
from .gateway_config import (
    require_runtime_directory_outside_project,
    resolve_transaction_state_directory,
)
from .gateway_contracts import OBJECT_GET_URI
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_identity import _canonical_guid
from .gateway_query_fields import _bind_query_custom_fields_from_live_metadata
from .gateway_query_input import _query_sequence_condition
from .gateway_query_projection import _project_query_business_rows
from .gateway_reads import current_project, transaction_read_call
from .gateway_response import dispatch_call_summary
from .gateway_transport import GatewayConnection
from .runtime_game_object_handles import (
    RuntimeGameObjectHandleError,
    RuntimeGameObjectHandleStore,
    validate_runtime_game_object_handle,
)
from .soundengine_business_contracts import (
    GET_STATE_URI,
    GET_SWITCH_URI,
    soundengine_control_business_contract_data,
)


def preflight_soundengine_read(
    args: argparse.Namespace,
    version: str,
    *,
    parse_args: Callable[[list[str]], argparse.Namespace],
) -> None:
    from wwise_waapi.soundengine_related_outputs import RELATED_INPUTS, compile_soundengine_related_requests

    contract = soundengine_control_business_contract_data(args.api, version)
    defaults = vars(parse_args(["core-call", args.api]))
    allowed = {"api", "command", "version", "timeout", "evidence_dir", "state_dir", "state_group_id",
        "switch_group_id", "game_object_handle", "soundengine_outputs", "soundengine_platform",
        "soundengine_language", "include_field", "include_override_source_value", "include_local_reference",
        *(attribute for _, attribute, _ in RELATED_INPUTS)}
    unexpected = [key for key, value in vars(args).items() if key not in allowed and value != defaults.get(key)]
    if unexpected:
        raise GatewayInputError("SoundEngine getter accepts only its disclosed business inputs: " + ", ".join(unexpected))
    identity_field = (
        "state_group_id" if args.api == GET_STATE_URI else "switch_group_id"
    )
    identity = getattr(args, identity_field)
    if not isinstance(identity, str) or not _canonical_guid(identity):
        raise GatewayInputError(
            f"core-call --{identity_field.replace('_', '-')} requires one exact "
            "GUID copied from Gateway object evidence"
        )
    other_identity = (
        args.switch_group_id if args.api == GET_STATE_URI else args.state_group_id
    )
    if other_identity is not None:
        raise GatewayInputError(
            "SoundEngine state/switch read accepts only its matching group identity"
        )
    required = set(contract["declaration"]["required_fields"])
    if "game_object_handle" in required and args.game_object_handle is None:
        raise GatewayInputError(
            "This Wwise version requires --game-object-handle for getSwitch"
        )
    if args.game_object_handle is not None:
        validate_runtime_game_object_handle(args.game_object_handle)
        if args.api != GET_SWITCH_URI:
            raise GatewayInputError("getState does not accept a game object handle")
    from wwise_waapi.soundengine_object_returns import compile_soundengine_object_returns, compile_soundengine_field_meanings
    try:
        args.soundengine_return_options, args.query_output_bindings = compile_soundengine_object_returns(
            version, args.soundengine_outputs, platform=args.soundengine_platform, language=args.soundengine_language)
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    try:
        args.soundengine_field_declarations = compile_soundengine_field_meanings(args)
        args.soundengine_related_requests, related_declarations = compile_soundengine_related_requests(args, version)
        args.soundengine_field_declarations.update(related_declarations)
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    args.object_type = "State" if args.api == GET_STATE_URI else "Switch"
    args.path = args.object_id = None
    args.query_related_version = version
    args.soundengine_read_business_request = {
        **args.soundengine_field_declarations,

        identity_field: identity.upper(),
        **({"outputs": list(args.soundengine_outputs)} if args.soundengine_outputs else {}),
        **({"platform": args.soundengine_platform} if args.soundengine_platform is not None else {}),
        **({"language": args.soundengine_language} if args.soundengine_language is not None else {}),
        **(
            {"game_object_handle": args.game_object_handle}
            if args.game_object_handle is not None
            else {}
        ),
    }
    args.core_business_version = version


def dispatch_soundengine_business_read(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Read one live State or Switch through closed business identities."""

    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    assert project is not None
    business_request = args.soundengine_read_business_request
    identity_field = (
        "state_group_id" if args.api == GET_STATE_URI else "switch_group_id"
    )
    group_id = business_request[identity_field]
    required_type = "StateGroup" if args.api == GET_STATE_URI else "SwitchGroup"
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    identity_result = read_call(
        OBJECT_GET_URI,
        {"from": {"id": [group_id]}},
        {"return": ["id", "name", "type", "path"]},
    )
    identity_rows = identity_result.get("return")
    identity = (
        identity_rows[0]
        if isinstance(identity_rows, list) and len(identity_rows) == 1
        else None
    )
    try:
        normalized_identity = normalize_live_object_identity(identity)
    except ValueError:
        normalized_identity = None
    if (
        normalized_identity is None
        or normalized_identity.object_id != group_id
        or normalized_identity.object_type != required_type
    ):
        raise GatewayResultShapeError(
            f"SoundEngine read requires one exact live {required_type} identity.",
            details={"requested_id": group_id, "actual_rows": identity_rows},
            error_code="SOUNDENGINE_READ_IDENTITY_MISMATCH",
        )
    native_args = {
        "stateGroup" if args.api == GET_STATE_URI else "switchGroup": group_id,
    }
    game_object_record = None
    handle = business_request.get("game_object_handle")
    if handle is not None:
        state_dir = resolve_transaction_state_directory(args, env=env)
        require_runtime_directory_outside_project(state_dir, project=project)
        try:
            game_object_record = RuntimeGameObjectHandleStore(state_dir).resolve(
                handle,
                context=_runtime_game_object_context_from_live(
                    endpoint=common["endpoint"],
                    project=project,
                    detected_version=detected_version,
                    live_info=live_info,
                ),
            )
        except RuntimeGameObjectHandleError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details={"api": args.api, "handle_kind": "game_object", "handle": handle,
                    "required_identity": "live scoped runtime game object", "operation_dispatched": False},
                error_code=exc.error_code,
            ) from exc
        native_args["gameObject"] = game_object_record.game_object_id
    if args.query_custom_field_meanings:
        clarification = _bind_query_custom_fields_from_live_metadata(
            args, connection=connection, detected_version=detected_version, dispatcher=dispatcher)
        if clarification is not None:
            raise GatewayResultShapeError("Refine the getter's field meanings against live State/Switch class metadata.",
                details=clarification, error_code="SOUNDENGINE_FIELD_SELECTION_REQUIRED")
        args.soundengine_return_options = {**args.soundengine_return_options,
            "return": list(dict.fromkeys(["id", "name", "type", *(native for _, native, _ in args.query_output_bindings)]))}
    capability = live_capability(detected_version, args.api, live_info=live_info)
    def before_getter():
        if game_object_record is not None:
            try:
                current = RuntimeGameObjectHandleStore(state_dir).resolve(handle,
                    context=_runtime_game_object_context_from_live(endpoint=common["endpoint"], project=project,
                        detected_version=detected_version, live_info=live_info))
                if current != game_object_record:
                    raise RuntimeGameObjectHandleError("GAME_OBJECT_HANDLE_NOT_AVAILABLE",
                        "Runtime game-object generation changed before the getter.")
            except RuntimeGameObjectHandleError as exc:
                raise GatewayResultShapeError(str(exc), details={"handle_kind": "game_object", "next_getter_dispatched": False},
                    error_code=exc.error_code) from exc
    related_projection = None
    if args.soundengine_related_requests:
        from wwise_waapi.soundengine_related_outputs import SoundEngineRelatedProjection
        from wwise_waapi.object_query_related_runtime import RelatedQueryError
        def read_getter(options):
            validate_semantic_payload(args.api, native_args, options, version=detected_version)
            observation = gateway_dispatch.dispatch(dispatcher, args.api, connection=connection, version=detected_version,
                args=native_args, options=options, allow_destructive=True,
                result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
                operation_timeout=float(capability.execution_contract["timeout_seconds"]))
            if observation.get("ok") is not True:
                raise GatewayResultShapeError("Runtime getter preparation failed.",
                    details={"call": dispatch_call_summary(observation)}, error_code="SOUNDENGINE_RELATED_READ_FAILED")
            validate_semantic_result(args.api, observation.get("result"), version=detected_version)
            return observation["result"]
        related_projection = SoundEngineRelatedProjection(version=detected_version,
            requests=args.soundengine_related_requests, bindings=args.query_output_bindings,
            getter=read_getter, read=read_call,
            scope={key: value for key, value in args.soundengine_return_options.items() if key != "return"},
            expected_type=args.object_type, before_getter=before_getter,
            compile_condition=lambda condition: _query_sequence_condition(detected_version, condition))
        try:
            related_projection.prepare()
            args.soundengine_return_options = related_projection.final_options()
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
    request_validation = validate_semantic_payload(
        args.api,
        native_args,
        args.soundengine_return_options,
        version=detected_version,
    )
    before_getter()
    result = gateway_dispatch.dispatch(
        dispatcher,
        args.api,
        connection=connection,
        version=detected_version,
        args=native_args,
        options=args.soundengine_return_options,
        allow_destructive=True,
        result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]),
    )
    result_validation = (
        validate_semantic_result(
            args.api,
            result.get("result"),
            version=detected_version,
        )
        if result.get("ok")
        else None
    )
    raw_result = result.get("result") if result.get("ok") else None
    returned_object = (
        raw_result.get("return") if isinstance(raw_result, Mapping) else None
    )
    if (
        result.get("ok")
        and (
            not isinstance(returned_object, Mapping)
            or not _canonical_guid(returned_object.get("id"))
            or not isinstance(returned_object.get("name"), str)
            or not returned_object["name"]
            or (args.query_custom_field_meanings and returned_object.get("type") != args.object_type)
        )
    ):
        raise GatewayResultShapeError(
            "SoundEngine state/switch result must contain one bounded returned "
            "object with an exact id/name and the metadata-bound State/Switch type when custom fields are selected.",
            details={"actual_result": raw_result},
            error_code="SOUNDENGINE_READ_RESULT_INVALID",
        )
    agent_result = (
        _project_query_business_rows(args, [returned_object], identity_fields=("id", "name"))[0]
        if result.get("ok")
        else None
    )
    if result.get("ok") and related_projection is not None:
        try:
            agent_result.update(related_projection.project(raw_result))
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
    return {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **dict(common),
        "api_attempted": args.api,
        "business_request": dict(business_request),
        "project_call": dispatch_call_summary(project_call),
        "identity_read": {
            "count": 1,
            "exact": True,
            "required_type": required_type,
        },
        "game_object_binding": (
            {
                "game_object_handle": game_object_record.handle,
                "active": True,
            }
            if game_object_record is not None
            else None
        ),
        "call": dispatch_call_summary(result),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict() if result_validation else None,
        },
        **({"related_projection": related_projection.proof()} if related_projection is not None else {}),
        "agent_result": agent_result,
    }
