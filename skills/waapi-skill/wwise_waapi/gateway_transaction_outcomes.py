"""History and None-state views of immutable transaction outcomes."""

from __future__ import annotations

from typing import Mapping

from . import gateway_copy
from .canonical import canonical_json_bytes, canonical_sha256
from .gateway_encoding import gateway_json_document_size
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .transactions import TransactionStore


def none_state_outcome_continuation(transaction_id, artifact_hash, view, *, state_dir=None, event_hash=None, page=None):
    argv = ['transaction-show', transaction_id, '--none-state-outcome', view,
        '--outcome-artifact-hash', artifact_hash]
    if event_hash is not None:
        argv += ['--outcome-event-hash', event_hash]
    if page is not None:
        argv += ['--outcome-page', page]
    return gateway_copy.transaction_next_command('transaction-show', argv, state_dir=state_dir)


def none_state_actual_continuation(payload, verification, *, state_dir):
    if state_dir is None:
        raise GatewayResultShapeError('Observed None-state additions lack their exact owned transaction store',
            details={'transaction_id': payload.get('transaction_id'), 'artifact_hash': payload.get('artifact_hash'),
                'view': 'actual-additions', 'reason': 'owning_store_missing'})
    snapshot = TransactionStore(state_dir).load_snapshot(payload['transaction_id'])
    if snapshot.preview.artifact_hash != payload['artifact_hash']:
        raise GatewayResultShapeError('Observed None-state additions do not match their immutable artifact',
            details={'transaction_id': payload.get('transaction_id'), 'view': 'actual-additions',
                'expected_artifact_hash': snapshot.preview.artifact_hash, 'observed_artifact_hash': payload.get('artifact_hash')})
    events = [event for event in snapshot.events if event.get('event_type') == 'verification_recorded'
        and canonical_sha256(event.get('details', {}).get('verification')) == canonical_sha256(verification)]
    if not events:
        raise GatewayResultShapeError('Observed None-state additions lack their exact recorded verification event',
            details={'transaction_id': payload.get('transaction_id'), 'view': 'actual-additions',
                'verification_sha256': canonical_sha256(verification), 'matching_verification_events': len(events)})
    return none_state_outcome_continuation(payload['transaction_id'], payload['artifact_hash'],
        'actual-additions', state_dir=state_dir, event_hash=events[-1]['event_hash'])


def transaction_none_state_outcome_payload(snapshot, args, *, state_dir, envelope):
    from wwise_waapi.console_media_ids import none_state_outcome_page
    artifact = snapshot.preview.artifact
    prepared = artifact.get('prepared_operation', {})
    effect = prepared.get('pre_state', {}).get('cli_project_effect', {})
    expected = effect.get('model_before', {}).get('optional_none_state_materialization')
    if (effect.get('uri') != 'ak.wwise.cli.moveMediaIdsToSingleFile'
            or prepared.get('dispatch', {}).get('uri') != effect.get('uri') or not isinstance(expected, Mapping)):
        raise GatewayInputError('This transaction has no disclosed move-to-single-file None-state outcome')
    if args.outcome_artifact_hash != snapshot.preview.artifact_hash:
        raise GatewayInputError('Copy the exact immutable artifact hash from the outcome continuation')
    view = args.none_state_outcome
    scope = {'transaction_id': args.transaction_id, 'artifact_hash': snapshot.preview.artifact_hash,
        'view': view, 'verification_event_hash': None}
    if view == 'eligible-bindings':
        if args.outcome_event_hash is not None:
            raise GatewayInputError('Eligible Preview bindings do not accept a verification event hash')
        value = {'eligible_bindings': expected['eligible_bindings'], 'source': expected['source'],
            'force_save_scope': expected['force_save_scope'], 'inevitable': expected['inevitable']}
        total = len(expected['eligible_bindings'])
    else:
        events = [event for event in snapshot.events if event.get('event_type') == 'verification_recorded'
            and event.get('event_hash') == args.outcome_event_hash]
        if len(events) != 1:
            raise GatewayInputError('Actual additions require the exact verification_recorded event hash')
        verification = events[0].get('details', {}).get('verification', {})
        observations = verification.get('readbacks', [])
        observed = [row for row in observations if isinstance(row, Mapping)
            and row.get('kind') == 'optional-none-custom-state-materialization']
        if (verification.get('contract') != 'waapi-skill.operation-verification/v1'
                or verification.get('operation') != prepared.get('operation') or len(observed) != 1
                or not isinstance(observed[0].get('actual_additions'), list)
                or observed[0].get('recognized_additions_complete') is not True
                or not isinstance(observed[0].get('actual_additions_complete'), bool)
                or observed[0].get('actual_addition_count') != len(observed[0]['actual_additions'])
                or observed[0].get('source') != expected.get('source')):
            raise GatewayInputError('The exact verification event has no complete typed observation of this None-state outcome')
        scope['verification_event_hash'] = events[0]['event_hash']
        value = dict(observed[0])
        total = len(value['actual_additions'])
    for page_size in range(64, 0, -1):
        try:
            page = none_state_outcome_page(value, scope=scope, total_count=total,
                cursor=args.outcome_page, max_entries=page_size)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
        result = {'none_state_outcome': page}
        if page['next_page'] is not None:
            result['next_command'] = none_state_outcome_continuation(args.transaction_id, snapshot.preview.artifact_hash,
                view, state_dir=state_dir, event_hash=scope['verification_event_hash'], page=page['next_page'])
        if gateway_json_document_size({**envelope, **result}) <= 32 * 1024:
            return result
    raise GatewayResultShapeError('The outcome continuation cannot fit its fixed public result bound',
        details={'transaction_id': args.transaction_id, 'view': view, 'total_entries': total,
            'max_utf8_bytes': 32 * 1024, 'minimum_page_utf8_bytes': gateway_json_document_size({**envelope, **result})})


