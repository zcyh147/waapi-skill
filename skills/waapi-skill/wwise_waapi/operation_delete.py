"""Single-object deletion boundaries, irreversible preview and GUID absence check."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from .builders.identity import ResolvedObject
from .builders.object_mutation import ObjectMutationBuilder
from .operation_contracts import (
    object_contract as _object_contract,
    OperationContractError,
    OperationRequest,
    ReadCall,
    selection_guidance as _selection_guidance,
)
from .operation_identity import _resolve_identity, IDENTITY_ARGUMENT_SCHEMA
from .operation_import import (
    AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS,
    ImportContractError,
    normalize_auto_check_out_to_source_control,
)


_Spec = TypeVar("_Spec")
_DELETE_AUTO_CHECK_OUT_SCHEMA: Mapping[str, Any] = {
    "type": "boolean",
    "default": False,
    "supported_versions": list(AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS),
    "description": (
        "Ask Wwise to check out affected source-control files before deletion. "
        "Omission defaults to false; explicit use is accepted only in Wwise "
        "2023.1-2025.1."
    ),
}


def _reject_protected_delete(target: ResolvedObject) -> None:
    row = target.row
    path = row.get("path")
    name = row.get("name")
    object_type = row.get("type")
    protected = object_type == "Project" or path in {"\\", ""} or (
        name == "Default Work Unit" and isinstance(path, str) and path.count("\\") <= 2
    )
    if protected:
        raise OperationContractError(
            "PROTECTED_TARGET",
            "Project roots and default work units cannot be deleted through the stable transaction interface.",
            details={"target": target.as_dict()},
        )


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "object.delete": spec(
            "object.delete",
            "ak.wwise.core.object.delete",
            "object-mutation",
            "Delete one live-resolved non-protected object and verify GUID absence.",
            ("object",),
            ("auto_check_out_to_source_control",),
            argument_contract=_object_contract(
                ("object",),
                {
                    "object": IDENTITY_ARGUMENT_SCHEMA,
                    "auto_check_out_to_source_control": _DELETE_AUTO_CHECK_OUT_SCHEMA,
                },
                optional=("auto_check_out_to_source_control",),
            ),
            identity_arguments=("object",),
            constraints=(
                "embedded RTPC entries reject direct deletion before preview; this operation never deletes their owner as a fallback",
                "auto_check_out_to_source_control defaults to false and is accepted only in Wwise 2023.1-2025.1; explicit use on 2021.1/2022.1 fails before connection",
            ),
            selection_guidance=_selection_guidance(
                use_when=("The intended outcome is deletion of one existing object and nothing replaces it.",),
                avoid_when=(
                    "Deletion is only an implementation step toward replace, move, or another higher-level outcome.",
                ),
                choose_instead=(
                    (
                        "object.create",
                        "one exact same-name subtree replacement fits its guarded replace contract",
                    ),
                    (
                        "object.move",
                        "the intended outcome is moving an object; report the packaged boundary rather than synthesize delete/create",
                    ),
                ),
            ),
        ),
    }


def prepare(request: OperationRequest, *, arguments: Mapping[str, Any], read: ReadCall):
    roles: dict[str, ResolvedObject] = {}
    metadata: dict[str, Any] = {}
    target = _resolve_identity(arguments["object"], role="object", read=read)
    _reject_protected_delete(target)
    if target.row.get("type") == "RTPC":
        raise OperationContractError(
            "EMBEDDED_OBJECT_DELETE_BOUNDARY",
            "RTPC bindings are embedded list entries; Wwise does not support direct object.delete for them.",
            details={
                "object_id": target.object,
                "object_type": "RTPC",
                "operation": "object.delete",
                "repair": "Remove this binding in Wwise Authoring; do not retry object.delete or delete the owning Sound as a workaround.",
            },
        )
    roles["object"] = target
    try:
        auto_check_out = normalize_auto_check_out_to_source_control(
            arguments.get("auto_check_out_to_source_control"),
            version=request.version,
            supplied="auto_check_out_to_source_control" in arguments,
        )
    except ImportContractError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details=exc.details,
        ) from exc
    preview = ObjectMutationBuilder(version=request.version).delete(
        object=target,
        auto_check_out_to_source_control=auto_check_out,
    )
    metadata["source_control_policy"] = {
        "auto_check_out_to_source_control": auto_check_out,
        "supported": (
            request.version in AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS
        ),
        "dispatched": (
            "autoCheckOutToSourceControl"
            in preview.envelope.args
        ),
    }
    verification = {"kind": "guid-absent", "object_id": target.object}
    cleanup = {"kind": "none-after-delete", "irreversible": True}
    return preview, roles, metadata, verification, cleanup


def verify(*, plan, read_object, check):
    rows = read_object(object_id=plan.get("object_id"), fields=("id", "name", "type", "path"))
    check("deleted GUID is absent", len(rows) == 0, rows)
