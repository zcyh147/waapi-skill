"""Authoring screen capture and bounded image result checks."""

from __future__ import annotations

import base64
import binascii
from typing import Any, Callable, Mapping, TypeVar

from .builders.common import SemanticPreview
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_field_metadata import _non_empty_string
from .operation_preview import _closed_operation_preview
from .operation_verification import _execution_payload


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "ui.captureScreen": spec(
            "ui.captureScreen",
            "ak.wwise.ui.captureScreen",
            "ui",
            "Capture the whole Wwise UI or one named view through a stable five-version request.",
            (),
            ("view_name", "view_channel", "rect"),
            argument_contract=_object_contract(
                (),
                {
                    "view_name": {"type": "string", "minLength": 1},
                    "view_channel": {"type": "integer", "minimum": 1, "maximum": 4},
                    "rect": _object_contract(
                        ("x", "y", "width", "height"),
                        {
                            "x": {"type": "integer", "minimum": 0},
                            "y": {"type": "integer", "minimum": 0},
                            "width": {"type": "integer", "minimum": 1},
                            "height": {"type": "integer", "minimum": 1},
                        },
                    ),
                },
                optional=("view_name", "view_channel", "rect"),
            ),
            constraints=(
                "view_channel maps to viewSyncGroup in 2021.1 and viewSelectionChannel in 2022.1-2025.1",
                "rect is always a complete x/y/width/height object even though 2021.1 reflection did not mark its members required",
                "the returned image must have a declared image content type and valid bounded base64",
            ),
            selection_guidance=_selection_guidance(
                use_when=("The requested outcome is a Wwise UI or named-view image.",),
                avoid_when=("A generic UI command is being used to approximate the same screenshot outcome.",),
                preferred_over=(
                    ("ui.commands.execute", "the requested business result is a screenshot"),
                ),
            ),
        ),
    }


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any]]:
    dispatch_args: dict[str, Any] = {}
    if "view_name" in arguments:
        dispatch_args["viewName"] = _non_empty_string(
            arguments.get("view_name"),
            field="view_name",
        )
    if "view_channel" in arguments:
        channel = arguments.get("view_channel")
        if isinstance(channel, bool) or not isinstance(channel, int) or not 1 <= channel <= 4:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "ui.captureScreen view_channel must be an integer from 1 through 4.",
            )
        dispatch_args[
            "viewSyncGroup"
            if request.version == "2021.1"
            else "viewSelectionChannel"
        ] = channel
    if "rect" in arguments:
        rect = arguments.get("rect")
        if not isinstance(rect, Mapping):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "ui.captureScreen rect must be a JSON object.",
            )
        dispatch_args["rect"] = dict(rect)
    preview = _closed_operation_preview(
        uri="ak.wwise.ui.captureScreen",
        args=dispatch_args,
        options={},
        version=request.version,
        family="ui",
        metadata={
            "stable_request_adapter": True,
            "view_channel_wire_field": (
                "viewSyncGroup"
                if request.version == "2021.1"
                else "viewSelectionChannel"
            ),
        },
    )
    verification = {
        "kind": "ui-capture-screen-result",
        "version": request.version,
        "max_base64_chars": 1024 * 1024,
    }
    cleanup = {
        "kind": "none",
        "automatic": False,
        "automatic_retry": False,
    }
    return preview, verification, cleanup


def verify(plan, *, execution_result, check_result_schema, check) -> tuple[str, str, bool]:
    success_status = "result_schema_checked"
    verification_strength = "result_schema_only"
    business_state_verified = False
    version = plan.get("version")
    max_chars = plan.get("max_base64_chars")
    if (
        not isinstance(version, str)
        or isinstance(max_chars, bool)
        or not isinstance(max_chars, int)
        or max_chars < 1
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "UI capture verification plan is malformed.",
        )
    check_result_schema("ak.wwise.ui.captureScreen", version)
    payload = _execution_payload(execution_result)
    content_type = payload.get("contentType")
    encoded = payload.get("contentBase64")
    check(
        "screen capture reports an image content type",
        isinstance(content_type, str) and content_type.startswith("image/"),
        {"content_type": content_type},
    )
    encoded_is_bounded = (
        isinstance(encoded, str)
        and bool(encoded)
        and len(encoded) <= max_chars
    )
    check(
        "screen capture base64 is present and bounded",
        encoded_is_bounded,
        {
            "encoded_length": len(encoded) if isinstance(encoded, str) else None,
            "limit": max_chars,
        },
    )
    decoded_length: int | None = None
    valid_base64 = False
    if encoded_is_bounded:
        try:
            decoded = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            pass
        else:
            decoded_length = len(decoded)
            valid_base64 = decoded_length > 0
    check(
        "screen capture content is valid non-empty base64",
        valid_base64,
        {"decoded_length": decoded_length},
    )
    return success_status, verification_strength, business_state_verified
