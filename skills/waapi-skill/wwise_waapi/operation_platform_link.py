"""Platform-specific field link edits with independent link-state readback."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from .builders.common import SemanticPreview
from .builders.identity import ResolvedObject
from .operation_contracts import (
    object_contract as _object_contract,
    OperationContractError,
    OperationRequest,
    ReadCall,
    selection_guidance as _selection_guidance,
)
from .operation_field_metadata import (
    _non_empty_string,
    _read_property_info,
    PLATFORM_ARGUMENT_SCHEMA,
)
from .operation_identity import _resolve_identity, IDENTITY_ARGUMENT_SCHEMA
from .operation_object_reads import _valid_object_id
from .operation_preview import _closed_operation_preview


_Spec = TypeVar("_Spec")
OBJECT_IS_LINKED_URI = "ak.wwise.core.object.isLinked"
OBJECT_SET_LINKED_URI = "ak.wwise.core.object.setLinked"


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "object.setLinked": spec(
            "object.setLinked",
            OBJECT_SET_LINKED_URI,
            "property-reference",
            "Link or unlink one property, reference, or object list for one explicit platform.",
            ("object", "property", "platform", "linked"),
            argument_contract=_object_contract(
                ("object", "property", "platform", "linked"),
                {
                    "object": IDENTITY_ARGUMENT_SCHEMA,
                    "property": {"type": "string", "minLength": 1},
                    "platform": PLATFORM_ARGUMENT_SCHEMA,
                    "linked": {"type": "boolean"},
                },
            ),
            identity_arguments=("object",),
            constraints=(
                "pre-state and post-state are read with ak.wwise.core.object.isLinked",
                "the platform is explicit and the linked value must be a JSON boolean",
                "the same object/property/platform tuple is rebound before execution",
            ),
            supported_versions=("2023.1", "2024.1", "2025.1"),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user explicitly asks to link or unlink one property, reference, or object list for a platform.",
                ),
                avoid_when=("The user wants to change the field value rather than its platform link state.",),
                preferred_over=(
                    ("object.setProperty", "the requested outcome is link state, not a scalar property value"),
                    ("object.setReference", "the requested outcome is link state, not a reference target"),
                    ("object.set", "the requested outcome is link state, which object.set intentionally does not own"),
                ),
            ),
        ),
    }


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    target = _resolve_identity(arguments.get("object"), role="object", read=read)
    field_name = _non_empty_string(arguments.get("property"), field="property")
    platform = _non_empty_string(arguments.get("platform"), field="platform")
    linked = arguments.get("linked")
    if not isinstance(linked, bool):
        raise OperationContractError("INVALID_ARGUMENT", "object.setLinked linked must be a JSON boolean.")
    info = _read_property_info(read, object_id=target.object, name=field_name)
    if info.supports.get("unlink") is not True:
        raise OperationContractError(
            "LINK_UNSUPPORTED",
            "Live property metadata does not support platform link/unlink for this field.",
            details={"field": field_name, "supports": dict(info.supports)},
        )
    before_result = read(
        OBJECT_IS_LINKED_URI,
        {"object": target.object, "property": field_name, "platform": platform},
        {},
    )
    before = before_result.get("linked") if isinstance(before_result, Mapping) else None
    if not isinstance(before, bool):
        raise OperationContractError(
            "INVALID_READBACK",
            "object.isLinked must return one linked boolean.",
            details={"result": before_result},
        )
    if before is linked:
        raise OperationContractError(
            "NO_OP",
            "object.setLinked already matches the requested link state.",
            details={"field": field_name, "platform": platform, "linked": linked},
        )
    dispatch_args = {
        "object": target.object,
        "property": field_name,
        "platform": platform,
        "linked": linked,
    }
    preview = _closed_operation_preview(
        uri=OBJECT_SET_LINKED_URI,
        args=dispatch_args,
        options={},
        version=request.version,
        family="property-reference",
        metadata={
            "closed_platform_link": True,
            "field_info": info.as_dict(),
            "linked_before": before,
        },
    )
    pre_state = {
        "linked_before": {
            "object_id": target.object,
            "property": field_name,
            "platform": platform,
            "linked": before,
        }
    }
    verification = {
        "kind": "object-linked-state",
        "version": request.version,
        "object_id": target.object,
        "property": field_name,
        "platform": platform,
        "expected_linked": linked,
    }
    cleanup = {
        "kind": "restore-platform-link-state",
        "automatic": False,
        "automatic_retry": False,
        "snapshot": dict(pre_state["linked_before"]),
    }
    return preview, {"object": target}, pre_state, verification, cleanup


def guard(*, pre_state, read_call, readbacks, assertions):
    linked_before = pre_state.get("linked_before") if isinstance(pre_state, Mapping) else None
    if isinstance(linked_before, Mapping):
        object_id = linked_before.get("object_id")
        field_name = linked_before.get("property")
        platform = linked_before.get("platform")
        expected_linked = linked_before.get("linked")
        if (
            not _valid_object_id(object_id)
            or not isinstance(field_name, str)
            or not field_name
            or not isinstance(platform, str)
            or not platform
            or not isinstance(expected_linked, bool)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Platform-link precondition snapshot is malformed.",
            )
        args = {"object": object_id, "property": field_name, "platform": platform}
        result = read_call(OBJECT_IS_LINKED_URI, args, {})
        if not isinstance(result, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                "object.isLinked precondition readback must be an object.",
            )
        actual_linked = result.get("linked")
        readbacks.append(
            {
                "role": "object-linked-state",
                "uri": OBJECT_IS_LINKED_URI,
                "args": args,
                "options": {},
                "result": dict(result),
            }
        )
        assertions.append(
            {
                "name": "object platform link pre-state unchanged",
                "passed": actual_linked is expected_linked,
                "evidence": {"expected": expected_linked, "actual": actual_linked},
            }
        )


def verify(*, plan, check_result_schema, verified_readback, check):
    version = plan.get("version")
    object_id = plan.get("object_id")
    field_name = plan.get("property")
    platform = plan.get("platform")
    expected = plan.get("expected_linked")
    if (
        not isinstance(version, str)
        or not _valid_object_id(object_id)
        or not isinstance(field_name, str)
        or not field_name
        or not isinstance(platform, str)
        or not platform
        or not isinstance(expected, bool)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Platform-link verification plan is malformed.",
        )
    check_result_schema(OBJECT_SET_LINKED_URI, version)
    result = verified_readback(
        OBJECT_IS_LINKED_URI,
        {"object": object_id, "property": field_name, "platform": platform},
        version=version,
    )
    check(
        "platform link state matches",
        result.get("linked") is expected,
        {"expected": expected, "actual": result.get("linked")},
    )
