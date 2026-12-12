"""Console project transitions, CLI effects and observable saved project outcomes."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from .console_project_operations import (
    CLI_PROJECT_FILE_URIS,
    observe_cli_project_outcome,
    AUTHORING_CREATE_URI,
    PROJECT_CREATE_URIS,
    prepare_console_project_creation,
    validate_console_project_creation,
    inspect_created_project,
    prepare_cli_project_effect,
    validate_cli_project_effect,
    inspect_cli_project_effect,
    prepare_console_project_open,
    validate_console_project_open,
)
from .operation_contracts import OperationContractError
from .operation_soundbank import SoundBankContractError
from .operation_verification import VerificationResult


OPEN_URI = 'ak.wwise.console.project.open'
PREPARED_URIS = CLI_PROJECT_FILE_URIS | PROJECT_CREATE_URIS | {OPEN_URI}


def process_plan(common, strategy):
    return {"kind": "console-project-process", **common, "base_result_strategy": strategy}


def prepare(api, call_args, execution_contract, version, preview, verification, metadata):
    try:
        if api in CLI_PROJECT_FILE_URIS:
            effect = prepare_cli_project_effect(api, call_args, execution_contract['io_audit'], version)
            if effect is not None:
                metadata['cli_project_effect'] = effect
                optional_none = effect.get('model_before', {}).get('optional_none_state_materialization')
                if optional_none is not None:
                    from .console_media_ids import none_state_notice
                    preview = replace(preview, envelope=replace(preview.envelope, metadata={
                        **dict(preview.envelope.metadata), 'optional_none_state_materialization': none_state_notice(optional_none)}))
        if api in PROJECT_CREATE_URIS:
            verification = prepare_console_project_creation(call_args, execution_contract['io_audit'], version, uri=api)
        if api == OPEN_URI:
            verification = prepare_console_project_open(call_args, execution_contract['io_audit'], version)
    except SoundBankContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    return preview, verification


def guard(api, call_args, execution_contract, version, prepared):
    try:
        if api in CLI_PROJECT_FILE_URIS:
            validate_cli_project_effect(prepared.get('pre_state', {}).get('cli_project_effect'),
                api, call_args, execution_contract['io_audit'], version)
        if api in PROJECT_CREATE_URIS:
            validate_console_project_creation(prepared.get('verification_plan', {}), call_args, execution_contract['io_audit'], version, uri=api)
        if api == OPEN_URI:
            validate_console_project_open(prepared.get('verification_plan', {}), call_args, execution_contract['io_audit'], version)
    except SoundBankContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc


def verify_open(plan, *, check_result_schema, readbacks) -> tuple[str, str, bool]:
    check_result_schema(plan['uri'], plan['version'])
    readbacks.append({'kind': 'console-open-project-identity', 'project': dict(plan['project']),
        'file_proof': dict(plan['file_proof'])})
    # The Gateway must additionally observe the live path/GUID/name transition.
    business_state_verified = False
    success_status = 'result_schema_checked'
    verification_strength = 'saved_project_input_identity'
    return success_status, verification_strength, business_state_verified


def verify_creation(plan, *, check_result_schema, check, readbacks) -> tuple[str, str, bool]:
    success_status = 'verified'
    business_state_verified = False
    check_result_schema(plan['uri'], plan['version'])
    try:
        observed = inspect_created_project(plan)
    except SoundBankContractError as exc:
        if exc.error_code not in {'MISSING_ARTIFACT', 'MISSING_PATH', 'INVALID_PATH_KIND', 'INVALID_PROJECT_ARTIFACT', 'SYMLINK_NOT_ALLOWED'}:
            raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        check('Requested saved project artifact is present and valid', False,
            {'code': exc.error_code, 'message': str(exc), **exc.details})
    else:
        readbacks.append(observed)
        if plan['uri'] == AUTHORING_CREATE_URI:
            check('Saved project name matches its requested project-file name',
                observed['project']['name'] == Path(plan['path']).stem, observed['project'])
        check('Requested project platforms were saved', observed['platforms_match'], observed['platforms'])
        check('Requested project languages were saved', observed['languages_match'], observed['languages'])
        check('Requested default language was saved', observed['default_language_matches'], observed['default_language'])
        business_state_verified = not observed['unresolved']
        success_status = 'verified' if business_state_verified else 'result_schema_checked'
    verification_strength = 'saved_project_artifact'
    return success_status, verification_strength, business_state_verified


def verify_process(plan, *, pre_state, execution_result, check_result_schema, check, readbacks) -> tuple[str, str, bool]:
    uri, version = plan['uri'], plan['version']
    check_result_schema(uri, version)
    try:
        observed = observe_cli_project_outcome(uri, version, execution_result.get('result'))
    except ValueError as exc:
        # A missing/unknown result is uncertainty, not proof of a failed
        # project effect. The durable execution remains non-retryable.
        raise OperationContractError('UNRECOGNIZED_CLI_PROCESS_OUTCOME', str(exc)) from exc
    readbacks.append(observed)
    check('Console command did not report errors', not observed.get('reported_errors', False), observed)
    business_state_verified = False
    success_status = 'result_schema_checked'
    verification_strength = 'documented_cli_process_outcome'
    effect = pre_state.get('cli_project_effect')
    if effect is not None and not observed.get('reported_errors', False):
        try:
            effect_result = inspect_cli_project_effect(effect)
        except SoundBankContractError as exc:
            if exc.error_code not in {'MISSING_ARTIFACT', 'MISSING_PATH', 'INVALID_PATH_KIND', 'INVALID_PROJECT_ARTIFACT', 'SYMLINK_NOT_ALLOWED'}:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
            check('Requested Console project/file effect is independently observable', False,
                {'code': exc.error_code, 'message': str(exc), **exc.details})
        else:
            readbacks.extend(effect_result['observations'])
            for assertion in effect_result['checks']:
                check(assertion['name'], assertion['passed'], assertion.get('evidence', {}))
            business_state_verified = not effect_result['unresolved']
            success_status = 'verified' if business_state_verified else 'result_schema_checked'
            verification_strength = 'independent_console_project_file_artifact'
    return success_status, verification_strength, business_state_verified


def process_outcome(outcome: VerificationResult) -> VerificationResult:
    if outcome.business_state_verified:
        if any(row.get('verification_scope') == 'saved_project_file_only' for row in outcome.readbacks):
            message = 'The saved project file confirms the requested platform name and base, project identity, and existing platforms and languages.'
        else:
            message = 'The requested Console command effects passed independent verification.'
    elif outcome.ok:
        message = 'The documented Console command outcome passed; file and project effects remain unverified.'
    elif any(row.get('kind') == 'cli-process-outcome' and row.get('reported_errors') is True
             for row in outcome.readbacks):
        message = 'The Console command reported errors; partial effects are possible and execution must not be retried.'
    else:
        message = 'The Console command failed verification; inspect the retained checks and do not retry execution.'
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
        outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified)


def authoring_creation_outcome(outcome: VerificationResult) -> VerificationResult:
    message = ("The saved project artifact does not match the requested creation; do not replay the executed call."
        if outcome.status == "verification_failed" else
        "The saved project artifact matches the requested observable creation fields."
        if outcome.business_state_verified else
        "The saved project was observed; explicit-empty collection effects remain unresolved. Do not replay the executed call.")
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
        outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified)
