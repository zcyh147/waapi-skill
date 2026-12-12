"""Own Switch Container assignment declarations, relationship guards and readback."""

from __future__ import annotations

from typing import Any, Callable, Mapping, Protocol, Sequence, TypeVar

from .builders.common import SemanticPreview
from .builders.identity import OBJECT_GET_URI, ResolvedObject
from .builders.switchcontainer import (
    ADD_ASSIGNMENT_URI,
    GET_ASSIGNMENTS_URI,
    REMOVE_ASSIGNMENT_URI,
    SwitchContainerAssignmentBuilder,
)
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ReadCall,
    json_mapping,
    object_contract,
    selection_guidance,
)
from .operation_readbacks import (
    field_value,
    identity_key,
    object_rows,
    parent_value,
    reference_identity,
    same_identity,
)


SWITCH_GROUP_REFERENCE = "SwitchGroupOrStateGroup"
ROLES = ("switch_container", "child", "state_or_switch")
VERIFICATION_KIND = "switch-assignment-pair"
_Spec = TypeVar("_Spec")


class IdentityResolver(Protocol):
    def __call__(self, payload: Any, *, role: str, read: ReadCall) -> ResolvedObject: ...


def operation_specs(
    spec: Callable[..., _Spec], identity_schema: Mapping[str, Any],
) -> dict[str, _Spec]:
    """Build both declarations using the Registry's spec and closed selector schema."""

    remove_child_schema: Mapping[str, Any] = {
        **identity_schema,
        "description": (
            "Identity of the existing direct child whose assignment will be removed. "
            "Use an exact id or full path only when that identity was supplied or "
            "proved directly. When the available evidence is the closed Switch "
            "Container parent plus the child's exact name and type, use scoped-name "
            "with that parent; do not synthesize a full path."
        ),
    }
    remove_container_schema: Mapping[str, Any] = {
        **identity_schema,
        "description": (
            "Identity of the existing Switch Container. Prefer a canonical id "
            "already returned by the Gateway (for example an import result's "
            "parent.id); otherwise copy the complete Wwise path supplied or proved "
            "earlier verbatim. If neither is practical, use exact-type-name with "
            "type SwitchContainer and the exact display name so the Gateway can "
            "prove uniqueness live. Never shorten, infer, or reconstruct a path: "
            "a single display-name segment such as \\Player_Footsteps is not a "
            "complete Wwise path and must not be sent as kind path."
        ),
    }
    remove_value_schema: Mapping[str, Any] = {
        **identity_schema,
        "description": (
            "Identity of the existing direct Switch/State value whose assignment "
            "will be removed. Use an exact id or full path only when that identity "
            "was supplied or proved directly. When the available evidence is the "
            "closed Switch/State Group parent plus the value's exact name and type, "
            "use scoped-name with that parent. Business wording such as Group/Value "
            "describes the relationship; it does not add a Group display-name path "
            "segment between the known parent and value."
        ),
    }

    return {
        "switchContainer.addAssignment": spec(
            "switchContainer.addAssignment",
            ADD_ASSIGNMENT_URI,
            "switchcontainer",
            "Add one validated child/state-or-switch assignment and verify the exact pair appears.",
            ROLES,
            argument_contract=object_contract(ROLES, dict.fromkeys(ROLES, identity_schema)),
            identity_arguments=ROLES,
            constraints=(
                "switch_container must be a SwitchContainer",
                "child must be a direct child of switch_container",
                "state_or_switch must be a direct child of the group referenced by SwitchGroupOrStateGroup",
                "the exact child/state-or-switch pair must be absent; other pairs for that child are preserved",
            ),
            selection_guidance=selection_guidance(
                use_when=("The user asks to add one Switch Container child assignment.",),
                avoid_when=("The Agent would otherwise express the assignment as a generic object list/reference edit.",),
                preferred_over=(
                    ("object.set", "the requested outcome is a Switch Container assignment"),
                    ("object.setReference", "the requested outcome is a Switch Container assignment"),
                ),
            ),
        ),
        "switchContainer.removeAssignment": spec(
            "switchContainer.removeAssignment",
            REMOVE_ASSIGNMENT_URI,
            "switchcontainer",
            "Remove one validated child/state-or-switch assignment and verify the exact pair disappears.",
            ROLES,
            argument_contract=object_contract(
                ROLES,
                {
                    "switch_container": remove_container_schema,
                    "child": remove_child_schema,
                    "state_or_switch": remove_value_schema,
                },
            ),
            identity_arguments=ROLES,
            constraints=(
                "switch_container must be a SwitchContainer",
                "child must be a direct child of switch_container",
                "state_or_switch must be a direct child of the group referenced by SwitchGroupOrStateGroup",
                "the exact child and state_or_switch pair must already exist",
                "an exact child name plus a closed parent requires scoped-name; direct-child is only for one unnamed exactly-one child by type",
                "an exact Switch or State value name plus its closed group parent requires scoped-name",
            ),
            selection_guidance=selection_guidance(
                use_when=("The user asks to remove one existing Switch Container child assignment.",),
                avoid_when=("The Agent would otherwise express the removal as a generic object list/reference edit.",),
                preferred_over=(
                    ("object.set", "the requested outcome is removal of a Switch Container assignment"),
                    ("object.setReference", "the requested outcome is removal of a Switch Container assignment"),
                ),
            ),
        ),
    }


