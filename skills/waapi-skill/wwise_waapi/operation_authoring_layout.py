"""Authoring layout and view identity, mutation preconditions and state observations."""

from __future__ import annotations

import time
from typing import Any, Mapping

from .authoring_layout import validate_layout_read_result
from .authoring_layout_business import (
    LAYOUT_MUTATION_URIS,
    LAYOUT_SET_URI,
    LAYOUT_REMOVE_URI,
    LAYOUT_GET_OR_CREATE_URI,
    LAYOUT_CLOSE_URI,
    LAYOUT_UNDOCK_URI,
    LAYOUT_DOCK_URI,
    LAYOUT_SPLITTER_URI,
    LAYOUT_RESET_URI,
    reset_selection_observation,
    blueprint_view_catalog,
    layout_view_identities,
    splitter_state_observation,
    splitter_element_context,
    docking_topology_proof,
    layout_subtree_ids,
    dock_state_observation,
    layout_element_observation,
    require_layout_rectangle,
    docking_side_matches,
    validate_layout_view_binding,
    layout_live_binding_validator,
    require_layout_absence,
    require_temporary_layout,
    view_creation_observation,
    canonical_view_instances,
)
from .builders.common import SemanticEnvelope, SemanticPreview, SemanticValidationError
from .builders.schema import validate_semantic_result
from .canonical import canonical_sha256
from .layout_blueprint import declared_layout_matches, declared_layout_mismatches
from .operation_contracts import OperationContractError
from .operation_object_reads import _PLUGIN_GUID
from .operation_readbacks import same_identity as _same_identity
from .operation_verification import VerificationResult


