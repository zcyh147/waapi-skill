"""Shared property and result-binding shapes for closed object graph declarations."""

from __future__ import annotations

from typing import Any, Mapping


_OBJECT_PROPERTY_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["name", "value"],
    "additionalProperties": False,
    "properties": {
        "name": {
            "type": "string",
            "minLength": 1,
            "maxLength": 128,
            "pattern": r"^[:_a-zA-Z0-9]+$",
            "description": (
                "Mutation token without @. If this conversation's successful "
                "live query returned exact accessor @Foo, submit Foo by removing "
                "exactly one leading @. Never infer it from other text."
            ),
            "live_query_accessor_mapping": {
                "source": "successful_live_query_in_this_conversation",
                "query": "@Foo",
                "mutation": "Foo",
                "transform": "remove_exactly_one_leading_at",
                "guessing": False,
            },
        },
        "value": {"description": "Finite JSON scalar validated against live getPropertyInfo metadata."},
    },
}
_GRAPH_RESULT_BINDINGS_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "array", "minItems": 1, "maxItems": 128, "uniqueItems": True,
    "description": "Gateway-owned declaration result bindings; no native identities or caller paths.",
    "items": {"type": "object", "required": ["result_handle", "request_path"], "additionalProperties": False,
        "properties": {"result_handle": {"type": "string", "pattern": r"^bnh1-[0-9a-f]{32}$"},
            "request_path": {"type": "string", "minLength": 1, "maxLength": 1024}}},
}
