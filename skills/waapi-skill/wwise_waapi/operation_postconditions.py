"""Verify sealed plans and preserve family-specific strength and terminal outcomes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from . import (
    operation_authoring_layout,
    operation_authoring_model,
    operation_blend_assignment,
    operation_conditions,
    operation_delete,
    operation_graph_verification,
    operation_history,
    operation_import_verification,
    operation_log,
    operation_object_create,
    operation_object_fields,
    operation_object_text,
    operation_platform_link,
    operation_plugin_creation,
    operation_profiler,
    operation_project_files,
    operation_project_setting,
    operation_remote,
    operation_result_schema,
    operation_rtpc,
    operation_soundbank_definition,
    operation_soundbank_inclusions,
    operation_soundbank_workflow,
    operation_soundengine,
    operation_source_control,
    operation_switch_assignment as switch_assignment,
    operation_tone,
    operation_transfer,
    operation_transport,
    operation_ui_capture,
    operation_ui_command_workflow,
    operation_undo_group,
)
from .builders.identity import OBJECT_GET_URI
from .operation_contracts import OperationContractError, ReadCall
from .operation_field_values import _require_stored_reference_clear_observation
from .operation_object_reads import _import_object_get_options
from .operation_preview import PREPARED_OPERATION_CONTRACT
from .operation_readbacks import object_rows as _rows
from .operation_verification import VerificationResult, _verification
from .runtime_inspection_business_contracts import PROFILER_ENABLE_DATA_URI


@dataclass(slots=True)
class _Evidence:
    """One invocation's ordered verification assertions and native readbacks."""

    read_call: ReadCall
    execution_result: Mapping[str, Any]
    assertions: list[Mapping[str, Any]] = field(default_factory=list)
    readbacks: list[Mapping[str, Any]] = field(default_factory=list)

    def check(self, name: str, passed: bool, evidence: Any) -> None:
        self.assertions.append({"name": name, "passed": bool(passed), "evidence": evidence})

    def check_result_schema(self, uri: str, version: str) -> None:
        operation_result_schema.check_result(
            uri, version, execution_result=self.execution_result, check=self.check,
        )

    def verified_readback(
        self, uri: str, args: Mapping[str, Any], *, version: str,
    ) -> Mapping[str, Any]:
        return operation_result_schema.verified_readback(
            uri, args, version=version, read_call=self.read_call,
            readbacks=self.readbacks, check=self.check,
        )

    def read_object(
        self,
        *,
        object_id: Any = None,
        path: str | None = None,
        fields: Sequence[str],
        language: str | None = None,
        platform: str | None = None,
    ) -> list[dict[str, Any]]:
        args = {"from": {"id": [object_id]}} if object_id is not None else {"from": {"path": [path]}}
        options = _import_object_get_options(fields, language=language)
        if platform is not None:
            options["platform"] = platform
        return self._read_rows(args, options, "object.get verification result must be an object.")

    def read_direct_children(self, *, object_id: Any, fields: Sequence[str]) -> list[dict[str, Any]]:
        args = {"from": {"id": [object_id]}, "transform": [{"select": ["children"]}]}
        options = {"return": list(fields)}
        return self._read_rows(args, options, "object.get child verification result must be an object.")

    def _read_rows(self, args, options, error: str) -> list[dict[str, Any]]:
        result = self.read_call(OBJECT_GET_URI, args, options)
        if not isinstance(result, Mapping):
            raise OperationContractError("INVALID_READBACK", error)
        self.readbacks.append({"uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
        return _rows(result)


def verify(
    prepared: Mapping[str, Any],
    *,
    execution_result: Mapping[str, Any],
    read_call: ReadCall,
    verify_child: Callable[..., VerificationResult],
    validate_roles: Callable[..., Mapping[str, Any]],
    history_resolver=None,
    compound_path_context=None,
    compound_created_children=(),
    compound_phase_path_context=None,
) -> VerificationResult:
    """Run the closed postcondition for one persisted prepared operation."""

    if prepared.get("contract") != PREPARED_OPERATION_CONTRACT:
        raise OperationContractError("INVALID_PREVIEW", "Prepared operation contract is missing or unsupported.")
    operation = prepared.get("operation")
    if not isinstance(operation, str):
        raise OperationContractError("INVALID_PREVIEW", "Prepared operation lacks an operation name.")
    plan = prepared.get("verification_plan")
    if not isinstance(plan, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Prepared operation lacks a verification plan.")
    pre_state = prepared.get("pre_state")
    if pre_state is None:
        pre_state = {}
    elif not isinstance(pre_state, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Prepared condition metadata must be an object.")
    try:
        clear_field = _require_stored_reference_clear_observation(prepared)
    except OperationContractError as exc:
        return VerificationResult(operation, "indeterminate", (), (),
            "This historical clear has no bound stored-reference observation; do not execute it again. " + str(exc),
            verification_strength="unobserved_stored_reference", business_state_verified=False)

    evidence = _Evidence(read_call, execution_result)
    assertions, readbacks = evidence.assertions, evidence.readbacks
    operation_conditions.check_related(
        pre_state, read_call=read_call, assertions=assertions, readbacks=readbacks,
    )
    deferred_render_chains, render_association = operation_graph_verification.defer_render_chains(
        plan, pre_state, assertions,
    )
    field_platform_read = operation_conditions.check_fields(
        pre_state, read_call=read_call, assertions=assertions, readbacks=readbacks,
        after_write=True, deferred_render_chains=deferred_render_chains,
        compound_path_context=compound_path_context,
    )
    operation_conditions.check_curves(
        prepared.get("pre_state", {}).get("inline_curve_guards", []),
        read_call=read_call, assertions=assertions, readbacks=readbacks, after_write=True,
    )

    # Dispatch only on the sealed plan. A terminal family receipt already
    # includes the shared assertions and must bypass the common reduction.
    success_status = "verified"
    verification_strength = "operation_specific_readback"
    business_state_verified = True
    kind = plan.get("kind")
    if kind == "source-control-provider-protected":
        success_status, verification_strength, business_state_verified = operation_source_control.verify_provider(
            execution_result=execution_result, check=evidence.check,
        )
    elif kind == "ui-command-plan":
        success_status, verification_strength, business_state_verified = operation_ui_command_workflow.verify(
            plan, execution_result=execution_result, check=evidence.check, read_call=read_call, readbacks=readbacks,
        )
    elif kind == "undo-group-result-schemas":
        success_status, verification_strength, business_state_verified = operation_undo_group.verify(
            plan=plan, execution_result=execution_result, read_call=read_call, check=evidence.check,
            assertions=assertions, readbacks=readbacks, verify_child=verify_child,
        )
    elif kind == "profiler-capture-artifact":
        success_status, verification_strength, business_state_verified = operation_profiler.verify_capture(
            plan=plan, assertions=assertions, readbacks=readbacks, check=evidence.check, check_result_schema=evidence.check_result_schema,
        )
    elif kind == 'tone-wav-artifact':
        success_status, verification_strength, business_state_verified = operation_tone.verify(
            plan, check_result_schema=evidence.check_result_schema, check=evidence.check, assertions=assertions, readbacks=readbacks,
        )
    elif kind == 'console-project-open':
        success_status, verification_strength, business_state_verified = operation_project_files.verify_open(
            plan, check_result_schema=evidence.check_result_schema, readbacks=readbacks,
        )
    elif kind in {'console-project-create', 'authoring-project-create'}:
        success_status, verification_strength, business_state_verified = operation_project_files.verify_creation(
            plan, check_result_schema=evidence.check_result_schema, check=evidence.check, readbacks=readbacks,
        )
    elif kind == "console-project-process":
        success_status, verification_strength, business_state_verified = operation_project_files.verify_process(
            plan, pre_state=pre_state, execution_result=execution_result, check_result_schema=evidence.check_result_schema, check=evidence.check, readbacks=readbacks,
        )
    elif kind == "soundengine-state-effect":
        verification_strength = operation_soundengine.verify(
            prepared=prepared, plan=plan, read_call=read_call, readbacks=readbacks,
            check=evidence.check, check_result_schema=evidence.check_result_schema, validate_roles=validate_roles,
        )
    elif kind == "blend-assignment":
        success_status, verification_strength, business_state_verified = operation_blend_assignment.verify(
            plan=plan, read_call=read_call, readbacks=readbacks, check=evidence.check, check_result_schema=evidence.check_result_schema,
        )
    elif kind == "result-schema":
        success_status, verification_strength, business_state_verified = operation_result_schema.verify_only(
            plan=plan, execution_result=execution_result, check=evidence.check,
        )
    elif kind == "authoring-model-state":
        success_status, verification_strength, business_state_verified = operation_authoring_model.verify(
            plan, execution_result=execution_result, check=evidence.check, read_call=read_call, readbacks=readbacks,
        )
    elif kind == 'authoring-layout-reset-observation':
        success_status, verification_strength, business_state_verified = operation_authoring_layout.verify_reset(
            plan, execution_result=execution_result, check=evidence.check, read_call=read_call, readbacks=readbacks,
        )
    elif kind == "authoring-layout-state":
        operation_authoring_layout.verify(
            plan, execution_result=execution_result, check=evidence.check, read_call=read_call, readbacks=readbacks,
        )
    elif kind == "project-setting-state":
        operation_project_setting.verify(
            plan, prepared=prepared, read_call=read_call, readbacks=readbacks,
            read_object=evidence.read_object, check_result_schema=evidence.check_result_schema, check=evidence.check,
        )
    elif kind == "remote-connection-state":
        success_status, verification_strength, business_state_verified = operation_remote.verify(
            plan=plan, readbacks=readbacks, check=evidence.check, check_result_schema=evidence.check_result_schema,
            verified_readback=evidence.verified_readback,
        )
    elif kind == "log-channel-effect":
        success_status, verification_strength, business_state_verified = operation_log.verify(
            plan=plan, pre_state=pre_state, execution_result=execution_result, read_call=read_call,
            assertions=assertions, readbacks=readbacks, check=evidence.check, check_result_schema=evidence.check_result_schema,
        )
    elif kind == "profiler-user-cursor":
        success_status, verification_strength, business_state_verified = operation_profiler.verify_cursor(
            plan=plan, execution_result=execution_result, assertions=assertions, readbacks=readbacks,
            check=evidence.check, check_result_schema=evidence.check_result_schema, verified_readback=evidence.verified_readback,
        )
    elif kind == "transport-action-state":
        success_status, verification_strength, business_state_verified = operation_transport.verify_action(
            plan=plan, assertions=assertions, readbacks=readbacks, check=evidence.check,
            check_result_schema=evidence.check_result_schema, verified_readback=evidence.verified_readback,
        )
    elif kind == "transport-created":
        operation_transport.verify_creation(
            plan=plan, execution_result=execution_result, check=evidence.check,
            check_result_schema=evidence.check_result_schema, verified_readback=evidence.verified_readback,
        )
    elif kind == "transport-destroyed":
        operation_transport.verify_removal(
            plan=plan, check=evidence.check, check_result_schema=evidence.check_result_schema, verified_readback=evidence.verified_readback,
        )
    elif kind == "soundbank-artifact-exact":
        return operation_soundbank_workflow.verify_artifacts(
            operation=operation, plan=plan, execution_result=execution_result,
            assertions=assertions, readbacks=readbacks, check=evidence.check,
            check_result_schema=evidence.check_result_schema,
        )
    elif kind == "soundbank-definition-exact":
        return operation_soundbank_definition.verify(
            operation=operation, plan=plan, read_call=read_call, assertions=assertions,
            readbacks=readbacks, check=evidence.check, check_result_schema=evidence.check_result_schema,
        )
    elif kind == "object-plugin-created":
        return operation_plugin_creation.verify(
            operation=operation, plan=plan, execution_result=execution_result, check=evidence.check,
            check_result_schema=evidence.check_result_schema, read_object=evidence.read_object,
            read_direct_children=evidence.read_direct_children, read_call=read_call,
            assertions=assertions, readbacks=readbacks,
        )
    elif kind in {"object-create-graph", "object-set-batch"}:
        return operation_graph_verification.verify(
            operation=operation, kind=kind, plan=plan, pre_state=pre_state, prepared=prepared,
            execution_result=execution_result, read_call=read_call, assertions=assertions,
            readbacks=readbacks, check=evidence.check, check_result_schema=evidence.check_result_schema,
            read_object=evidence.read_object, read_direct_children=evidence.read_direct_children,
            deferred_render_chains=deferred_render_chains, render_association=render_association,
            field_platform_read=field_platform_read, compound_path_context=compound_path_context,
            compound_phase_path_context=compound_phase_path_context,
            compound_created_children=compound_created_children,
        )
    # Compatibility for already-persisted legacy previews only. Current public
    # object.create producers emit object-create-graph.
    elif kind == "created-guid-present":
        terminal = operation_object_create.verify_legacy(
            operation=operation, plan=plan, execution_result=execution_result,
            assertions=assertions, readbacks=readbacks, check=evidence.check, read_object=evidence.read_object,
        )
        if terminal is not None:
            return terminal
    elif kind == "guid-absent":
        operation_delete.verify(plan=plan, read_object=evidence.read_object, check=evidence.check)
    elif kind in {"copied-guid-under-parent", "moved-guid-under-parent"}:
        return operation_transfer.verify(
            kind=kind, plan=plan, operation=operation, pre_state=pre_state,
            execution_result=execution_result, check=evidence.check, read_object=evidence.read_object,
            read_call=read_call, assertions=assertions, readbacks=readbacks,
        )
    elif kind == "same-guid-renamed":
        operation_object_text.verify_name(plan=plan, pre_state=pre_state, check=evidence.check, read_object=evidence.read_object)
    elif kind == "history-result-schema-only":
        success_status, verification_strength, business_state_verified = operation_history.verify_result(
            plan=plan, prepared=prepared, history_resolver=history_resolver,
            check=evidence.check, check_result_schema=evidence.check_result_schema,
        )
    elif kind == "history-scoped-effect":
        verification_strength = operation_history.verify_scope(
            plan=plan, prepared=prepared, history_resolver=history_resolver, read_call=read_call,
            readbacks=readbacks, check=evidence.check, check_result_schema=evidence.check_result_schema,
        )
    elif kind == "same-guid-notes":
        operation_object_text.verify_notes(plan=plan, check=evidence.check, read_object=evidence.read_object)
    elif kind == "same-guid-property":
        operation_object_fields.verify_property(plan=plan, read_object=evidence.read_object, check=evidence.check)
    elif kind == "same-guid-reference":
        terminal = operation_object_fields.verify_reference(
            plan=plan, operation=operation, pre_state=pre_state, read_object=evidence.read_object,
            check=evidence.check, clear_field=clear_field, assertions=assertions, readbacks=readbacks,
        )
        if terminal is not None:
            return terminal
    elif kind == "ui-capture-screen-result":
        success_status, verification_strength, business_state_verified = operation_ui_capture.verify(
            plan, execution_result=execution_result, check_result_schema=evidence.check_result_schema, check=evidence.check,
        )
    elif kind == "object-linked-state":
        operation_platform_link.verify(
            plan=plan, check_result_schema=evidence.check_result_schema,
            verified_readback=evidence.verified_readback, check=evidence.check,
        )
    elif kind == "object-rtpc-state":
        operation_rtpc.verify(
            plan=plan, check_result_schema=evidence.check_result_schema, read_call=read_call,
            readbacks=readbacks, check=evidence.check,
        )
    elif kind == "closed-audio-import":
        return operation_import_verification.verify(
            operation=operation, plan=plan, execution_result=execution_result,
            read_call=read_call, assertions=assertions, readbacks=readbacks, check=evidence.check,
            check_result_schema=evidence.check_result_schema, read_object=evidence.read_object,
            read_direct_children=evidence.read_direct_children,
        )
    # Compatibility for already-persisted legacy previews only. Current public
    # audio.import and audio.importTabDelimited producers emit closed-audio-import.
    elif kind == "audio-import-created-objects":
        operation_import_verification.verify_legacy(
            plan=plan, execution_result=execution_result, check=evidence.check, read_object=evidence.read_object,
        )
    elif kind == "soundbank-inclusions-exact":
        operation_soundbank_inclusions.verify(
            plan=plan, read_call=read_call, readbacks=readbacks, check=evidence.check,
        )
    elif kind == switch_assignment.VERIFICATION_KIND:
        switch_assignment.verify(
            plan,
            read_call=read_call,
            read_object=evidence.read_object,
            check=evidence.check,
            readbacks=readbacks,
        )
    else:
        raise OperationContractError("INVALID_PREVIEW", f"Unknown verification plan kind {kind!r}.")
    outcome = _verification(
        operation,
        assertions,
        readbacks,
        success_status=success_status,
        verification_strength=verification_strength,
        business_state_verified=business_state_verified,
        verification_scope=plan.get("verification_scope") if plan.get("source_copy_live_fields") is True or kind == "blend-assignment" else None,
    )

    return _family_outcome(kind, plan, outcome)


def _family_outcome(kind, plan, outcome: VerificationResult) -> VerificationResult:
    if kind == "result-schema" and plan.get("uri") == PROFILER_ENABLE_DATA_URI:
        return operation_profiler.data_outcome(outcome)
    if kind == "blend-assignment" and not outcome.business_state_verified:
        return operation_blend_assignment.partial_outcome(outcome, plan)
    if kind == 'authoring-layout-reset-observation':
        return operation_authoring_layout.reset_outcome(outcome)
    if kind in {"history-scoped-effect", "history-result-schema-only"}:
        return operation_history.history_outcome(outcome, kind)
    if kind == 'console-project-process':
        return operation_project_files.process_outcome(outcome)
    if kind == "profiler-capture-artifact":
        return operation_profiler.capture_outcome(outcome, plan)
    if kind == 'tone-wav-artifact':
        return operation_tone.artifact_outcome(outcome, plan)
    if kind == "authoring-project-create":
        return operation_project_files.authoring_creation_outcome(outcome)
    if kind == "transport-action-state":
        return operation_transport.action_outcome(outcome)
    if kind == "log-channel-effect":
        return operation_log.channel_outcome(outcome, plan)
    if kind == "profiler-user-cursor":
        return operation_profiler.cursor_outcome(outcome)
    if kind == "remote-connection-state" and not outcome.business_state_verified:
        return operation_remote.unverified_outcome(outcome)
    return outcome
