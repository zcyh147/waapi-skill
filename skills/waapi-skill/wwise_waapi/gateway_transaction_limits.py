"""Terminal verification budgets for exact, closed transaction requests."""

from __future__ import annotations

from typing import Any, Mapping

from .authoring_layout import LAYOUT_VERSIONS
from .authoring_layout_business import LAYOUT_SET_URI, validate_layout_call
from .builders.schema import validate_semantic_payload
from .canonical import canonical_json_bytes
from .gateway_encoding import gateway_json_document_size
from .gateway_errors import GatewayInputError
from .host_paths import host_path_comparison_key, parse_absolute_host_path
from .host_ui_debug_business import (
    MAX_COLLECTION_ITEMS,
    MAX_HOST_PLAN_BYTES,
    MAX_PATH_BYTES,
    MAX_TEXT_BYTES,
)
from .operation_drafts import MAX_OPERATION_DRAFT_EVIDENCE_BYTES
from .operation_registry import parse_operation_request
from .runtime_inspection_business_contracts import LOG_ADD_ITEM_URI, MAX_LOG_MESSAGE_BYTES


# A terminal successful verification, whether strongly ``verified`` or the
# explicit weaker ``result_schema_checked`` boundary, has already sealed its
# complete evidence in ``verification_recorded``.  Keep stdout small enough
# for the agent broker while retaining the exact ``agent_result`` and a
# canonical digest that binds the projection to the journal evidence.
# Projection is intentionally delayed until transport cleanup succeeds.
TRANSACTION_VERIFY_SUCCESS_STDOUT_BUDGET_BYTES = 24 * 1024
# Closed layout constructors retain their exact sealed request in agent_result.
# Their exceptional capacity is bounded by the existing Draft seal ceiling plus
# the ordinary terminal framing allowance, always below the global result cap.
LAYOUT_BLUEPRINT_VERIFY_STDOUT_BUDGET_BYTES = (
    MAX_OPERATION_DRAFT_EVIDENCE_BYTES + TRANSACTION_VERIFY_SUCCESS_STDOUT_BUDGET_BYTES
)
TRANSACTION_VERIFY_SUCCESS_ENVELOPE_RESERVE_BYTES = 2 * 1024
TRANSACTION_VERIFY_AGENT_VIEW_TARGET_BYTES = 12 * 1024


def layout_blueprint_terminal_budget(request: Any) -> int:
    """Admit only an exact closed constructor, with prewrite rendered-request fit."""
    ordinary = TRANSACTION_VERIFY_SUCCESS_STDOUT_BUDGET_BYTES
    if (not isinstance(request, Mapping)
            or set(request) != {'contract', 'version', 'operation', 'arguments'}
            or request.get('contract') != 'waapi-skill.operation-request/v1'
            or request.get('operation') != 'waapi.call'
            or request.get('version') not in LAYOUT_VERSIONS):
        return ordinary
    arguments = request.get('arguments')
    if (not isinstance(arguments, Mapping)
            or set(arguments) != {'api', 'args', 'options', 'layout_binding'}
            or arguments.get('api') != LAYOUT_SET_URI
            or not isinstance(arguments.get('layout_binding'), Mapping)
            or 'layout_blueprint' not in arguments['layout_binding']):
        return ordinary
    try:
        validate_layout_call(request['version'], LAYOUT_SET_URI,
            arguments['args'], arguments['options'], arguments['layout_binding'])
    except (ValueError, TypeError, KeyError):
        return ordinary
    # Size in its terminal nesting, using the actual pretty UTF-8 stdout encoder;
    # quotes, backslashes, multibyte text and indentation all count. The remaining
    # fixed allowance carries result framing, bounded cleanup and digests.
    observed = gateway_json_document_size({'agent_result': {'request': request}},
        stop_after_bytes=MAX_OPERATION_DRAFT_EVIDENCE_BYTES)
    if observed > MAX_OPERATION_DRAFT_EVIDENCE_BYTES:
        raise GatewayInputError('Layout constructor request exceeds its bounded terminal UTF-8 capacity')
    return (ordinary if observed <= TRANSACTION_VERIFY_AGENT_VIEW_TARGET_BYTES
        else LAYOUT_BLUEPRINT_VERIFY_STDOUT_BUDGET_BYTES)