def history_view_continuation(transaction_id, artifact_hash, view, *, state_dir, event_hash=None, page=None):
    argv = ['transaction-show', transaction_id, '--history-view', view, '--outcome-artifact-hash', artifact_hash]
    if event_hash is not None:
        argv += ['--outcome-event-hash', event_hash]
    if page is not None:
        argv += ['--outcome-page', page]
    return gateway_copy.transaction_next_command('transaction-show', argv, state_dir=state_dir)


def stored_history_binding(artifact, *, state_dir):
    """Inspect only this sealed snapshot; never resolve a source journal anew."""
    from wwise_waapi.edit_history_business import REFERENCE_CONTRACT, CONTRACT, MAX_BINDING_BYTES, MAX_OBSERVATIONS
    from wwise_waapi.edit_history_contracts import HISTORY_VERSIONS
    prepared = artifact.get('prepared_operation', {})
    plan = prepared.get('verification_plan', {})
    binding = prepared.get('pre_state', {}).get('history_binding')
    request = artifact.get('request', {})
    reference = request.get('arguments', {}).get('history_binding', {})
    if (plan.get('kind') not in {'history-scoped-effect', 'history-result-schema-only'}
            or not isinstance(binding, Mapping) or binding.get('contract') != CONTRACT
            or binding.get('uri') not in HISTORY_VERSIONS or binding.get('version') not in HISTORY_VERSIONS[binding['uri']]
            or plan.get('uri') != binding['uri'] or plan.get('version') != binding['version']
            or prepared.get('dispatch', {}).get('uri') != binding['uri']
            or request.get('version') != binding['version'] or request.get('arguments', {}).get('api') != binding['uri']
            or canonical_sha256(plan.get('history_binding')) != canonical_sha256(binding)
            or reference.get('contract') != REFERENCE_CONTRACT or reference.get('binding_sha256') != canonical_sha256(binding)
            or reference.get('owner_state_sha256') != canonical_sha256(str(TransactionStore(state_dir).state_dir))
            or not isinstance(binding.get('observations'), list) or len(binding['observations']) > MAX_OBSERVATIONS
            or len(canonical_json_bytes(binding)) > MAX_BINDING_BYTES):
        raise GatewayInputError('This store/artifact has no exact sealed history expectation view')
    return binding, plan


