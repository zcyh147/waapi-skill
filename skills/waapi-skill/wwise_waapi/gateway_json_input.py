"""Bound and strictly validate structured command text before use."""

from __future__ import annotations

import json
import math
from typing import Any

from .gateway_errors import GatewayInputError


MAX_GATEWAY_JSON_INPUT_BYTES = 256 * 1024
MAX_GATEWAY_JSON_DEPTH = 32
MAX_GATEWAY_JSON_NODES = 10_000
MAX_GATEWAY_JSON_STRING_BYTES = 64 * 1024


def parse_json_object(
    text: str,
    option_name: str,
    *,
    max_document_bytes: int = MAX_GATEWAY_JSON_INPUT_BYTES,
    max_string_bytes: int = MAX_GATEWAY_JSON_STRING_BYTES,
) -> dict[str, Any]:
    payload = parse_strict_json(
        text,
        option_name,
        max_document_bytes=max_document_bytes,
        max_string_bytes=max_string_bytes,
    )
    if not isinstance(payload, dict):
        raise GatewayInputError(f"{option_name} must decode to a JSON object")
    return payload


def parse_strict_json(
    text: str,
    option_name: str,
    *,
    max_document_bytes: int = MAX_GATEWAY_JSON_INPUT_BYTES,
    max_string_bytes: int = MAX_GATEWAY_JSON_STRING_BYTES,
) -> Any:
    """Parse one bounded strict JSON document and validate its value graph."""

    if not isinstance(text, str):
        raise GatewayInputError(f"{option_name} must be a JSON string")
    try:
        encoded_size = len(text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise GatewayInputError(f"{option_name} must contain valid Unicode") from exc
    if encoded_size > max_document_bytes:
        raise GatewayInputError(
            f"{option_name} exceeds the {max_document_bytes}-byte JSON input limit"
        )
    try:
        payload = json.loads(
            text,
            parse_constant=_reject_non_json_constant,
            parse_float=_parse_strict_json_float,
            object_pairs_hook=_reject_duplicate_gateway_json_keys,
        )
    except json.JSONDecodeError as exc:
        raise GatewayInputError(f"{option_name} must be valid JSON: {exc.msg}") from exc
    except RecursionError as exc:
        raise GatewayInputError(
            f"{option_name} exceeds the {MAX_GATEWAY_JSON_DEPTH}-level JSON depth limit"
        ) from exc
    except ValueError as exc:
        raise GatewayInputError(f"{option_name} must be strict JSON: {exc}") from exc
    _validate_gateway_json_graph(
        payload,
        option_name=option_name,
        max_string_bytes=max_string_bytes,
    )
    return payload


def _reject_non_json_constant(token: str) -> Any:
    raise ValueError(f"non-finite number {token!r} is not JSON")


def _parse_strict_json_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"non-finite number {token!r} is not JSON")
    return value


def _reject_duplicate_gateway_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError(f"duplicate JSON key {key!r}")
        payload[key] = value
    return payload


def _validate_gateway_json_graph(
    value: Any,
    *,
    option_name: str,
    max_string_bytes: int = MAX_GATEWAY_JSON_STRING_BYTES,
) -> None:
    stack: list[tuple[Any, int]] = [(value, 1)]
    nodes = 0
    while stack:
        current, depth = stack.pop()
        if depth > MAX_GATEWAY_JSON_DEPTH:
            raise GatewayInputError(
                f"{option_name} exceeds the {MAX_GATEWAY_JSON_DEPTH}-level JSON depth limit"
            )
        nodes += 1
        if nodes > MAX_GATEWAY_JSON_NODES:
            raise GatewayInputError(
                f"{option_name} exceeds the {MAX_GATEWAY_JSON_NODES}-node JSON input limit"
            )
        if isinstance(current, str):
            _validate_gateway_json_string(
                current,
                option_name=option_name,
                max_string_bytes=max_string_bytes,
            )
            continue
        if isinstance(current, float) and not math.isfinite(current):
            raise GatewayInputError(f"{option_name} must not contain non-finite numbers")
        if isinstance(current, dict):
            nodes += len(current)
            if nodes > MAX_GATEWAY_JSON_NODES:
                raise GatewayInputError(
                    f"{option_name} exceeds the {MAX_GATEWAY_JSON_NODES}-node JSON input limit"
                )
            for key, item in current.items():
                _validate_gateway_json_string(
                    key,
                    option_name=option_name,
                    max_string_bytes=max_string_bytes,
                )
                stack.append((item, depth + 1))
        elif isinstance(current, list):
            stack.extend((item, depth + 1) for item in current)


def _validate_gateway_json_string(
    value: str,
    *,
    option_name: str,
    max_string_bytes: int = MAX_GATEWAY_JSON_STRING_BYTES,
) -> None:
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise GatewayInputError(f"{option_name} must contain valid Unicode") from exc
    if size > max_string_bytes:
        raise GatewayInputError(
            f"{option_name} contains a string longer than the "
            f"{max_string_bytes}-byte string limit"
        )
