"""Provider profile protection and object-bound source control file checks."""

from __future__ import annotations

from typing import Any, Mapping

from .operation_contracts import OperationContractError


def _check_profile(arguments):
    from .source_control_profiles import check_profile
    try:
        check_profile(arguments["provider_profile_binding"])
    except ValueError as exc:
        raise OperationContractError("SOURCE_CONTROL_PROFILE_PROOF_REQUIRED", str(exc)) from exc


def prepare_provider(*, api, request, arguments, metadata):
    _check_profile(arguments)
    metadata["provider_profile_binding"] = dict(arguments["provider_profile_binding"])
    verification = {"kind": "source-control-provider-protected", "uri": api, "version": request.version}
    return verification


def guard_provider(*, arguments, prepared):
    _check_profile(arguments)
    if arguments["provider_profile_binding"] != prepared.get("pre_state", {}).get("provider_profile_binding"):
        raise OperationContractError("SOURCE_CONTROL_PROFILE_PROOF_REQUIRED", "Provider profile recipe changed after Preview")


def verify_provider(*, execution_result, check) -> tuple[str, str, bool]:
    success_status = "result_schema_checked"
    verification_strength = "protected_result_schema_only"
    business_state_verified = False
    protected = execution_result.get("result")
    check("protected provider result was validated before publication",
          isinstance(protected, Mapping) and protected.get("protected_native_result") is True
          and protected.get("native_result_schema_valid") is True,
          {"provider_identity_verified": False, "provider_effects_verified": False, "native_text_disclosed": False})
    return success_status, verification_strength, business_state_verified


def prepare_files(*, api, arguments, metadata, read):
    from .source_control_object_files import observe_object_file_binding
    try:
        observed = observe_object_file_binding(api, arguments["source_control_binding"], read=read)
        if observed != arguments["source_control_binding"]:
            raise ValueError("The selected object identity or file accessor changed before Preview")
    except ValueError as exc:
        raise OperationContractError("SOURCE_CONTROL_OBJECT_FILE_BINDING_CHANGED", str(exc)) from exc
    metadata["source_control_binding"] = observed
    from .source_control_object_files import observe_bound_file_state
    try:
        metadata["source_control_file_state"] = observe_bound_file_state(api, observed)
    except ValueError as exc:
        raise OperationContractError("SOURCE_CONTROL_OBJECT_FILE_BINDING_CHANGED", str(exc)) from exc


def guard_files(*, api, arguments, prepared, read_call, readbacks, assertions):
    from .source_control_object_files import observe_object_file_binding
    def object_file_read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
        result = read_call(uri, args, options)
        readbacks.append({"role": "source-control-object-files", "uri": uri,
                          "args": dict(args), "options": dict(options), "result": dict(result)})
        return result
    try:
        observed = observe_object_file_binding(api, arguments["source_control_binding"], read=object_file_read)
    except ValueError as exc:
        observed = {"error": str(exc)}
    from .source_control_object_files import observe_bound_file_state
    try:
        file_state = observe_bound_file_state(api, arguments["source_control_binding"])
    except ValueError as exc:
        file_state = {"error": str(exc)}
    binding_unchanged = (observed == prepared.get("pre_state", {}).get("source_control_binding") == arguments["source_control_binding"]
                         and file_state == prepared.get("pre_state", {}).get("source_control_file_state"))
    assertions.append({"name": "source-control object identities and exact file accessors unchanged",
        "passed": binding_unchanged, "evidence": {"expected": arguments["source_control_binding"], "actual": observed,
            "expected_file_state": prepared.get("pre_state", {}).get("source_control_file_state"), "actual_file_state": file_state}})
    return binding_unchanged