def prepare(*, api, request, arguments, call_args, call_options, preview, metadata, read):
    try:
        validate_layout = layout_live_binding_validator(read=read)
        validate_layout(arguments['layout_binding'])
    except ValueError as exc:
        raise OperationContractError('STALE_LAYOUT_IDENTITY', str(exc)) from exc
    current = read('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
    if not isinstance(current.get('name'), str):
        raise OperationContractError('INVALID_READBACK', 'Current layout name was omitted; cannot prepare layout switching')
    metadata['layout_original_current'] = dict(current)
    verification = {'kind': 'authoring-layout-state', 'uri': api, 'version': request.version,
        'expected_name': call_args.get('name', arguments['layout_binding']['layout_name'])}
    if api == LAYOUT_RESET_URI:
        try:
            metadata['layout_reset_catalog'] = reset_selection_observation(
                arguments['layout_binding'], read=read, validate=validate_layout)
        except ValueError as exc:
            raise OperationContractError('STALE_LAYOUT_RESET_SELECTION', str(exc)) from exc
        verification.update(kind='authoring-layout-reset-observation',
            selected_names=list(dict.fromkeys(call_args.get('layouts', []))),
            reset_scope=arguments['layout_binding']['reset_request']['scope'],
            effect_boundary='Native defaults and omission/empty selection scope are not certified; #188 remains open')
        preview = SemanticPreview(envelope=SemanticEnvelope(uri=api, args=call_args, options=call_options,
            metadata={**dict(preview.envelope.metadata), 'reset_selection_scope': verification['reset_scope'],
                'effect_boundary': verification['effect_boundary']}), source_note_family='authoring-layout-reset',
            version=request.version, requires_destructive_gate=True, raw_dispatch_allowed=False)
    elif api == LAYOUT_SET_URI:
        try:
            metadata['layout_target_absence'] = require_layout_absence(call_args['name'], read=read)
        except ValueError as exc:
            raise OperationContractError('LAYOUT_REGISTRATION_COLLISION', str(exc)) from exc
        try:
            metadata['layout_blueprint_view_catalog'] = blueprint_view_catalog(arguments['layout_binding'], read=read)
        except ValueError as exc:
            raise OperationContractError('INVALID_LAYOUT_BLUEPRINT_VIEW_TYPE', str(exc)) from exc
        verification['expected_layout'] = dict(call_args['layout'])
    elif api == LAYOUT_REMOVE_URI:
        try:
            metadata['layout_factory_names'] = dict(require_temporary_layout(call_args['name'], read=read))
        except ValueError as exc:
            raise OperationContractError('FACTORY_LAYOUT_REMOVAL_FORBIDDEN', str(exc)) from exc
    elif api == LAYOUT_GET_OR_CREATE_URI:
        binding = arguments['layout_binding']
        try:
            if current['name'] != binding['layout_name']:
                raise ValueError('View creation requires its discovered layout to be current; switch and inspect again')
            observed = view_creation_observation(binding, read=read)
        except ValueError as exc:
            raise OperationContractError('INVALID_LAYOUT_VIEW_SCOPE', str(exc)) from exc
        metadata['layout_view_prestate'] = observed
        verification.update(expected_name=binding['layout_name'], view_type=call_args['name'],
            coordinates={field: call_args[field] for field in ('posX', 'posY') if field in call_args},
            existing_view_ids=[row['viewID'] for row in observed['instances'] if row['viewName'] == call_args['name']])
    elif api == LAYOUT_SPLITTER_URI:
        binding = arguments['layout_binding']
        try:
            if current['name'] != binding['layout_name']:
                raise ValueError('Splitter movement requires its discovered layout to be current')
            observed = splitter_state_observation(binding, read=read)
        except ValueError as exc:
            raise OperationContractError('INVALID_LAYOUT_SPLITTER_SCOPE', str(exc)) from exc
        metadata['layout_splitter_prestate'] = observed
        verification.update(splitter_id=call_args['id'], axis=observed['axis'], parent_id=observed['parent_id'],
            rectangle_before=observed['rectangle'], pixel_delta=call_args['delta'],
            preserved_view_identities=layout_view_identities(observed['instances']))
    elif api in {LAYOUT_CLOSE_URI, LAYOUT_UNDOCK_URI, LAYOUT_DOCK_URI}:
        binding = arguments['layout_binding']
        if current['name'] != binding['layout_name']:
            raise OperationContractError('INVALID_LAYOUT_VIEW_SCOPE', 'Changing a view requires its discovered layout to be current')
        try:
            observed_view = validate_layout_view_binding(binding, read=read)
        except ValueError as exc:
            raise OperationContractError('STALE_LAYOUT_IDENTITY', str(exc)) from exc
        verification.update(expected_name=binding['layout_name'], view_id=call_args['viewID'])
        if api == LAYOUT_DOCK_URI:
            try:
                dock_state = dock_state_observation(binding, read=read)
            except ValueError as exc:
                raise OperationContractError('INVALID_LAYOUT_DOCK_TARGET', str(exc)) from exc
            metadata['layout_dock_prestate'] = dock_state
            verification.update(view_type=observed_view['viewName'], target_id=call_args['targetID'],
                target_kind=dock_state['target']['kind'], dock_side=call_args['side'],
                target_previous_ids=layout_subtree_ids(dock_state['target']['observation']),
                preserved_view_identities=layout_view_identities(dock_state['instances']))
        if api == LAYOUT_UNDOCK_URI:
            verification.update(view_type=observed_view['viewName'],
                coordinates={field: call_args[field] for field in ('posX', 'posY') if field in call_args})
    return preview, verification


def guard(*, api, arguments, prepared, call_args, read_call, readbacks):
    def layout_guard_read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
        result = read_call(uri, args, options)
        readbacks.append({'uri': uri, 'args': dict(args), 'options': dict(options), 'result': dict(result)})
        return result
    try:
        validate_layout = layout_live_binding_validator(read=layout_guard_read)
        validate_layout(arguments['layout_binding'])
        current = layout_guard_read('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
        validate_layout_read_result('current', current)
        pre_state = prepared.get('pre_state')
        if not isinstance(pre_state, Mapping) or current != pre_state.get('layout_original_current'):
            raise ValueError('Current layout changed since preview; inspect and preview again')
        if api == LAYOUT_RESET_URI:
            catalog = reset_selection_observation(arguments['layout_binding'],
                read=layout_guard_read, validate=validate_layout)
            if catalog != pre_state.get('layout_reset_catalog'):
                raise ValueError('Live layout catalog changed after reset Preview')
        elif api == LAYOUT_SET_URI:
            absence = require_layout_absence(call_args['name'], read=read_call)
            readbacks.append(absence)
            if blueprint_view_catalog(arguments['layout_binding'], read=layout_guard_read) != pre_state.get('layout_blueprint_view_catalog'):
                raise ValueError('Nested blueprint live view catalog changed after preview')
        elif api == LAYOUT_REMOVE_URI:
            require_temporary_layout(call_args['name'], read=layout_guard_read)
        elif api == LAYOUT_GET_OR_CREATE_URI:
            if current.get('name') != arguments['layout_binding']['layout_name']:
                raise ValueError('The layout for view creation is no longer current')
            if view_creation_observation(arguments['layout_binding'], read=layout_guard_read) != pre_state.get('layout_view_prestate'):
                raise ValueError('View catalog or instances changed after preview; inspect and preview again')
        elif api == LAYOUT_SPLITTER_URI:
            if current.get('name') != arguments['layout_binding']['layout_name']:
                raise ValueError('The layout for splitter movement is no longer current')
            if splitter_state_observation(arguments['layout_binding'], read=layout_guard_read) != pre_state.get('layout_splitter_prestate'):
                raise ValueError('Splitter identity, axis or rectangle changed after preview')
        elif api in {LAYOUT_CLOSE_URI, LAYOUT_UNDOCK_URI, LAYOUT_DOCK_URI}:
            if current.get('name') != arguments['layout_binding']['layout_name']:
                raise ValueError('The layout for the view mutation is no longer current')
            validate_layout_view_binding(arguments['layout_binding'], read=layout_guard_read)
            if api == LAYOUT_DOCK_URI and dock_state_observation(arguments['layout_binding'], read=layout_guard_read) != pre_state.get('layout_dock_prestate'):
                raise ValueError('Dock target, view or rectangles changed after preview')
    except ValueError as exc:
        raise OperationContractError('STALE_LAYOUT_IDENTITY', str(exc)) from exc


def verify_reset(plan, *, execution_result, check, read_call, readbacks) -> tuple[str, str, bool]:
    try:
        validation = validate_semantic_result(str(plan['uri']), execution_result.get('result'),
            version=str(plan['version']), authoring_ui_profile=True)
    except SemanticValidationError as exc:
        check('Layout reset returned its exact Authoring result contract', False, exc.as_dict())
    else:
        check('Layout reset returned its exact Authoring result contract', True, validation.as_dict())
    for subject, read_uri, read_args in [
            ('names', 'ak.wwise.ui.layout.getLayoutNames', {}),
            ('current', 'ak.wwise.ui.layout.getCurrentLayoutName', {}),
            *[('contents', 'ak.wwise.ui.layout.getLayout', {'name': name}) for name in plan['selected_names']]]:
        observed = read_call(read_uri, read_args, {})
        readbacks.append({'uri': read_uri, 'args': read_args, 'options': {}, 'result': observed})
        try:
            validate_layout_read_result(subject, observed)
            complete = (isinstance(observed.get('layouts'), list) if subject == 'names' else
                isinstance(observed.get('name'), str) if subject == 'current' else
                isinstance(observed.get('Layout'), Mapping))
            check('Post-reset ' + subject + ' observation is present', complete, {'uri': read_uri, 'args': read_args, 'result': observed})
        except ValueError as exc:
            check('Post-reset ' + subject + ' observation is valid', False, {'error': str(exc), 'result': observed})
    success_status = 'result_schema_checked'
    verification_strength = 'result_schema_only'
    business_state_verified = False
    return success_status, verification_strength, business_state_verified


def verify(plan, *, execution_result, check, read_call, readbacks) -> None:
    uri, version = plan.get('uri'), plan.get('version')
    if uri not in LAYOUT_MUTATION_URIS or not isinstance(version, str):
        raise OperationContractError('INVALID_PREVIEW', 'Layout verifier lacks its exact versioned operation')
    try:
        validation = validate_semantic_result(uri, execution_result.get('result'), version=version, authoring_ui_profile=True)
    except SemanticValidationError as exc:
        check('Layout mutation returned its exact result contract', False, exc.as_dict())
    else:
        check('Layout mutation returned its exact result contract', True, validation.as_dict())
    if uri == LAYOUT_SET_URI:
        registered = read_call('ak.wwise.ui.layout.getLayout', {'name': plan['expected_name']}, {})
        validate_layout_read_result('contents', registered)
        readbacks.append({'uri': 'ak.wwise.ui.layout.getLayout', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': registered})
        expected_layout = plan.get('expected_layout')
        check('Registered layout retains its declared name', isinstance(expected_layout, Mapping)
            and registered.get('Layout', {}).get('Name') == expected_layout.get('Layout', {}).get('Name'),
            {'expected_name': expected_layout.get('Layout', {}).get('Name') if isinstance(expected_layout, Mapping) else None,
             'actual_name': registered.get('Layout', {}).get('Name')})
        if isinstance(expected_layout, Mapping) and set(expected_layout.get('Layout', {})) - {'Name'}:
            check('Registered layout retains every declared nested field and child order',
                declared_layout_matches(expected_layout, registered),
                {'mismatches': declared_layout_mismatches(expected_layout, registered),
                 'expected_layout_sha256': canonical_sha256(expected_layout),
                 'observed_layout_sha256': canonical_sha256(registered),
                 'comparison': 'all declared fields and exact child order; native default fields may be additional'})
    elif uri == LAYOUT_REMOVE_URI:
        try:
            absent = require_layout_absence(plan['expected_name'], read=read_call)
        except ValueError as exc:
            check('Temporary layout is absent after unregister', False, {'reason': str(exc)})
        else:
            readbacks.append(absent)
            check('Temporary layout is absent after unregister', True, absent)
    elif uri == LAYOUT_SPLITTER_URI:
        current = read_call('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
        validate_layout_read_result('current', current)
        readbacks.append({'uri': 'ak.wwise.ui.layout.getCurrentLayoutName', 'args': {}, 'options': {}, 'result': current})
        scoped = current.get('name') == plan['expected_name']
        check('Splitter movement remains in the reviewed current layout', scoped, current)
        if scoped:
            instances_raw = read_call('ak.wwise.ui.layout.getViewInstances', {'name': plan['expected_name']}, {})
            readbacks.append({'uri': 'ak.wwise.ui.layout.getViewInstances', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': instances_raw})
            view_identities = layout_view_identities(canonical_view_instances(instances_raw))
            check('Splitter movement preserves every existing view identity and type',
                view_identities == plan['preserved_view_identities'],
                {'before': plan['preserved_view_identities'], 'after': view_identities})
            layout = read_call('ak.wwise.ui.layout.getLayout', {'name': plan['expected_name']}, {})
            readbacks.append({'uri': 'ak.wwise.ui.layout.getLayout', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': layout})
            try:
                observed = splitter_element_context(layout, plan['splitter_id'])
                same_axis = observed['axis'] == plan['axis'] and observed['parent_id'] == plan['parent_id']
                check('The exact splitter retains its reviewed parent and axis', same_axis, observed)
                raw = read_call('ak.wwise.ui.layout.getElementRectangle', {'id': plan['splitter_id']}, {})
                readbacks.append({'uri': 'ak.wwise.ui.layout.getElementRectangle', 'args': {'id': plan['splitter_id']}, 'options': {}, 'result': raw})
                rectangle = require_layout_rectangle(raw)
                before = require_layout_rectangle(plan['rectangle_before'])
                movement_edges = ('left', 'right') if plan['axis'] == 'x' else ('top', 'bottom')
                expected = {edge: value + (plan['pixel_delta'] if edge in movement_edges else 0)
                            for edge, value in before.items()}
                check('Splitter moves by the exact signed pixel displacement without resizing or perpendicular drift',
                    same_axis and rectangle == expected,
                    {'axis': plan['axis'], 'pixel_delta': plan['pixel_delta'], 'before': before,
                     'expected': expected, 'actual': rectangle, 'automatic_replay': False})
            except ValueError as exc:
                check('Exact splitter displacement is independently observed', False, {'reason': str(exc)})
    elif uri == LAYOUT_DOCK_URI:
        current = read_call('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
        validate_layout_read_result('current', current)
        observed = read_call('ak.wwise.ui.layout.getViewInstances', {'name': plan['expected_name']}, {})
        instances = canonical_view_instances(observed)
        readbacks.extend([
            {'uri': 'ak.wwise.ui.layout.getCurrentLayoutName', 'args': {}, 'options': {}, 'result': current},
            {'uri': 'ak.wwise.ui.layout.getViewInstances', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': observed}])
        matches = [row for row in instances if _same_identity(row['viewID'], plan['view_id'])]
        scoped = current.get('name') == plan['expected_name']
        docked = len(matches) == 1 and matches[0]['viewName'] == plan['view_type'] and matches[0].get('viewIsDocked') is True
        check('Docked view remains in the reviewed current layout', scoped, current)
        view_identities = layout_view_identities(instances)
        check('Docking preserves every existing view identity and type',
            view_identities == plan['preserved_view_identities'],
            {'before': plan['preserved_view_identities'], 'after': view_identities})
        check('The exact discovered view is independently observed docked', docked, {'view_id': plan['view_id'], 'actual': matches})
        if scoped and docked:
            layout = read_call('ak.wwise.ui.layout.getLayout', {'name': plan['expected_name']}, {})
            readbacks.append({'uri': 'ak.wwise.ui.layout.getLayout', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': layout})
            try:
                target = layout_element_observation(layout, plan['target_id'])
                if target['kind'] != plan['target_kind']:
                    raise ValueError('The exact dock target changed its kind')
                topology = docking_topology_proof(layout, view_id=plan['view_id'], target_id=plan['target_id'],
                    side=plan['dock_side'], previous_target_ids=plan['target_previous_ids'])
                rectangles = {}
                for role, identity in (('view', plan['view_id']), ('target', plan['target_id']), ('peer', topology['peer_id'])):
                    raw = read_call('ak.wwise.ui.layout.getElementRectangle', {'id': identity}, {})
                    readbacks.append({'uri': 'ak.wwise.ui.layout.getElementRectangle', 'args': {'id': identity}, 'options': {}, 'result': raw})
                    rectangles[role] = require_layout_rectangle(raw)
                side_matches = docking_side_matches(rectangles['view'], rectangles['peer'], plan['dock_side'])
                if topology['relationship'] == 'container_boundary':
                    view_rect, target_rect = rectangles['view'], rectangles['target']
                    side_matches = side_matches and (target_rect['left'] <= view_rect['left'] < view_rect['right'] <= target_rect['right']
                        and target_rect['top'] <= view_rect['top'] < view_rect['bottom'] <= target_rect['bottom'])
                check('Docking matches the exact requested target and side', side_matches,
                    {'target_id': plan['target_id'], 'side': plan['dock_side'], 'rectangles': rectangles, 'topology': topology,
                     'unresolved_boundary': None if side_matches else 'requested side not proven; overlapping container topology requires native characterization'})
            except ValueError as exc:
                check('Docking matches the exact requested target and side', False, {'reason': str(exc)})
    elif uri == LAYOUT_UNDOCK_URI:
        observed = read_call('ak.wwise.ui.layout.getViewInstances', {'name': plan['expected_name']}, {})
        instances = canonical_view_instances(observed)
        readbacks.append({'uri': 'ak.wwise.ui.layout.getViewInstances', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': observed})
        matches = [row for row in instances if _same_identity(row['viewID'], plan['view_id'])]
        floating = len(matches) == 1 and matches[0]['viewName'] == plan['view_type'] and matches[0].get('viewIsDocked') is False
        check('The discovered view is independently observed floating', floating, {'view_id': plan['view_id'], 'actual': matches})
        if floating and plan.get('coordinates'):
            current = read_call('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
            validate_layout_read_result('current', current)
            readbacks.append({'uri': 'ak.wwise.ui.layout.getCurrentLayoutName', 'args': {}, 'options': {}, 'result': current})
            in_scope = current.get('name') == plan['expected_name']
            check('Floating placement remains in the reviewed current layout', in_scope, current)
            if in_scope:
                rectangle = read_call('ak.wwise.ui.layout.getElementRectangle', {'id': plan['view_id']}, {})
                validate_layout_read_result('rectangle', rectangle)
                readbacks.append({'uri': 'ak.wwise.ui.layout.getElementRectangle', 'args': {'id': plan['view_id']}, 'options': {}, 'result': rectangle})
                for native, edge in (('posX', 'left'), ('posY', 'top')):
                    if native in plan['coordinates']:
                        check('Floating view ' + edge + ' matches its declared position', rectangle.get(edge) == plan['coordinates'][native],
                            {'expected': plan['coordinates'][native], 'actual': rectangle.get(edge)})
    elif uri == LAYOUT_CLOSE_URI:
        observed, pending = {}, True
        for poll in range(16):
            observed = read_call('ak.wwise.ui.layout.getViewInstances', {'name': plan['expected_name']}, {})
            instances = canonical_view_instances(observed)
            pending = any(_same_identity(row['viewID'], plan['view_id']) for row in instances)
            readbacks.append({'uri': 'ak.wwise.ui.layout.getViewInstances', 'poll': poll + 1,
                'result_sha256': canonical_sha256(observed), 'view_present': pending})
            if not pending:
                break
            if poll < 15:
                time.sleep(0.2)
        readbacks.append({'uri': 'ak.wwise.ui.layout.getViewInstances', 'args': {'name': plan['expected_name']},
            'options': {}, 'result': observed})
        check('Closed view disappears from independently read layout instances', not pending,
            {'view_id': plan['view_id'], 'pending_async_close': pending, 'polls': poll + 1})
    elif uri == LAYOUT_GET_OR_CREATE_URI:
        result = execution_result.get('result')
        view_id = result.get('id') if isinstance(result, Mapping) else None
        valid_id = isinstance(view_id, str) and _PLUGIN_GUID.fullmatch(view_id) is not None
        check('View result includes its exact native GUID', valid_id, {'id': view_id})
        if valid_id:
            current = read_call('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
            validate_layout_read_result('current', current)
            current_scope_matches = current.get('name') == plan['expected_name']
            readbacks.append({'uri': 'ak.wwise.ui.layout.getCurrentLayoutName', 'args': {}, 'options': {}, 'result': current})
            check('Created or reused view remains in the reviewed current layout', current_scope_matches,
                {'expected': plan['expected_name'], 'actual': current.get('name')})
            observed = read_call('ak.wwise.ui.layout.getViewInstances', {'name': plan['expected_name']}, {})
            instances = canonical_view_instances(observed)
            readbacks.append({'uri': 'ak.wwise.ui.layout.getViewInstances', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': observed})
            matches = [row for row in instances if _same_identity(row['viewID'], view_id)]
            check('Returned view exists with the requested live type', len(matches) == 1 and matches[0]['viewName'] == plan['view_type'],
                {'expected_type': plan['view_type'], 'id': view_id, 'actual': matches})
            existing = plan.get('existing_view_ids', [])
            if existing:
                check('Existing view is reused', any(_same_identity(item, view_id) for item in existing),
                    {'existing_ids': existing, 'returned_id': view_id})
            elif plan.get('coordinates') and current_scope_matches:
                rectangle = read_call('ak.wwise.ui.layout.getElementRectangle', {'id': view_id}, {})
                validate_layout_read_result('rectangle', rectangle)
                readbacks.append({'uri': 'ak.wwise.ui.layout.getElementRectangle', 'args': {'id': view_id}, 'options': {}, 'result': rectangle})
                for native, edge in (('posX', 'left'), ('posY', 'top')):
                    if native in plan['coordinates']:
                        check('New view initial ' + edge + ' matches its declared coordinate', rectangle.get(edge) == plan['coordinates'][native],
                            {'expected': plan['coordinates'][native], 'actual': rectangle.get(edge), 'rectangle': rectangle})
    else:
        current = read_call('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
        validate_layout_read_result('current', current)
        readbacks.append({'uri': 'ak.wwise.ui.layout.getCurrentLayoutName', 'args': {}, 'options': {}, 'result': current})
        check('Current layout matches the requested business layout', current.get('name') == plan.get('expected_name'),
            {'expected': plan.get('expected_name'), 'actual': current.get('name')})


def reset_outcome(outcome: VerificationResult) -> VerificationResult:
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions, outcome.readbacks,
        ('Native result schema checked and bounded post-reset state observed. Layout defaults, selection effects and unrelated-state preservation remain unverified under #188; do not replay automatically.'
         if outcome.ok else 'Reset result or required post-reset observations failed validation. Default-state effects remain unverified; do not replay automatically.'),
        outcome.verification_strength, outcome.business_state_verified)
