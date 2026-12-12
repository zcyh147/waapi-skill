"""Shared property and result-binding shapes for closed object graph declarations."""

from __future__ import annotations

from typing import Any, Mapping

from .operation_identity import IDENTITY_ARGUMENT_SCHEMA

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


_OBJECT_REFERENCE_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["name", "target"],
    "additionalProperties": False,
    "properties": {
        "name": {
            "type": "string",
            "minLength": 1,
            "maxLength": 128,
            "pattern": r"^[:_a-zA-Z0-9]+$",
            "description": (
                "Mutation token. Copy an exact reference accessor from this "
                "conversation's successful live query unchanged: OutputBus "
                "remains OutputBus. Never infer it from other text."
            ),
            "live_query_accessor_mapping": {
                "source": "successful_live_query_in_this_conversation",
                "query": "OutputBus",
                "mutation": "OutputBus",
                "transform": "copy_exactly",
                "guessing": False,
            },
        },
        "target": IDENTITY_ARGUMENT_SCHEMA,
    },
}
_OBJECT_CREATE_TYPE_TOKEN_DESCRIPTION = (
    "Exact Wwise request token. Natural mappings: Actor Mixer -> ActorMixer; "
    "Random Container / 随机容器 -> RandomSequenceContainer (never RandomContainer); "
    "Blend Container / 混合容器 -> BlendContainer; Sound -> Sound. "
    "Wwise 2025.1 reflects an Actor Mixer as PropertyContainer, but its "
    "object.create request token remains ActorMixer."
)
_OBJECT_CREATE_TYPE_TOKEN_SCHEMA: Mapping[str, Any] = {
    "type": "string",
    "minLength": 1,
    "description": _OBJECT_CREATE_TYPE_TOKEN_DESCRIPTION,
}
_DEFAULT_CONTAINER_WORK_UNIT_PATH_BY_VERSION: Mapping[str, str] = {
    "2021.1": r"\Actor-Mixer Hierarchy\Default Work Unit",
    "2022.1": r"\Actor-Mixer Hierarchy\Default Work Unit",
    "2023.1": r"\Actor-Mixer Hierarchy\Default Work Unit",
    "2024.1": r"\Actor-Mixer Hierarchy\Default Work Unit",
    "2025.1": r"\Containers\Default Work Unit",
}
_ACTOR_MIXER_METADATA_TYPE_BY_VERSION: Mapping[str, str] = {
    "2021.1": "ActorMixer",
    "2022.1": "ActorMixer",
    "2023.1": "ActorMixer",
    "2024.1": "ActorMixer",
    "2025.1": "PropertyContainer",
}
_OBJECT_LIST_NAME_SCHEMA: Mapping[str, Any] = {
    "type": "string",
    "minLength": 1,
    "maxLength": 128,
    "pattern": r"^[:_a-zA-Z0-9]+$",
    "description": (
        "Canonical Wwise object-list name without the native @ prefix. "
        "Source/Effect plug-ins and RTPCs remain dedicated operations."
    ),
}


def _actor_mixer_metadata_scope(
    *,
    version: str | None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "kind": "object_type",
        "one_discovery_for_same_type_targets": True,
        "object_scope_is_for_one_existing_target_only": True,
    }
    if version is None:
        result["actor_mixer_object_type_by_version"] = dict(
            _ACTOR_MIXER_METADATA_TYPE_BY_VERSION
        )
    else:
        result["wwise_version"] = version
        result["actor_mixer_object_type"] = (
            _ACTOR_MIXER_METADATA_TYPE_BY_VERSION[version]
        )
    return result


def _default_container_work_unit_target(
    *,
    version: str | None,
) -> dict[str, Any]:
    if version is None:
        return {
            "default_container_work_unit_path_by_version": dict(
                _DEFAULT_CONTAINER_WORK_UNIT_PATH_BY_VERSION
            )
        }
    return {
        "wwise_version": version,
        "default_container_work_unit_path": (
            _DEFAULT_CONTAINER_WORK_UNIT_PATH_BY_VERSION[version]
        ),
    }
