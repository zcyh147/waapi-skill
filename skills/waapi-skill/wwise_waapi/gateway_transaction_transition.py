"""Post-execution project guards and transition verification."""

from __future__ import annotations

from typing import Any, Mapping

from .console_project_operations import CLI_PROJECT_FILE_URIS
from .draft_authorization import transaction_capability
from .execution_contracts import (
    CONTEXT_RUNTIME_ONLY_POST_EXECUTION_URIS,
    POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY,
    POST_EXECUTION_PROJECT_GUARD_POLICIES,
    POST_EXECUTION_PROJECT_GUARD_REVALIDATE,
    PROJECT_GUARD_INVARIANT,
)
from .gateway_errors import GatewayInputError, require_mapping
from .gateway_identity import _canonical_guid
from .gateway_response import dispatch_call_summary
from .operation_registry import VerificationResult


def transaction_post_execution_project_guard_policy(
    request: Mapping[str, Any],
    prepared: Mapping[str, Any],
    *,
    version: str,
) -> str:
    """Read the post-execution project policy sealed into the preview."""

    if request.get("operation") != "waapi.call":
        return POST_EXECUTION_PROJECT_GUARD_REVALIDATE
    arguments = require_mapping(request.get("arguments"), "waapi.call arguments")
    api = arguments.get("api")
    if not isinstance(api, str):
        raise GatewayInputError("waapi.call preview lacks an API URI")
    prepared_request = require_mapping(prepared.get("request"), "prepared request")
    if prepared_request != request:
        raise GatewayInputError(
            "Prepared request does not match the immutable transaction request"
        )
    dispatch_payload = require_mapping(prepared.get("dispatch"), "prepared dispatch")
    pre_state = require_mapping(prepared.get("pre_state"), "prepared pre-state")
    expected_args = dict(require_mapping(arguments.get("args", {}), "waapi.call args"))
    if api == "ak.wwise.core.blendContainer.addAssignment" and "blend_assignment" in pre_state:
        from wwise_waapi.blend_assignment import materialize_index
        plan = require_mapping(pre_state["blend_assignment"], "sealed Blend assignment plan")
        before = require_mapping(plan.get("before"), "sealed Blend assignment before state")
        assignments = before.get("assignments")
        if not isinstance(assignments, list):
            raise GatewayInputError("Blend index materialization requires its sealed assignment snapshot")
        expected_args = materialize_index(expected_args, len(assignments))
    expected_dispatch = {
        "uri": api,
        "args": expected_args,
        "options": dict(require_mapping(arguments.get("options", {}), "waapi.call options")),
    }
    if dispatch_payload != expected_dispatch:
        raise GatewayInputError(
            "Prepared dispatch does not match the immutable transaction request"
        )
    sealed_contract = require_mapping(
        pre_state.get("execution_contract"),
        "prepared execution contract",
    )
    if sealed_contract.get("version") != version or sealed_contract.get("uri") != api:
        raise GatewayInputError(
            "Prepared execution contract does not match the immutable versioned request"
        )
    policy = sealed_contract.get("post_execution_project_guard_policy")
    if not isinstance(policy, str) or policy not in POST_EXECUTION_PROJECT_GUARD_POLICIES:
        raise GatewayInputError(
            f"Execution contract for {api!r} has unsupported "
            f"post_execution_project_guard_policy {policy!r}"
        )
    current_contract = transaction_capability(version, api).execution_contract
    current_policy = current_contract.get("post_execution_project_guard_policy")
    if not isinstance(current_policy, str) or current_policy not in POST_EXECUTION_PROJECT_GUARD_POLICIES:
        raise GatewayInputError(
            f"Packaged execution contract for {api!r} lacks an explicit supported "
            "post-execution project-guard policy"
        )
    if policy != current_policy:
        raise GatewayInputError(
            f"Prepared execution contract for {api!r} no longer matches the packaged "
            "post-execution project-guard policy"
        )
    if (
        policy == POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY
        and (
            api not in CONTEXT_RUNTIME_ONLY_POST_EXECUTION_URIS
            or sealed_contract.get("route") != "isolated_transaction"
            or sealed_contract.get("project_guard_mode") != PROJECT_GUARD_INVARIANT
            or sealed_contract.get("verification_strategy") != "result_schema"
            or current_contract.get("route") != "isolated_transaction"
            or current_contract.get("project_guard_mode") != PROJECT_GUARD_INVARIANT
            or current_contract.get("verification_strategy") != "result_schema"
            or require_mapping(
                prepared.get("verification_plan"),
                "prepared verification plan",
            )
            != ({
                "kind": "console-project-process",
                "uri": api,
                "version": version,
                "base_result_strategy": "result_schema",
            } if api in CLI_PROJECT_FILE_URIS else {
                "kind": "result-schema",
                "uri": api,
                "version": version,
                "strategy": "result_schema",
            })
        )
    ):
        raise GatewayInputError(
            "The context/runtime-only post-execution policy requires the sealed "
            "reviewed explicit-project Wwise CLI isolated/result-schema contract"
        )
    return policy


def strengthen_project_transition_verification(
    verification: VerificationResult,
    *,
    guard_validation: Mapping[str, Any],
    project_call: Mapping[str, Any],
    project_creation: bool = False,
    project_opening: bool = False,
) -> VerificationResult:
    """Combine the transition with any independently observed creation effect."""

    if not verification.ok:
        return verification
    transition = guard_validation.get("project_transition")
    if not isinstance(transition, Mapping) or transition.get("matched") is not True:
        raise GatewayInputError(
            "Project transition verification requires one matched structured postcondition"
        )
    assertion = {
        "name": "live project matches the immutable transition postcondition",
        "passed": True,
        "evidence": dict(transition),
    }
    readback = {
        "kind": "project-transition-observation",
        "call": dispatch_call_summary(project_call),
        "project": transition.get("actual"),
    }
    assertions = [*verification.assertions, assertion]
    business_verified = True
    if project_creation or project_opening:
        artifacts = [row for row in verification.readbacks
            if row.get('kind') in {'console-created-project-artifact', 'authoring-created-project-artifact', 'console-open-project-identity'}]
        if len(artifacts) != 1:
            raise GatewayInputError('Project transition requires its independent saved identity observation')
        saved = artifacts[0]['project']
        actual = transition.get('actual', {})
        identity_matches = (_canonical_guid(saved.get('id')) and _canonical_guid(actual.get('id'))
            and saved['id'].upper() == actual['id'].upper()
            and saved.get('name') == actual.get('name'))
        assertions.append({'name': 'Saved project identity matches the observed open project',
            'passed': identity_matches, 'evidence': {'saved': saved, 'live': actual}})
        business_verified = identity_matches and (project_opening or verification.business_state_verified)
    passed = all(row.get('passed') is True for row in assertions)
    return VerificationResult(
        operation=verification.operation,
        status=('verification_failed' if not passed else 'verified' if business_verified else 'result_schema_checked'),
        assertions=tuple(assertions),
        readbacks=(*verification.readbacks, readback),
        message=('The returned WAAPI payload and live project transition postcondition both passed.' if not (project_creation or project_opening) else
            'Saved artifact identity does not match the observed project.' if not passed else
            'The returned WAAPI payload and requested project transition/effect checks passed.' if business_verified else
            'The project transition passed; requested artifact semantics remain explicitly unresolved.'),
        verification_strength=f"{verification.verification_strength}+project_transition_readback",
        business_state_verified=business_verified,
    )
