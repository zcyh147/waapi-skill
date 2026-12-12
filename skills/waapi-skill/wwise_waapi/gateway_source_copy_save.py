"""Apply the reviewed copy policy to baseline and final Save choices."""

from __future__ import annotations

import argparse

from . import gateway_config, gateway_copy
from .canonical import canonical_sha256
from .gateway_business_context import _business_context_from_live
from .gateway_config import (
    load_gateway_config,
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from .gateway_draft_view import operation_draft_payload
from .gateway_reads import current_project, transaction_read_call
from .gateway_schema_binding import operation_draft_schema_digest
from .gateway_source_copy_context import source_copy_proof_context
from .operation_composer import operation_composer_digest
from .operation_drafts import OperationDraftNotAvailable, OperationDraftState, OperationDraftStore
from .transaction_runtime import (
    DEFAULT_PREVIEW_TTL_SECONDS,
    build_project_guard,
    build_transaction_preview_artifact,
)
from .transactions import TransactionExecutionInProgress, TransactionState, TransactionStore


def dispatch_source_copy_proof(args, *, env, connection, detected_version, live_info, dispatcher, common, verify_with_lease):
    try:
        return _dispatch_source_copy_proof(args, env=env, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common, verify_with_lease=verify_with_lease)
    except TransactionExecutionInProgress:
        return {'ok': False, 'status': 'execution_in_progress', **common,
            'transaction_id': args.owner_id, 'error_code': 'TRANSACTION_EXECUTION_IN_PROGRESS',
            'message': 'The copy/Save flow is executing; refusal has not been recorded.', 'automatic_retry': False}


def _dispatch_source_copy_proof(args, *, env, connection, detected_version, live_info, dispatcher, common, verify_with_lease):
    from wwise_waapi.source_copy_proof import SAVE, final_origin, revalidate_origin
    state_dir = resolve_transaction_state_directory(args, env=env)
    transactions = TransactionStore(state_dir)
    if args.owner_id.startswith('od1-'):
        return _dispatch_source_copy_baseline(args, env=env, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common, state_dir=state_dir)
    with transactions.execution_lease(args.owner_id):
        parent = transactions.load_snapshot(args.owner_id)
        project, _ = current_project(dispatcher, connection=connection, version=detected_version)
        guard = build_project_guard(endpoint=common['endpoint'], version=detected_version, live_info=live_info, project=project)
        context = source_copy_proof_context(configuration=selected_connection_binding(env), project_guard=guard, state_dir=state_dir)
        origin = final_origin(parent)
        if args.decline_save:
            from wwise_waapi.source_copy_proof import unexecuted_child
            refused_child = unexecuted_child(origin, context)
            verify_args = argparse.Namespace(**vars(args))
            verify_args.command, verify_args.transaction_id = 'verify', args.owner_id
            verify_args.source_copy_decline = refused_child
            # The parent lease encloses both the refusal and final verification.
            return verify_with_lease(verify_args, env=env, connection=connection,
                detected_version=detected_version, live_info=live_info, dispatcher=dispatcher, common=common, store=transactions)
        revalidate_origin(origin, context, before_write=False)
        store = OperationDraftStore(state_dir)
        try:
            child = store.inspect_source_copy_child(origin, include_expired=True)
        except OperationDraftNotAvailable:
            child = None
        if child is not None:
            return _source_copy_child_payload(args, child, origin, state_dir=state_dir, common=common,
                detected_version=detected_version, store=store, project=project, live_info=live_info)
        started = store.start(operation=SAVE, version=detected_version,
            schema_digest=operation_draft_schema_digest(SAVE, detected_version),
            composer_digest=operation_composer_digest(SAVE, detected_version),
            connection_binding={'configuration': context['binding']['connection_configuration'],
                'live': {'version': dict(live_info['version']), 'project_id': project['id']}},
            source_copy_save_origin=origin)
        return _source_copy_child_payload(args, started.record, origin, state_dir=state_dir, common=common,
            detected_version=detected_version, store=store, project=project, live_info=live_info)


def _dispatch_source_copy_baseline(args, *, env, connection, detected_version, live_info, dispatcher, common, state_dir):
    from wwise_waapi.source_copy_proof import (ORIGIN, SAVE, CHILD_PREFIX, KEY, require,
        baseline_origin, resolve_save_receipt)
    store = OperationDraftStore(state_dir)
    project, _ = current_project(dispatcher, connection=connection, version=detected_version)
    guard = build_project_guard(endpoint=common['endpoint'], version=detected_version, live_info=live_info, project=project)
    context = source_copy_proof_context(configuration=selected_connection_binding(env), project_guard=guard, state_dir=state_dir)
    if args.owner_id.startswith(CHILD_PREFIX):
        # This child capability is deterministic only from its durable origin;
        # the parent token stays private until a successful parent CAS.
        child = store.load_source_copy_return_child(args.owner_id)
        origin = child.composition[ORIGIN]
        require(origin['context'] == context['binding'], 'Baseline receipt context changed')
        receipt = resolve_save_receipt(origin, context, child=child)
        require(receipt is not None, 'Baseline Save has not completed its normal verification')
        started = store.bind_source_copy_decision(
            origin, receipt=receipt, policy=load_gateway_config(env).config.project_modification_policy)
        parent = started.record
        payload = operation_draft_payload(args.command, parent, offline=False, state_dir=args.state_dir)
        payload['next_command'] = gateway_copy.transaction_next_command('draft-check', ['draft-check', parent.draft_id,
            '--task-authority', started.task_authority, '--expected-revision', str(parent.revision)], state_dir=args.state_dir)
        return payload
    parent = store.inspect(args.owner_id, task_authority=args.task_authority)
    parent.require_standard_intent()
    parent.require_reviewed_change_policy(load_gateway_config(env).config.project_modification_policy)
    require(parent.revision == args.expected_revision, 'Baseline parent revision changed')
    materialized = store.materialize_request(parent.draft_id, task_authority=args.task_authority,
        expected_revision=args.expected_revision, schema_digest=operation_draft_schema_digest(parent.operation, detected_version),
        composer_digest=operation_composer_digest(parent.operation, detected_version))
    origin = baseline_origin(parent, materialized.request_digest, context)
    if not args.decline_save:
        try:
            child = store.inspect_source_copy_child(origin, include_expired=True)
        except OperationDraftNotAvailable:
            child = None
        if child is not None:
            return _source_copy_child_payload(args, child, origin, state_dir=state_dir, common=common,
                detected_version=detected_version, store=store, project=project, live_info=live_info)
    observed = build_transaction_preview_artifact(materialized.request, live_version=detected_version,
        read_call=transaction_read_call(dispatcher, connection=connection, version=detected_version), project_guard=guard,
        copy_proof_context={**context, "proof_decision": parent.composition.get("source_copy_proof_decision"),
            "request_digest": materialized.request_digest},
        skill_root=gateway_config.SKILL_ROOT, ttl_seconds=DEFAULT_PREVIEW_TTL_SECONDS).as_dict()['prepared_operation']
    require(observed['pre_state'].get(KEY, {}).get('status') == 'baseline_save_pending'
        and canonical_sha256(observed) == parent.check['prepared_digest'], 'Checked dirty baseline state changed; check the parent Draft again')
    if args.decline_save:
        started = store.bind_source_copy_decision(origin, task_authority=args.task_authority,
            expected_revision=args.expected_revision, policy=load_gateway_config(env).config.project_modification_policy)
        payload = operation_draft_payload(args.command, started.record, offline=False, state_dir=args.state_dir)
        payload['next_command'] = gateway_copy.transaction_next_command('draft-check', ['draft-check', parent.draft_id,
            '--task-authority', args.task_authority, '--expected-revision', str(started.record.revision)], state_dir=args.state_dir)
        return payload
    envelope = {'draft_id': parent.draft_id, 'task_authority': args.task_authority,
        'source_revision': parent.revision, 'origin_digest': canonical_sha256(origin)}
    started = store.start(operation=SAVE, version=detected_version,
        schema_digest=operation_draft_schema_digest(SAVE, detected_version), composer_digest=operation_composer_digest(SAVE, detected_version),
        connection_binding={'configuration': context['binding']['connection_configuration'],
            'live': {'version': dict(live_info['version']), 'project_id': project['id']}},
        source_copy_save_origin=origin, source_copy_parent_return=envelope)
    return _source_copy_child_payload(args, started.record, origin, state_dir=state_dir, common=common,
        detected_version=detected_version, store=store, project=project, live_info=live_info)


def _source_copy_child_payload(args, child, origin, *, state_dir, common, detected_version, store, project, live_info):
    from wwise_waapi.source_copy_proof import child_capability
    _, token = child_capability(origin)
    if child.state is OperationDraftState.EDITABLE and child.composition.get('business_session') is None:
        business_context = _business_context_from_live(task_authority=token, project=project,
            detected_version=detected_version, live_info=live_info)
        child = store.apply_business_update(child.draft_id, task_authority=token, expected_revision=child.revision,
            schema_digest=child.schema_digest, composer_digest=child.composer_digest, context=business_context,
            update=lambda session: session.with_settings({'core_plan': {}}), event_type='settings.revised')
    payload = operation_draft_payload(args.command, child, offline=False, state_dir=args.state_dir, task_authority=token)
    payload.update(task_authority=token, endpoint=dict(common['endpoint']), detected_version=detected_version)
    if child.state is OperationDraftState.EDITABLE:
        command = ['draft-check', child.draft_id, '--task-authority', token, '--expected-revision', str(child.revision)]
    elif child.seal is not None:
        saved = TransactionStore(state_dir).load_snapshot(child.seal['transaction_id'])
        if saved.record.state in {TransactionState.RESULT_SCHEMA_CHECKED, TransactionState.VERIFIED}:
            command = (['verify', origin['parent']['transaction_id']] if origin['stage'] == 'final'
                else ['continue-source-copy-proof', child.draft_id])
        elif saved.record.state is TransactionState.EXECUTED_UNVERIFIED:
            command = ['verify', saved.record.transaction_id]
        else:
            command = ['transaction-show', saved.record.transaction_id, '--summary-only']
    else:
        command = None
    if command is not None:
        payload['next_command'] = gateway_copy.transaction_next_command(command[0], command, state_dir=args.state_dir)
    payload['source_copy_saved_proof'] = {'stage': origin['stage'],
        'parent': {key: value for key, value in origin['parent'].items() if key in {'draft_id', 'transaction_id'}},
        'save_notice': 'Save persists all pending changes in the current project, including changes outside this copy.',
        'decline_choice_source': {'response': 'earlier_source_copy_save_choice',
            'command_pointer': '/continuation/next_command', 'may_use_prior_command': True,
            'current_backend_guards_apply': True, 'valid_only_before_save_attempt': True},
        'complete_copy_preservation': False, 'automatic_retry': False}
    return payload
