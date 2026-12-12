"""Owned Authoring widget, model and window observations around a sealed call."""

from __future__ import annotations

from .authoring_model_business import (
    MODEL_READ_URI,
    state_query_from_assignments,
    canonical_state_result,
)
from .authoring_wafm import select_registered_template
from .builders.common import SemanticValidationError
from .builders.schema import validate_semantic_result
from .canonical import canonical_sha256
from .operation_contracts import OperationContractError


def prepare(*, api, request, arguments, call_args, metadata, read):
    verification = {"kind": "authoring-model-state", "uri": api, "version": request.version,
        "binding": dict(arguments["model_binding"]), "native_args": dict(call_args)}
    if api == 'ak.wwise.ui.model.setState':
        query = state_query_from_assignments(call_args)
        try:
            metadata['model_state_before'] = canonical_state_result(read(MODEL_READ_URI, query, {}), query)
        except ValueError as exc:
            raise OperationContractError('INVALID_MODEL_STATE_OBSERVATION', str(exc)) from exc
    return verification


def guard(*, prepared, call_args, read_call):
    query = state_query_from_assignments(call_args)
    observed = canonical_state_result(read_call(MODEL_READ_URI, query, {}), query)
    if canonical_sha256(observed) != canonical_sha256(prepared.get('pre_state', {}).get('model_state_before')):
        raise OperationContractError('STALE_MODEL_STATE', 'Widget state changed after Preview; inspect and preview again')


def verify(plan, *, execution_result, check, read_call, readbacks) -> tuple[str, str, bool]:
    uri, version = plan['uri'], plan['version']
    try:
        validation = validate_semantic_result(uri, execution_result.get('result'), version=version, authoring_ui_profile=True)
    except SemanticValidationError as exc:
        check('Authoring operation returned its exact reflected result', False, exc.as_dict())
    else:
        check('Authoring operation returned its exact reflected result', True, validation.as_dict())
    business_state_verified = False
    success_status = 'result_schema_checked'
    verification_strength = 'native_result_only_observable_effect_unfinished'
    if uri in {MODEL_READ_URI, 'ak.wwise.ui.model.setState'}:
        native = plan['native_args']
        query = native if uri == MODEL_READ_URI else state_query_from_assignments(native)
        observed_raw = execution_result.get('result') if uri == MODEL_READ_URI else read_call(MODEL_READ_URI, query, {})
        observed = canonical_state_result(observed_raw, query)
        readbacks.append({'uri': MODEL_READ_URI, 'args': query, 'options': {}, 'result': observed_raw})
        if uri != MODEL_READ_URI:
            expected = {row['widgetID']: {item['attribute']: item['value'] for item in row['state']} for row in native['state']}
            check('Independently read widget state matches the selected assignments', canonical_sha256(observed) == canonical_sha256(expected), {'expected': expected, 'observed': observed})
        business_state_verified = True
        success_status = 'verified'
        verification_strength = 'independent_widget_state_observation'
    if uri == 'ak.wwise.ui.model.createHandle':
        value = execution_result.get('result', {}).get('handleID')
        import re
        valid_id = isinstance(value, str) and bool(re.fullmatch(r'\{[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}\}', value))
        check('Frontend creation returned an owned native identity', valid_id, {'handleID': value})
        if valid_id:
            widgets = select_registered_template(plan['binding']['resources']['template'], plan['binding']['plan'].get('template_key'))[0]['widgets']
            query = {'handleID': value, 'state': [{'widgetID': row['key'], 'state': []} for row in widgets]}
            observed_raw = read_call(MODEL_READ_URI, query, {})
            canonical_state_result(observed_raw, query)
            readbacks.append({'uri': MODEL_READ_URI, 'args': query, 'options': {}, 'result': observed_raw})
    if uri == 'ak.wwise.ui.model.registerWafm':
        check('Authoring accepted the owned template registration', execution_result.get('result', {}).get('success') is True, execution_result.get('result'))
    if uri == 'ak.wwise.ui.window.create':
        import re
        value = execution_result.get('result', {}).get('windowID')
        check('Window creation returned an owned native identity', isinstance(value, str) and bool(re.fullmatch(r'\{[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}\}', value)), {'windowID': value})
    return success_status, verification_strength, business_state_verified
