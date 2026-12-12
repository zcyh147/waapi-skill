"""Prepare root field conditions and related output plans with bounded live reads."""

from __future__ import annotations

from . import gateway_contracts
from .builders.query import MAX_QUERY_TAKE
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_query_identity import _query_result_maximum
from .gateway_query_input import _query_sequence_condition
from .gateway_reads import transaction_read_call
from .object_query_related import related_native_fields
from .object_query_schema import SELECTED_REQUIRED_RETURN_FIELDS
from .operation_contracts import OperationContractError


def _prepare_root_field_conditions(args, body, *, connection, detected_version, dispatcher):
    from wwise_waapi.object_query_field_conditions import RootScalarConditionPlan
    from wwise_waapi.object_query_related_runtime import RelatedQueryError
    from wwise_waapi.canonical import canonical_sha256
    calls, evidence = [], []
    read = transaction_read_call(dispatcher,connection=connection,version=detected_version,call_sink=calls)
    def observed_read(uri,native_args,options):
        try:
            result = read(uri,native_args,options)
        except OperationContractError as exc:
            raise RelatedQueryError(str(exc),code='QUERY_FIELD_CONDITION_READ_FAILED',details=exc.details) from exc
        evidence.append({'api':uri,'args':native_args,'options':options,'result_sha256':canonical_sha256(result),'call':calls[-1]})
        return result
    plan = RootScalarConditionPlan(version=detected_version,body=body,conditions=args.query_field_conditions,
        read=observed_read,maximum_read_bytes=gateway_contracts.MAX_GATEWAY_RESULT_JSON_BYTES,
        final_limit=(args.max_results if args.advanced_waql is not None else _query_result_maximum(args)) or MAX_QUERY_TAKE,
        platform=args.query_platform,language=args.query_language)
    try:
        plan.prepare()
    except RelatedQueryError as exc:
        raise GatewayResultShapeError(str(exc),details={**exc.details,'calls':calls},error_code=exc.code) from exc
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    args.query_root_condition_plan = plan
    args.query_related_read_evidence = evidence
    return plan


def _prepare_query_related_outputs(args, *, build_preview, connection, detected_version, dispatcher):
    if not getattr(args, "query_related_preparation_required", False):
        return None
    from wwise_waapi.object_query_related_runtime import RelatedQueryError, prepare_related_outputs
    args.query_related_version = detected_version
    try:
        if getattr(args, "query_related_has_lists", False):
            from wwise_waapi.object_query_related_lists import RelatedListPlan
            from wwise_waapi.canonical import canonical_sha256
            root_conditions = getattr(args,'query_root_condition_plan',None)
            calls, evidence = [], []
            if root_conditions is not None:
                evidence = args.query_related_read_evidence
            raw_read = transaction_read_call(dispatcher, connection=connection, version=detected_version, call_sink=calls)
            def read(uri, native_args, options):
                try:
                    result = raw_read(uri, native_args, options)
                except OperationContractError as exc:
                    raise RelatedQueryError(str(exc), code="RELATED_QUERY_READ_FAILED", details=exc.details) from exc
                evidence.append({"api": uri, "args": native_args, "options": options,
                    "result_sha256": canonical_sha256(result), "call": calls[-1]})
                return result
            if root_conditions is not None:
                read = root_conditions.read
            plan = RelatedListPlan(version=detected_version, requests=args.query_related_requests,
                binder=root_conditions.binder if root_conditions is not None else None,
                bindings=args.query_output_bindings, build_preview=build_preview, read=read,
                compile_condition=lambda condition: _query_sequence_condition(detected_version, condition),
                maximum_rows=_query_result_maximum(args) or MAX_QUERY_TAKE,
                maximum_read_bytes=gateway_contracts.MAX_GATEWAY_RESULT_JSON_BYTES)
            clarification = plan.prepare(final_projection_follows=True)
            if clarification is not None:
                return clarification
            args.query_related_list_plan = plan
            args.query_output_bindings = plan.bindings
            args.query_return_fields = plan.render(plan.root, root=True)
            args.query_related_scope_binding = plan.proof()
            args.query_related_read_evidence = evidence
            return None
        bindings, proof, clarification = prepare_related_outputs(version=detected_version,
            requests=args.query_related_requests, bindings=args.query_output_bindings,
            build_preview=build_preview, read=transaction_read_call(dispatcher, connection=connection, version=detected_version),
            maximum_rows=_query_result_maximum(args) or MAX_QUERY_TAKE,
            maximum_read_bytes=gateway_contracts.MAX_GATEWAY_RESULT_JSON_BYTES)
        if clarification is not None:
            return clarification
        args.query_output_bindings = bindings
        args.query_return_fields = related_native_fields(bindings, SELECTED_REQUIRED_RETURN_FIELDS)
        args.query_related_scope_binding = proof
    except RelatedQueryError as exc:
        raise GatewayResultShapeError(str(exc), details={**exc.details, "related_boundary": exc.code}, error_code=exc.code) from exc
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    return None