def _assignment_pairs(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    values = result.get("return")
    if not isinstance(values, list) or not all(isinstance(item, Mapping) for item in values):
        raise OperationContractError(
            "INVALID_READBACK",
            "getAssignments runtime result must contain a return array of assignment rows.",
            details={"result": dict(result)},
        )
    pairs: list[dict[str, Any]] = []
    for index, row_value in enumerate(values):
        row = dict(row_value)
        child = reference_identity(row.get("child"))
        state_or_switch = reference_identity(row.get("stateOrSwitch"))
        if child is None or state_or_switch is None:
            raise OperationContractError(
                "INVALID_READBACK",
                "getAssignments rows must expose canonical child and stateOrSwitch identities.",
                details={"index": index, "row": row},
            )
        pairs.append(
            {
                "child": child,
                "stateOrSwitch": state_or_switch,
                "child_key": identity_key(child),
                "state_key": identity_key(state_or_switch),
            }
        )
    return pairs


def _public_assignment_pairs(values: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows = [
        {"child": str(value.get("child_key")), "stateOrSwitch": str(value.get("state_key"))}
        for value in values
    ]
    return sorted(rows, key=lambda row: (row["child"], row["stateOrSwitch"]))


def assignment_snapshot(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Keep the complete, order-independent pair list for edits and imports."""

    return _public_assignment_pairs(_assignment_pairs(result))


def group_reference(rows: Sequence[Mapping[str, Any]]) -> Any:
    if len(rows) != 1:
        return None
    return reference_identity(field_value(rows[0], SWITCH_GROUP_REFERENCE))


def resolve_group(
    container: ResolvedObject, *, read: ReadCall, resolve_identity: IdentityResolver
) -> ResolvedObject:
    """Resolve the container's group for assignment edits and audio imports."""
    reference_result = read(
        OBJECT_GET_URI,
        {"from": {"id": [container.object]}},
        {"return": ["id", "path", SWITCH_GROUP_REFERENCE]},
    )
    reference_rows = object_rows(reference_result)
    reference_id = group_reference(reference_rows)
    if reference_id is None:
        raise OperationContractError(
            "INVALID_RELATIONSHIP",
            "SwitchContainer must expose one canonical SwitchGroupOrStateGroup reference before assignment mutation.",
            details={"rows": reference_rows},
        )
    group_identity_kind = "path" if isinstance(reference_id, str) and reference_id.startswith("\\") else "id"
    group = resolve_identity(
        {"kind": group_identity_kind, "value": reference_id},
        role="switch_group_or_state_group",
        read=read,
    )
    if group.row.get("type") not in {"SwitchGroup", "StateGroup"}:
        raise OperationContractError(
            "INVALID_TARGET_TYPE",
            "SwitchGroupOrStateGroup must resolve to a SwitchGroup or StateGroup.",
            details={"actual_type": group.row.get("type")},
        )
    return group


def require_value_group(state: ResolvedObject, group: ResolvedObject) -> None:
    if not same_identity(parent_value(state.row.get("parent")), group.object):
        raise OperationContractError(
            "INVALID_RELATIONSHIP",
            "state_or_switch must be a direct child of the group referenced by the SwitchContainer.",
            details={"state_parent": parent_value(state.row.get("parent")), "reference_id": group.object},
        )


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
    resolve_identity: IdentityResolver,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    roles = {role: resolve_identity(arguments.get(role), role=role, read=read) for role in ROLES}
    container = roles["switch_container"]
    child = roles["child"]
    state = roles["state_or_switch"]
    if container.row.get("type") != "SwitchContainer":
        raise OperationContractError(
            "INVALID_TARGET_TYPE",
            "switch_container must resolve to a SwitchContainer.",
            details={"actual_type": container.row.get("type")},
        )
    if not same_identity(parent_value(child.row.get("parent")), container.object):
        raise OperationContractError(
            "INVALID_RELATIONSHIP",
            "child must be a direct child of switch_container.",
            details={"child_parent": parent_value(child.row.get("parent")), "container_id": container.object},
        )
    if state.row.get("type") not in {"Switch", "State"}:
        raise OperationContractError(
            "INVALID_TARGET_TYPE",
            "state_or_switch must resolve to a Switch or State.",
            details={"actual_type": state.row.get("type")},
        )
    group = resolve_group(container, read=read, resolve_identity=resolve_identity)
    roles["switch_group_or_state_group"] = group
    require_value_group(state, group)
    assignments_result = read(GET_ASSIGNMENTS_URI, {"id": container.object}, {})
    assignments = _assignment_pairs(assignments_result)
    child_key = identity_key(child.object)
    state_key = identity_key(state.object)
    exact = [row for row in assignments if row["child_key"] == child_key and row["state_key"] == state_key]
    is_add = request.operation == "switchContainer.addAssignment"
    if is_add and exact:
        raise OperationContractError("NO_OP", "The exact Switch Container assignment already exists.", details={"assignment": exact})
    if not is_add and not exact:
        raise OperationContractError(
            "NO_OP",
            "The exact Switch Container assignment does not exist and cannot be removed.",
            details={"assignments": _public_assignment_pairs(assignments)},
        )
    expected_assignments = [dict(row) for row in assignments]
    if is_add:
        expected_assignments.append(
            {
                "child": child.object,
                "stateOrSwitch": state.object,
                "child_key": child_key,
                "state_key": state_key,
            }
        )
    else:
        expected_assignments = [
            row
            for row in expected_assignments
            if not (row["child_key"] == child_key and row["state_key"] == state_key)
        ]
    builder = SwitchContainerAssignmentBuilder(version=request.version)
    build_kwargs = {
        "switch_container": container.object,
        "child": child.object,
        "state_or_switch": state.object,
        "existing_assignments": assignments_result,
    }
    preview = builder.add_assignment(**build_kwargs) if is_add else builder.remove_assignment(**build_kwargs)
    verification = {
        "kind": VERIFICATION_KIND,
        "switch_container_id": container.object,
        "child_id": child.object,
        "state_or_switch_id": state.object,
        "should_exist": is_add,
        "reference_id": group.object,
        "group_type": group.row.get("type"),
        "state_or_switch_type": state.row.get("type"),
        "expected_assignments": _public_assignment_pairs(expected_assignments),
    }
    cleanup = {
        "kind": "remove-added-assignment" if is_add else "restore-removed-assignment",
        "description": (
            "Manual cleanup may remove the exact added pair after a fresh relationship preview."
            if is_add
            else "Manual cleanup may re-add the exact removed pair after a fresh relationship preview."
        ),
        "automatic": False,
        "automatic_retry": False,
        "pair": {"child": child.object, "stateOrSwitch": state.object},
    }
    pre_state = {
        "switch_assignment": {
            "switch_container_id": container.object,
            "reference_id": group.object,
            "selectors": {
                role: json_mapping(arguments[role])
                for role in ROLES
            },
            "assignments": _public_assignment_pairs(assignments),
            "target_pair": {"child": child.object, "stateOrSwitch": state.object},
        }
    }
    return preview, roles, pre_state, verification, cleanup


def revalidate(
    pre_state: Mapping[str, Any],
    roles: Mapping[str, Any],
    *,
    read_call: ReadCall,
    resolve_identity: IdentityResolver,
    assertions: list[Mapping[str, Any]],
    readbacks: list[Mapping[str, Any]],
) -> None:
    """Check original selectors and relationship state after the common role batch."""

    assignment_state = pre_state.get("switch_assignment")
    if not isinstance(assignment_state, Mapping):
        return
    container_id = assignment_state.get("switch_container_id")
    selectors = assignment_state.get("selectors")
    if not isinstance(selectors, Mapping):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Switch Container assignment selector evidence is missing.",
        )
    for role in ROLES:
        selector = selectors.get(role)
        expected_role = roles.get(role)
        if not isinstance(selector, Mapping) or not isinstance(expected_role, Mapping):
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"Switch Container assignment {role} selector evidence is malformed.",
            )
        # Exact IDs are already covered by the bounded role GUID batch.
        # Every other selector must still resolve uniquely to that same
        # GUID, including its recursively resolved parent selector.
        if selector.get("kind") == "id":
            continue
        try:
            resolved = resolve_identity(
                selector,
                role=f"{role}.execution_selector",
                read=read_call,
            )
            passed = same_identity(
                resolved.object, expected_role.get("object")
            )
            evidence: Any = {
                "selector": dict(selector),
                "expected_object": expected_role.get("object"),
                "actual_object": resolved.object,
            }
        except OperationContractError as exc:
            passed = False
            evidence = {
                "selector": dict(selector),
                "expected_object": expected_role.get("object"),
                "error": exc.as_dict(),
            }
        assertions.append(
            {
                "name": f"{role} original selector remains unique and unchanged",
                "passed": passed,
                "evidence": evidence,
            }
        )
    reference_args = {"from": {"id": [container_id]}}
    reference_options = {"return": ["id", "path", SWITCH_GROUP_REFERENCE]}
    reference_result = read_call(OBJECT_GET_URI, reference_args, reference_options)
    if not isinstance(reference_result, Mapping):
        raise OperationContractError("INVALID_READBACK", "SwitchContainer reference execution guard must return an object.")
    reference_rows = object_rows(reference_result)
    actual_reference = group_reference(reference_rows)
    readbacks.append({"role": "switch-container-reference", "uri": OBJECT_GET_URI, "args": reference_args, "options": reference_options, "result": dict(reference_result)})
    assertions.append(
        {
            "name": "SwitchGroupOrStateGroup reference unchanged",
            "passed": same_identity(actual_reference, assignment_state.get("reference_id")),
            "evidence": {"expected": assignment_state.get("reference_id"), "actual": actual_reference},
        }
    )
    assignment_args = {"id": container_id}
    assignment_result = read_call(GET_ASSIGNMENTS_URI, assignment_args, {})
    if not isinstance(assignment_result, Mapping):
        raise OperationContractError("INVALID_READBACK", "getAssignments execution guard must return an object.")
    actual_assignments = assignment_snapshot(assignment_result)
    readbacks.append({"role": "switch-assignments", "uri": GET_ASSIGNMENTS_URI, "args": assignment_args, "options": {}, "result": dict(assignment_result)})
    assertions.append(
        {
            "name": "Switch Container assignments pre-state unchanged",
            "passed": actual_assignments == assignment_state.get("assignments"),
            "evidence": {"expected": assignment_state.get("assignments"), "actual": actual_assignments},
        }
    )


def verify(
    plan: Mapping[str, Any],
    *,
    read_call: ReadCall,
    read_object: Callable[..., list[dict[str, Any]]],
    check: Callable[[str, bool, Any], None],
    readbacks: list[Mapping[str, Any]],
) -> None:
    """Verify the full pair set, container relationship and group membership."""

    container_id = plan.get("switch_container_id")
    args = {"id": container_id}
    result = read_call(GET_ASSIGNMENTS_URI, args, {})
    if not isinstance(result, Mapping):
        raise OperationContractError("INVALID_READBACK", "Switch Container assignment verification must return an object.")
    pairs = _assignment_pairs(result)
    public_pairs = _public_assignment_pairs(pairs)
    readbacks.append({"uri": GET_ASSIGNMENTS_URI, "args": args, "options": {}, "result": dict(result)})
    present = any(
        row["child_key"] == identity_key(plan.get("child_id"))
        and row["state_key"] == identity_key(plan.get("state_or_switch_id"))
        for row in pairs
    )
    should_exist = plan.get("should_exist") is True
    check(
        "assignment pair is present" if should_exist else "assignment pair is absent",
        present is should_exist,
        {
            "pair": {"child": plan.get("child_id"), "stateOrSwitch": plan.get("state_or_switch_id")},
            "assignments": public_pairs,
        },
    )
    check(
        "complete Switch Container assignment state matches expected post-state",
        public_pairs == plan.get("expected_assignments"),
        {"expected": plan.get("expected_assignments"), "actual": public_pairs},
    )

    container_rows = read_object(
        object_id=container_id,
        fields=("id", "type", "path", SWITCH_GROUP_REFERENCE),
    )
    check("Switch Container resolves exactly once after assignment", len(container_rows) == 1, container_rows)
    if len(container_rows) == 1:
        container_row = container_rows[0]
        actual_reference = group_reference(container_rows)
        check("Switch Container type remains valid", container_row.get("type") == "SwitchContainer", container_row.get("type"))
        check(
            "SwitchGroupOrStateGroup reference remains unchanged",
            same_identity(actual_reference, plan.get("reference_id")),
            {"expected": plan.get("reference_id"), "actual": actual_reference},
        )

    child_rows = read_object(
        object_id=plan.get("child_id"),
        fields=("id", "type", "path", "parent"),
    )
    check("assignment child resolves exactly once after assignment", len(child_rows) == 1, child_rows)
    if len(child_rows) == 1:
        check(
            "assignment child remains directly under Switch Container",
            same_identity(parent_value(child_rows[0].get("parent")), container_id),
            {"expected": container_id, "actual": parent_value(child_rows[0].get("parent"))},
        )

    group_rows = read_object(
        object_id=plan.get("reference_id"),
        fields=("id", "type", "path", "parent"),
    )
    check("Switch/State Group resolves exactly once after assignment", len(group_rows) == 1, group_rows)
    if len(group_rows) == 1:
        check(
            "Switch/State Group type remains valid",
            group_rows[0].get("type") == plan.get("group_type"),
            {"expected": plan.get("group_type"), "actual": group_rows[0].get("type")},
        )

    state_rows = read_object(
        object_id=plan.get("state_or_switch_id"),
        fields=("id", "type", "path", "parent"),
    )
    check("State/Switch resolves exactly once after assignment", len(state_rows) == 1, state_rows)
    if len(state_rows) == 1:
        check(
            "State/Switch type remains valid",
            state_rows[0].get("type") == plan.get("state_or_switch_type"),
            {"expected": plan.get("state_or_switch_type"), "actual": state_rows[0].get("type")},
        )
        check(
            "State/Switch remains directly under referenced group",
            same_identity(parent_value(state_rows[0].get("parent")), plan.get("reference_id")),
            {"expected": plan.get("reference_id"), "actual": parent_value(state_rows[0].get("parent"))},
        )
