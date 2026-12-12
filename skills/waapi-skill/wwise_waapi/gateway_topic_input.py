"""Gateway Topic preflight, live profile resolution and reflected event validation."""

from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .authoring_resources import AuthoringResourceStore
from .authoring_ui_commands_manifest import AUTHORING_UI_COMMAND_URIS
from .builders.common import SemanticValidationError
from .builders.schema import compile_semantic_event_validator
from .capabilities import CapabilityCatalog, CapabilityNotFoundError
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import (
    AUTHORING_HOST_REQUIRED_URIS,
    catalog_route_boundary_payload,
    live_authoring_api_boundary,
    live_capability,
    unreflected_interface_payload,
    unsupported_interface_payload,
)
from .gateway_config import (
    load_gateway_config,
    resolve_catalog_versions,
    resolve_transaction_state_directory,
)
from .gateway_contracts import DEFAULT_TIMEOUT
from .gateway_encoding import probe_gateway_json_document_size
from .gateway_errors import GatewayInputError
from .gateway_reads import authoring_resource_context
from .gateway_transport import GatewayConnection, GatewayDeadline
from .runtime_inspection_business_contracts import runtime_log_observation_support
from .safety import EXPLICIT_UNSUPPORTED_TOPIC_URIS
from .subscriptions import MAX_WAIT_EVENT_COUNT, SubscriptionEventValidationError
from .topic_business import (
    TopicBusinessEmptyFact,
    TopicBusinessEmptyRowFact,
    TopicBusinessEntryEmptyFact,
    TopicBusinessEntryFact,
    TopicBusinessEntryObjectFact,
    TopicBusinessEntryRowFact,
    TopicBusinessFact,
    TopicBusinessRowFact,
    materialize_topic_business_inputs,
    resolve_topic_business_value_choice,
    topic_business_contract,
)
from .versions import SUPPORTED_WWISE_VERSION_KEYS


TOPIC_CLEANUP_RESERVE_MAX_SECONDS = 0.25
TOPIC_CLEANUP_RESERVE_RATIO = 0.50
SOUNDBANK_GENERATED_TOPIC_URI = "ak.wwise.core.soundbank.generated"
SOUNDBANK_TOPIC_IDENTITY_FIELDS = ("id", "name", "type", "path")