def transaction_history_view_payload(snapshot, args, *, state_dir, envelope):
    from wwise_waapi.metadata_detail import immutable_detail_page
    binding, plan = stored_history_binding(snapshot.preview.artifact, state_dir=state_dir)
    if args.outcome_artifact_hash != snapshot.preview.artifact_hash:
        raise GatewayInputError('Copy the exact immutable artifact hash from the history continuation')
    scope = {'store_sha256': canonical_sha256(str(TransactionStore(state_dir).state_dir)),
        'transaction_id': args.transaction_id, 'artifact_hash': snapshot.preview.artifact_hash,
        'view': args.history_view, 'verification_event_hash': None,
        'count_kind': 'expectation_observations' if args.history_view == 'expectation' else 'verification_assertions'}
    if args.history_view == 'expectation':
        if args.outcome_event_hash is not None:
            raise GatewayInputError('History expectations do not accept a verification event hash')
        value, total = binding, len(binding['observations'])
    else:
        events = [event for event in snapshot.events if event.get('event_type') == 'verification_recorded'
            and event.get('event_hash') == args.outcome_event_hash]
        if len(events) != 1:
            raise GatewayInputError('History verification requires the exact verification_recorded event hash')
        value = events[0].get('details', {}).get('verification', {})
        strength = 'scoped_history_effect_readback' if plan['kind'] == 'history-scoped-effect' else 'result_schema_only'
        if (value.get('contract') != 'waapi-skill.operation-verification/v1'
                or value.get('operation') != snapshot.preview.artifact['prepared_operation']['operation']
                or value.get('verification_strength') != strength or not isinstance(value.get('assertions'), list)
                or not isinstance(value.get('readbacks'), list)):
            raise GatewayInputError('The exact event has no typed verification of this history action')
        if plan['kind'] == 'history-scoped-effect':
            evidence = [row.get('evidence', {}) for row in value['assertions'] if isinstance(row, Mapping)]
            observed = [row for row in evidence if isinstance(row, Mapping)
                and row.get('scope') == 'owned_receipt_observation_only'
                and row.get('stack_head_observed') is False and row.get('outside_scope_preservation_observed') is False
                and type(row.get('matches')) is bool and isinstance(row.get('checks'), list)
                and isinstance(row.get('readbacks'), list)]
            incomplete = [row for row in evidence if isinstance(row, Mapping)
                and isinstance(row.get('error'), str) and row.get('stack_head_observed') is False]
            if len(observed) != 1 and not (value.get('ok') is False
                    and value.get('status') == 'verification_failed' and len(incomplete) == 1):
                raise GatewayInputError('The recorded event lacks its typed scoped history outcome or explicit incomplete-readback failure')
        total = len(value['assertions'])
        scope['verification_event_hash'] = events[0]['event_hash']
    for size in range(64, 0, -1):
        try:
            page = immutable_detail_page(value, scope=scope, total_count=total, cursor=args.outcome_page, max_entries=size,
                contract='waapi-skill.transaction-history-view-page/v1', prefix='hv1', label='History view')
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
        result = {'history_view': page}
        if page['next_page'] is not None:
            result['next_command'] = history_view_continuation(args.transaction_id, snapshot.preview.artifact_hash,
                args.history_view, state_dir=state_dir, event_hash=scope['verification_event_hash'], page=page['next_page'])
        if gateway_json_document_size({**envelope, **result}) <= 32 * 1024:
            return result
    raise GatewayResultShapeError('The history detail page and continuation exceed their fixed output bound',
        details={'transaction_id': args.transaction_id, 'view': args.history_view, 'total_entries': total,
            'max_utf8_bytes': 32 * 1024, 'minimum_page_utf8_bytes': gateway_json_document_size({**envelope, **result})})


def history_verification_continuation(payload, verification, *, state_dir):
    if state_dir is None:
        raise GatewayResultShapeError('History verification detail requires its exact owning transaction store',
            details={'transaction_id': payload.get('transaction_id'), 'artifact_hash': payload.get('artifact_hash'),
                'view': 'verification', 'reason': 'owning_store_missing'})
    snapshot = TransactionStore(state_dir).load_snapshot(payload['transaction_id'])
    stored_history_binding(snapshot.preview.artifact, state_dir=state_dir)
    if snapshot.preview.artifact_hash != payload['artifact_hash']:
        raise GatewayResultShapeError('History verification differs from its immutable artifact',
            details={'transaction_id': payload.get('transaction_id'), 'view': 'verification',
                'expected_artifact_hash': snapshot.preview.artifact_hash, 'observed_artifact_hash': payload.get('artifact_hash')})
    events = [row for row in snapshot.events if row.get('event_type') == 'verification_recorded'
        and canonical_sha256(row.get('details', {}).get('verification')) == canonical_sha256(verification)]
    if len(events) != 1:
        raise GatewayResultShapeError('History detail requires its exact recorded verification',
            details={'transaction_id': payload.get('transaction_id'), 'view': 'verification',
                'verification_sha256': canonical_sha256(verification), 'matching_verification_events': len(events)})
    return history_view_continuation(payload['transaction_id'], payload['artifact_hash'], 'verification',
        state_dir=state_dir, event_hash=events[0]['event_hash'])