def transaction_verify_terminal_budget(request: Any) -> int:
    """Select bounded exceptional capacity only for reviewed closed requests."""
    ordinary = TRANSACTION_VERIFY_SUCCESS_STDOUT_BUDGET_BYTES
    if (isinstance(request, Mapping)
            and request.get("operation") in {"object.create", "object.set"}):
        try:
            parse_operation_request(request, expected_version=request.get("version"))
        except (ValueError, TypeError, KeyError):
            return ordinary
        # Keep the exact legal graph request and verified occurrence receipts.
        # Their ordinary envelope allowance is separate from a large rendered
        # request, as for the existing exact-message terminal projection.
        observed = gateway_json_document_size({'agent_result': {'request': request}},
            stop_after_bytes=MAX_OPERATION_DRAFT_EVIDENCE_BYTES)
        if observed > MAX_OPERATION_DRAFT_EVIDENCE_BYTES:
            raise GatewayInputError('Graph request exceeds its bounded terminal UTF-8 capacity')
        return ordinary if observed <= TRANSACTION_VERIFY_AGENT_VIEW_TARGET_BYTES else observed + ordinary
    layout_budget = layout_blueprint_terminal_budget(request)
    if layout_budget != ordinary:
        return layout_budget
    if (not isinstance(request, Mapping)
            or set(request) != {'contract', 'version', 'operation', 'arguments'}
            or request.get('contract') != 'waapi-skill.operation-request/v1'
            or request.get('operation') != 'waapi.call'
            or request.get('version') not in {'2023.1', '2024.1', '2025.1'}):
        return ordinary
    arguments = request.get('arguments')
    if (isinstance(arguments, Mapping) and set(arguments) == {'api', 'args', 'options'}
            and arguments.get('api') == LOG_ADD_ITEM_URI and arguments.get('options') == {}
            and isinstance(arguments.get('args'), Mapping)):
        native = arguments['args']
        try:
            parse_operation_request(request, expected_version=request['version'])
            from wwise_waapi.builders.schema import validate_resolved_semantic_payload
            validate_resolved_semantic_payload(LOG_ADD_ITEM_URI, native, {}, version=request['version'])
            message = native.get('message')
            if (set(native) != {'message', 'channel', 'severity'} or not isinstance(message, str)
                    or len(message.encode('utf-8')) > MAX_LOG_MESSAGE_BYTES or '\x00' in message):
                return ordinary
        except (ValueError, TypeError, KeyError):
            return ordinary
        # A UTF-8 input byte can require six JSON bytes (for example \u0001).
        # Exact closed request framing is below 1 KiB; ordinary terminal framing
        # stays fixed. No other API or invalid message receives this allowance.
        rendered_limit = 6 * MAX_LOG_MESSAGE_BYTES + 1024
        observed = gateway_json_document_size({'agent_result': {'request': request}},
            stop_after_bytes=rendered_limit)
        if observed > rendered_limit:
            return ordinary
        return ordinary if observed <= TRANSACTION_VERIFY_AGENT_VIEW_TARGET_BYTES else observed + ordinary
    if (not isinstance(arguments, Mapping)
            or set(arguments) != {'api', 'args', 'options', 'io_root'}
            or arguments.get('api') != 'ak.wwise.debug.generateToneWAV'
            or arguments.get('options') != {} or not isinstance(arguments.get('args'), Mapping)):
        return ordinary
    native = arguments['args']
    try:
        parse_operation_request(request, expected_version=request['version'])
        validate_semantic_payload(arguments['api'], native, {}, version=request['version'])
        path = native['path']
        markers = native.get('markers', [])
        layout = native.get('channelConfig', '1.0')
        channels = ((int(layout.split()[1][0]) + 1) ** 2 if layout.startswith('Ambisonics ')
            else sum(int(part) for part in layout.split('.')))
        mask = native.get('waveformChannelMask')
        if (not path.casefold().endswith('.wav')
                or host_path_comparison_key(str(parse_absolute_host_path(path).pure_path.parent)) != host_path_comparison_key(arguments['io_root'])
                or mask is not None and (isinstance(mask, bool) or not isinstance(mask, int) or not 0 <= mask < 1 << channels)
                or (layout.startswith('Ambisonics ') and native.get('waveform', 'silence') != 'silence'
                    and native.get('setAnonymous') is not True)):
            return ordinary
        if (len(canonical_json_bytes(native)) > MAX_HOST_PLAN_BYTES
                or not isinstance(path, str) or len(path.encode('utf-8')) > MAX_PATH_BYTES
                or not isinstance(markers, list) or len(markers) > MAX_COLLECTION_ITEMS
                or any('label' in row and (not isinstance(row['label'], str)
                    or '\x00' in row['label'] or len(row['label'].encode('utf-8')) > MAX_TEXT_BYTES) for row in markers)):
            return ordinary
    except (ValueError, TypeError, KeyError):
        return ordinary
    # Host plans are shallow and sealed under 128 KiB. Retaining their exact
    # request uses the existing 256 KiB rendered-request/Draft ceiling plus
    # ordinary terminal framing. No input count/label bound is reduced.
    rendered_limit = min(MAX_OPERATION_DRAFT_EVIDENCE_BYTES, 2 * MAX_HOST_PLAN_BYTES)
    observed = gateway_json_document_size({'agent_result': {'request': request}},
        stop_after_bytes=rendered_limit)
    if observed > rendered_limit:
        raise GatewayInputError('Tone request exceeds its bounded rendered terminal UTF-8 capacity')
    return ordinary if observed <= TRANSACTION_VERIFY_AGENT_VIEW_TARGET_BYTES else LAYOUT_BLUEPRINT_VERIFY_STDOUT_BUDGET_BYTES