def _preflight_topic_route(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> dict[str, Any] | None:
    """Fail closed before connecting when the requested public route is already known."""

    api = args.api

    # When a version is already known, the versioned packaged manifest is the
    # first authority. Cross-version safety/route allowlists intentionally
    # contain APIs that do not exist in every release; consulting them first
    # could otherwise recommend a fixed command or topic wait for an API that
    # this exact Wwise version does not reflect.
    config = load_gateway_config(env).config
    version = args.version or config.wwise_version
    if version is not None:
        if version not in SUPPORTED_WWISE_VERSION_KEYS:
            raise GatewayInputError(
                f"Unsupported Wwise version {version!r}; supported versions: "
                f"{', '.join(SUPPORTED_WWISE_VERSION_KEYS)}"
            )
        try:
            catalog = CapabilityCatalog()
            capability = (
                catalog.authoring_ui_describe(str(version), api)
                if api in AUTHORING_HOST_REQUIRED_URIS
                else catalog.describe(str(version), api)
            )
        except CapabilityNotFoundError:
            safety_context = EXPLICIT_UNSUPPORTED_TOPIC_URIS.get(api)
            return unreflected_interface_payload(
                api,
                str(version),
                command=args.command,
                safety_context=safety_context,
            )
        return catalog_route_boundary_payload(capability, command=args.command)

    # With no configured version, retain the static bootstrap boundaries that
    # can reject or redirect a request without opening WAAPI. If no such
    # boundary applies, live getInfo detection selects the manifest later.
    if api in AUTHORING_UI_COMMAND_URIS:
        capability = CapabilityCatalog().authoring_ui_describe("2022.1", api)
        return catalog_route_boundary_payload(
            capability,
            command=args.command,
        )
    explicit_topic_boundary = EXPLICIT_UNSUPPORTED_TOPIC_URIS.get(api)
    if explicit_topic_boundary is not None:
        return unsupported_interface_payload(
            api,
            explicit_topic_boundary,
            command=args.command,
        )
    return None


def live_log_topic_boundary(api, *, command, live_info, common):
    if api != 'ak.wwise.core.log.itemAdded':
        return None
    support = runtime_log_observation_support(live_info)
    if support['state'] == 'supported':
        return None
    return {'ok': False, 'status': 'native_log_observation_boundary', **common,
        'command': command, 'api': api,
        'error_code': ('NATIVE_LOG_OBSERVATION_UNAVAILABLE' if support['state'] == 'unavailable'
            else 'NATIVE_LOG_OBSERVATION_UNKNOWN'),
        'message': 'Console log publication requires Wwise2025.1.4 or newer; use a supported Console build or matching Authoring.',
        'native_observation_support': support, 'executed': False, 'verified': False}


def _preflight_typed_topic_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Materialize exact Topic options and subset match before connecting."""

    (version,) = resolve_catalog_versions(args, env=env)
    business = topic_business_contract(version, args.api)
    supplied_digest = args.topic_contract_digest
    if supplied_digest is None:
        raise GatewayInputError(
            "Topic execution requires --topic-contract-digest copied exactly "
            "from topic-schema. Run topic-schema for this topic and version first."
        )
    if supplied_digest != business.contract_digest:
        raise GatewayInputError(
            "The supplied Topic business contract is stale or belongs to a "
            "different topic/version. Run topic-schema again and copy its exact "
            "--topic-contract-digest value."
        )
    signal_topic = args.api in {"ak.wwise.ui.signal.click", "ak.wwise.ui.signal.toggle"}
    if signal_topic:
        if not isinstance(args.signal_model, str) or re.fullmatch(r"ar1-[0-9a-f]{32}", args.signal_model) is None:
            raise GatewayInputError("Signal observation requires --signal-model with an exact Gateway-owned model handle")
        if not isinstance(args.signal_widget, str) or not args.signal_widget or len(args.signal_widget.encode("utf-8")) > 4096:
            raise GatewayInputError("Signal observation requires --signal-widget with one bounded exact owned widget key")
        if any(getattr(args, name) for name in (
            "topic_option", "topic_option_as", "topic_option_empty", "event_match", "event_match_as",
            "event_empty", "event_row", "event_row_as", "event_row_empty", "event_entry", "event_entry_as",
            "event_entry_empty", "event_entry_object", "event_entry_object_as", "event_entry_row", "event_entry_row_as",
        )):
            raise GatewayInputError("Signal Topic identities are derived only from --signal-model and --signal-widget; additional native identity facts are not accepted")
    elif args.signal_model is not None or args.signal_widget is not None:
        raise GatewayInputError("--signal-model and --signal-widget are accepted only for click/toggle signal Topics")
    shortcut_requested = (
        args.include_object_identity
        or args.match_platform_name is not None
        or args.match_soundbank_name is not None
    )
    if shortcut_requested and args.api != SOUNDBANK_GENERATED_TOPIC_URI:
        raise GatewayInputError(
            "SoundBank Topic business shortcuts are accepted only for "
            f"{SOUNDBANK_GENERATED_TOPIC_URI}."
        )
    option_facts = list(
        _topic_business_facts(
            args,
            business,
            "topic_option",
            channel="topic-option",
        )
    )
    if args.include_object_identity:
        option_facts.extend(
            TopicBusinessFact("include", field_name)
            for field_name in SOUNDBANK_TOPIC_IDENTITY_FIELDS
        )
    match_facts = list(
        _topic_business_facts(
            args,
            business,
            "event_match",
            channel="event-match",
        )
    )
    if args.match_soundbank_name is not None:
        match_facts.append(
            TopicBusinessFact("soundbank-name", args.match_soundbank_name)
        )
    entry_facts = list(_topic_business_entry_facts(args, business))
    if args.match_platform_name is not None:
        entry_facts.append(
            TopicBusinessEntryFact(
                "platform",
                (),
                "name",
                args.match_platform_name,
                kind="text",
            )
        )
    constructor = dict(
        version=version,
        topic=args.api,
        option_facts=tuple(option_facts),
        match_facts=tuple(match_facts),
        option_empty_facts=tuple(
            TopicBusinessEmptyFact(field_name)
            for field_name in args.topic_option_empty
        ),
        match_empty_facts=tuple(
            TopicBusinessEmptyFact(field_name)
            for field_name in args.event_empty
        ),
        row_facts=_topic_business_row_facts(args, business),
        empty_row_facts=tuple(
            TopicBusinessEmptyRowFact(
                collection,
                _parse_topic_row_indices(parent_indices),
            )
            for collection, parent_indices in args.event_row_empty
        ),
        entry_facts=tuple(entry_facts),
        entry_empty_facts=tuple(
            TopicBusinessEntryEmptyFact(
                scope,
                _parse_topic_row_indices(indices),
                key,
                shape,
            )
            for scope, indices, key, shape in args.event_entry_empty
        ),
        entry_object_facts=_topic_business_entry_object_facts(args, business),
        entry_row_facts=_topic_business_entry_row_facts(args, business),
    )
    if signal_topic:
        # Native IDs are available only after attesting the live resource scope.
        # Nothing from this deferred business declaration can dispatch directly.
        args.pending_signal_topic_input = constructor
        args.typed_topic_input = None
    else:
        args.typed_topic_input = materialize_topic_business_inputs(**constructor)


def _topic_business_facts(
    args: argparse.Namespace,
    business: Any,
    prefix: str,
    *,
    channel: str,
) -> tuple[TopicBusinessFact, ...]:
    facts = [
        TopicBusinessFact(field_name, value)
        for field_name, value in getattr(args, prefix)
    ]
    facts.extend(
        TopicBusinessFact(
            field_name,
            value,
            kind=resolve_topic_business_value_choice(
                business,
                channel=channel,
                owner=(field_name,),
                handle=value_choice,
            ),
        )
        for field_name, value_choice, value in getattr(args, f"{prefix}_as")
    )
    return tuple(facts)


def _topic_business_row_facts(
    args: argparse.Namespace,
    business: Any,
) -> tuple[TopicBusinessRowFact, ...]:
    facts = [
        TopicBusinessRowFact(
            collection,
            _parse_topic_row_indices(indices),
            field_name,
            value,
        )
        for collection, indices, field_name, value in args.event_row
    ]
    facts.extend(
        TopicBusinessRowFact(
            collection,
            _parse_topic_row_indices(indices),
            field_name,
            value,
            kind=resolve_topic_business_value_choice(
                business,
                channel="event-row",
                owner=(collection, field_name),
                handle=value_choice,
            ),
        )
        for collection, indices, field_name, value_choice, value in args.event_row_as
    )
    return tuple(facts)


def _parse_topic_row_indices(value: str) -> tuple[int, ...]:
    if value == "-":
        return ()
    try:
        return tuple(int(part) for part in value.split(","))
    except ValueError as exc:
        raise GatewayInputError(
            "Topic event row indices must be comma-separated integers"
        ) from exc


def _topic_business_entry_facts(
    args: argparse.Namespace,
    business: Any,
) -> tuple[TopicBusinessEntryFact, ...]:
    facts = [
        TopicBusinessEntryFact(
            scope,
            _parse_topic_row_indices(indices),
            key,
            value,
        )
        for scope, indices, key, value in args.event_entry
    ]
    facts.extend(
        TopicBusinessEntryFact(
            scope,
            _parse_topic_row_indices(indices),
            key,
            value,
            kind=resolve_topic_business_value_choice(
                business,
                channel="event-entry",
                owner=(scope,),
                handle=value_choice,
            ),
        )
        for scope, indices, key, value_choice, value in args.event_entry_as
    )
    return tuple(facts)


def _topic_business_entry_object_facts(
    args: argparse.Namespace,
    business: Any,
) -> tuple[TopicBusinessEntryObjectFact, ...]:
    facts = [
        TopicBusinessEntryObjectFact(
            scope,
            _parse_topic_row_indices(indices),
            key,
            field_name,
            value,
        )
        for scope, indices, key, field_name, value in args.event_entry_object
    ]
    facts.extend(
        TopicBusinessEntryObjectFact(
            scope,
            _parse_topic_row_indices(indices),
            key,
            field_name,
            value,
            kind=resolve_topic_business_value_choice(
                business,
                channel="event-entry-object",
                owner=(scope, field_name),
                handle=value_choice,
            ),
        )
        for (
            scope,
            indices,
            key,
            field_name,
            value_choice,
            value,
        ) in args.event_entry_object_as
    )
    return tuple(facts)


def _topic_business_entry_row_facts(
    args: argparse.Namespace,
    business: Any,
) -> tuple[TopicBusinessEntryRowFact, ...]:
    facts = [
        TopicBusinessEntryRowFact(
            scope,
            _parse_topic_row_indices(indices),
            key,
            _parse_topic_entry_item_index(item_index),
            field_name,
            value,
        )
        for scope, indices, key, item_index, field_name, value in args.event_entry_row
    ]
    facts.extend(
        TopicBusinessEntryRowFact(
            scope,
            _parse_topic_row_indices(indices),
            key,
            _parse_topic_entry_item_index(item_index),
            field_name,
            value,
            kind=resolve_topic_business_value_choice(
                business,
                channel="event-entry-row",
                owner=(scope, field_name),
                handle=value_choice,
            ),
        )
        for (
            scope,
            indices,
            key,
            item_index,
            field_name,
            value_choice,
            value,
        ) in args.event_entry_row_as
    )
    return tuple(facts)


def _parse_topic_entry_item_index(value: str) -> int:
    try:
        return int(value)
    except ValueError as exc:
        raise GatewayInputError(
            "Topic exact event entry row index must be an integer"
        ) from exc


def resolve_monitored_topic_input(
    args: argparse.Namespace, *, env: Mapping[str, str], connection: GatewayConnection,
    detected_version: str, live_info: Mapping[str, Any], dispatcher: WwiseDispatcher,
) -> Any:
    """Bind signal filters to the same owned frontend authority as emission."""
    constructor = getattr(args, "pending_signal_topic_input", None)
    if constructor is None:
        return args.typed_topic_input
    from dataclasses import replace
    from wwise_waapi.authoring_model_business import require_owned_widget

    resource_connection = connection
    if math.isinf(connection.timeout):
        # A count/idle-bounded monitor has no total duration, but scope reads
        # remain finite functions. This budget applies only to resource setup.
        resource_connection = replace(
            connection, timeout=DEFAULT_TIMEOUT, deadline=GatewayDeadline.start(DEFAULT_TIMEOUT),
        )
    context = authoring_resource_context(
        args, env=env, connection=resource_connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher,
    )
    model = AuthoringResourceStore(resolve_transaction_state_directory(args, env=env)).resolve(
        args.signal_model, context=context, kind="model",
    )
    require_owned_widget(model, args.signal_widget)
    identities = (
        TopicBusinessFact("handle-id", model["native_id"]),
        TopicBusinessFact("widget-id", args.signal_widget),
    )
    args.typed_topic_input = materialize_topic_business_inputs(
        **{**constructor, "option_facts": identities, "match_facts": identities},
    )
    return args.typed_topic_input


def compile_monitored_topic_event_validator(
    topic: str, *, version: str, authoring_ui_profile: bool,
) -> Callable[[Any], Any]:
    """Keep a small exact native-shape diagnostic without accepting bad events."""
    validator = compile_semantic_event_validator(
        topic, version=version, authoring_ui_profile=authoring_ui_profile,
    )

    def validate_event(event: Any) -> Any:
        try:
            return validator(event)
        except SemanticValidationError as exc:
            diagnostic = None
            if probe_gateway_json_document_size(event, 2048) == "ok":
                diagnostic = json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            raise SubscriptionEventValidationError(
                topic, validation_failure=exc.as_dict(), event_json=diagnostic,
            ) from exc

    return validate_event


def subscription_timeout(args: argparse.Namespace, connection: GatewayConnection) -> dict[str, Any]:
    """Describe the total wait policy on success, timeout or cancellation."""

    unbounded = math.isinf(connection.timeout)
    if args.command == "stream-topic" and args.timeout is None:
        source = "default_continuous"
    elif unbounded:
        source = "explicit_no_timeout"
    else:
        source = "explicit" if args.timeout is not None else "default"
    return {
        "mode": "unbounded" if unbounded else "finite",
        "seconds": None if unbounded else connection.timeout,
        "source": source,
    }


def reserved_topic_wait_timeout(connection: GatewayConnection) -> float:
    """Leave bounded in-deadline time for unsubscribe, evidence, and close."""

    remaining = connection.deadline.require_remaining("prepare bounded topic wait")
    reserve = min(
        TOPIC_CLEANUP_RESERVE_MAX_SECONDS,
        remaining * TOPIC_CLEANUP_RESERVE_RATIO,
    )
    return max(0.0, remaining - reserve)


def preflight_topic(
    args: argparse.Namespace, *, env: Mapping[str, str],
) -> dict[str, Any] | None:
    """Reject unreflected routes before validating counts and business inputs."""

    boundary = _preflight_topic_route(args, env=env)
    if boundary is not None:
        return boundary
    if args.command == "stream-topic" and args.idle_timeout is not None:
        if not math.isfinite(args.idle_timeout) or args.idle_timeout <= 0:
            raise GatewayInputError("idle-timeout must be finite and greater than zero")
    if (
        args.command == "wait-topic"
        and args.no_timeout
        and args.timeout is not None
    ):
        raise GatewayInputError(
            "wait-topic --no-timeout cannot be combined with global --timeout"
        )
    if args.event_count is None:
        raise GatewayInputError(
            f"{args.command} --event-count must be explicitly set between "
            f"1 and {MAX_WAIT_EVENT_COUNT}"
        )
    if not 1 <= args.event_count <= MAX_WAIT_EVENT_COUNT:
        raise GatewayInputError(
            f"{args.command} --event-count must be between 1 and "
            f"{MAX_WAIT_EVENT_COUNT}"
        )
    _preflight_typed_topic_input(args, env=env)
    return None


@dataclass(frozen=True, slots=True)
class PreparedTopic:
    options: dict[str, Any]
    match: dict[str, Any]
    validate_event: Callable[[Any], Any]
    result_limit_bytes: int


def prepare_topic(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> PreparedTopic | dict[str, Any]:
    """Resolve the live host boundary, owned input and validator before subscribing."""

    log_boundary = live_log_topic_boundary(args.api, command=args.command, live_info=live_info, common=common)
    if log_boundary is not None:
        return log_boundary
    authoring_boundary = live_authoring_api_boundary(
        args.api,
        command=args.command,
        live_info=live_info,
        common=common,
    )
    if authoring_boundary is not None:
        return authoring_boundary
    try:
        capability = live_capability(
            detected_version,
            args.api,
            live_info=live_info,
        )
    except CapabilityNotFoundError:
        return unreflected_interface_payload(
            args.api,
            detected_version,
            command=args.command,
            common=common,
        )
    route_boundary = catalog_route_boundary_payload(
        capability,
        command=args.command,
        common=common,
    )
    if route_boundary is not None:
        return route_boundary

    typed_topic_input = resolve_monitored_topic_input(
        args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher,
    )
    request_options = dict(typed_topic_input.options)
    match = dict(typed_topic_input.match)

    result_limit_bytes = int(
        capability.execution_contract["result_limit_bytes"]
    )
    validate_event = compile_monitored_topic_event_validator(
        args.api, version=detected_version, authoring_ui_profile=live_info.get("isCommandLine") is False,
    )
    return PreparedTopic(request_options, match, validate_event, result_limit_bytes)
