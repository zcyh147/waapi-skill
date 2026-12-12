"""Validate closed business object selectors before live binding."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any, Mapping

from .gateway_errors import GatewayInputError
from .gateway_identity import _business_object_path_from_segments, _canonical_guid
from .operation_object import ObjectOperationContractError, normalize_object_identity
from .waql import quote_waql_literal


@dataclass(frozen=True, slots=True)
class _BusinessObjectSelector:
    request: Mapping[str, Any]
    kind: str
    expected_id: str | None = None
    expected_path: str | None = None
    expected_type: str | None = None
    expected_name: str | None = None
    expected_class_id: int | None = None


def _business_object_selector_from_namespace(
    args: argparse.Namespace,
) -> _BusinessObjectSelector:
    if getattr(args, "created_result_handle", None) is not None and args.verified_created_from is None:
        raise GatewayInputError("A created result handle requires its exact --verified-created-from transaction")
    parent_supplied = (
        args.parent_id is not None or args.parent_path_segment is not None
    )
    if (
        args.direct_child_type is None
        and args.scoped_child_name is None
        and parent_supplied
    ):
        raise GatewayInputError(
            "Business object parent selectors require --direct-child-type or "
            "--scoped-child-name."
        )
    if args.scoped_child_name is not None:
        if args.parent_path_segment is None or args.parent_id is not None:
            raise GatewayInputError(
                "Business scoped-child binding requires one complete parent path."
            )
        complete_path = _business_object_path_from_segments(
            [*args.parent_path_segment, args.scoped_child_name]
        )
        return _BusinessObjectSelector(
            request={"from": {"path": [complete_path]}},
            kind="scoped-child",
            expected_path=complete_path,
            expected_name=args.scoped_child_name,
        )
    if args.verified_created_from is not None:
        return _BusinessObjectSelector(request={}, kind="verified-created-root")
    if args.object_id is not None:
        if not _canonical_guid(args.object_id):
            raise GatewayInputError(
                "Business object --object-id must be one canonical Wwise GUID."
            )
        return _BusinessObjectSelector(
            request={"from": {"id": [args.object_id]}},
            kind="id",
            expected_id=args.object_id,
        )
    if args.object_path_segment is not None:
        raw_identity = {
            "kind": "path",
            "value": _business_object_path_from_segments(
                args.object_path_segment
            ),
        }
    elif args.exact_type_name is not None:
        raw_identity = {
            "kind": "exact-type-name",
            "type": args.exact_type_name[0],
            "name": args.exact_type_name[1],
        }
    elif args.event_action_of_path_segment is not None:
        raw_identity = {
            "kind": "direct-child",
            "type": "Action",
            "parent": {
                "kind": "path",
                "value": _business_object_path_from_segments(
                    args.event_action_of_path_segment
                ),
            },
        }
    elif args.direct_child_type is not None:
        if args.parent_id is not None:
            if not _canonical_guid(args.parent_id):
                raise GatewayInputError(
                    "Business direct-child --parent-id must be one canonical Wwise GUID."
                )
            parent = {"kind": "id", "value": args.parent_id}
        elif args.parent_path_segment is not None:
            parent = {
                "kind": "path",
                "value": _business_object_path_from_segments(
                    args.parent_path_segment
                ),
            }
        else:
            raise GatewayInputError(
                "Business direct-child binding requires one parent id or path."
            )
        raw_identity = {
            "kind": "direct-child",
            "type": args.direct_child_type,
            "parent": parent,
        }
    else:  # pragma: no cover - argparse requires exactly one selector
        raise GatewayInputError(
            "Business object binding requires an exact GUID, literal path "
            "segments, typed name, or direct-child type plus parent"
        )
    try:
        identity = normalize_object_identity(
            raw_identity,
            path="draft-bind-object.selector",
        )
    except ObjectOperationContractError as exc:
        raise GatewayInputError(str(exc)) from exc
    if identity.kind == "path":
        assert identity.value is not None
        request: Mapping[str, Any] = {"from": {"path": [identity.value]}}
    elif identity.kind == "direct-child":
        assert identity.type is not None and identity.parent is not None
        parent_literal = identity.parent.value
        assert isinstance(parent_literal, (str, int)) and not isinstance(
            parent_literal, bool
        )
        try:
            request = {
                "waql": (
                    f"from object {quote_waql_literal(str(parent_literal))} "
                    "select children where type = "
                    f"{quote_waql_literal(identity.type)} take 2"
                )
            }
        except ValueError as exc:
            raise GatewayInputError(
                "Business direct-child selector contains an unsupported literal."
            ) from exc
    else:
        assert identity.type is not None and identity.name is not None
        request = {
            "waql": (
                f"from type {identity.type} where name = "
                f"{quote_waql_literal(identity.name)} take 2"
            )
        }
    return _BusinessObjectSelector(
        request=request,
        kind=identity.kind,
        expected_path=(
            str(identity.value) if identity.kind == "path" else None
        ),
        expected_type=identity.type,
        expected_name=identity.name,
    )


def preflight_business_object_binding_input(args: argparse.Namespace) -> None:
    """Materialize one closed identity before opening a live client."""

    args._business_object_selector = (  # noqa: SLF001 - argparse namespace cache
        _business_object_selector_from_namespace(args)
    )
