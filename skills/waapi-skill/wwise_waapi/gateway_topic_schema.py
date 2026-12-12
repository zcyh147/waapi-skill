"""Offline Topic disclosure and version-specific subscription continuations."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .gateway_config import resolve_catalog_versions
from .gateway_connection import attach_gateway_session_context
from .gateway_contracts import (
    DEFAULT_TIMEOUT,
    MAX_TOPIC_SCHEMA_GATEWAY_RESULT_BYTES,
    TOPIC_STREAM_DEFAULT_IDLE_SECONDS,
)
from .gateway_encoding import gateway_json_document_size
from .gateway_topic_input import SOUNDBANK_GENERATED_TOPIC_URI
from .runtime_inspection_business_contracts import CONSOLE_LOG_OBSERVATION_POLICY
from .subscriptions import MAX_WAIT_EVENT_COUNT
from .topic_business import topic_business_contract


def describe_topic_schema(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    (version,) = resolve_catalog_versions(args, env=env)
    business = topic_business_contract(version, args.api)
    payload = {
        "contract": "waapi-skill.topic-business-envelope/v1",
        "ok": True,
        "status": "ok",
        "command": "topic-schema",
        "offline": True,
        "version": version,
        "topic": args.api,
        **({'native_log_observation_policy': dict(CONSOLE_LOG_OBSERVATION_POLICY)}
            if args.api == 'ak.wwise.core.log.itemAdded' else {}),
        "bounds": {
            "stdout_utf8_bytes": MAX_TOPIC_SCHEMA_GATEWAY_RESULT_BYTES,
        },
        "monitoring_policy": {
            "skill_event_limit": MAX_WAIT_EVENT_COUNT,
            "idle_default_seconds": TOPIC_STREAM_DEFAULT_IDLE_SECONDS,
            "idle_override": "--idle-timeout",
            "idle_disable": "--no-idle-timeout",
            "default_idle_applies": "without_total_timeout",
            "event_validation": "pinned_publish_schema_and_reachable_definitions_before_matching",
            "matching": {
                "objects": "recursive_subset",
                "arrays": "exact_length_and_position",
                "scalars": "json_equality_with_distinct_booleans",
                "duplicate_callbacks": "count_separately",
            },
            "completion_authority": "monitoring_outcome.target_completed",
            "partial_duration_or_idle_status": "stopped",
            "subscription_acknowledgement": "setup_only",
        },
        "continuation": {
            "subcommands": ["wait-topic", "stream-topic"],
            "default_input": "business",
            "contract_binding": {
                "flag": "--topic-contract-digest",
                "value": business.contract_digest,
                "copy_exactly": True,
            },
            "wait_argv_prefix": [
                "--timeout",
                "<positive-seconds>",
                "wait-topic",
                args.api,
                "--event-count",
                "<exact-count:1..64>",
                "--topic-contract-digest",
                business.contract_digest,
            ],
            "stream_argv_prefix": [
                "stream-topic",
                args.api,
                "--event-count",
                "<maximum-events:1..64>",
                "--topic-contract-digest",
                business.contract_digest,
            ],
            "business_fact_argv": {
                "topic_option": "--topic-option <field> <value>",
                "empty_topic_option": "--topic-option-empty <field>",
                "typed_topic_option": (
                    "--topic-option-as <field> "
                    "<value-choice-handle> <value>"
                ),
                "event_match": "--event-match <field> <value>",
                "empty_event_field": "--event-empty <field>",
                "typed_event_match": (
                    "--event-match-as <field> "
                    "<value-choice-handle> <value>"
                ),
                "event_row": (
                    "--event-row <collection> <comma-separated-indices> "
                    "<field> <value>"
                ),
                "typed_event_row": (
                    "--event-row-as <collection> <comma-separated-indices> "
                    "<field> <value-choice-handle> <value>"
                ),
                "empty_event_row": (
                    "--event-row-empty <collection> "
                    "<comma-separated-parent-indices-or-dash>"
                ),
                "exact_entry": (
                    "--event-entry <scope> <indices-or-dash> <exact-key> "
                    "<value>"
                ),
                "typed_exact_entry": (
                    "--event-entry-as <scope> <indices-or-dash> "
                    "<exact-key> <value-choice-handle> <value>"
                ),
                "empty_exact_entry": (
                    "--event-entry-empty <scope> <indices-or-dash> "
                    "<exact-key> <object|list>"
                ),
                "exact_entry_object": (
                    "--event-entry-object <scope> <indices-or-dash> "
                    "<exact-key> <field> <value>"
                ),
                "typed_exact_entry_object": (
                    "--event-entry-object-as <scope> <indices-or-dash> "
                    "<exact-key> <field> "
                    "<value-choice-handle> <value>"
                ),
                "exact_entry_row": (
                    "--event-entry-row <scope> <indices-or-dash> "
                    "<exact-key> <item-index> <field> <value>"
                ),
                "typed_exact_entry_row": (
                    "--event-entry-row-as <scope> <indices-or-dash> "
                    "<exact-key> <item-index> <field> "
                    "<value-choice-handle> <value>"
                ),
            },
            **(
                {
                    "business_shortcuts": {
                        "include_object_identity": "--include-object-identity",
                        "match_platform_name": (
                            "--match-platform-name <exact-name>"
                        ),
                        "match_soundbank_name": (
                            "--match-soundbank-name <exact-name>"
                        ),
                    }
                }
                if args.api == SOUNDBANK_GENERATED_TOPIC_URI
                else {}
            ),
            "value_choice_policy": {
                "choice_on_disclosure": {
                    "disclose_first": True,
                    "field_disclosure_source": "business_input",
                    "untyped_fact_forms_allowed": False,
                    "typed_fact_suffix": "-as",
                    "value_choice_handle": "copy_exactly_from_disclosure",
                }
            },
            "event_row_field_disclosure": (
                "topic-schema <topic-uri> --row <collection> "
                "--row-field-group <group>"
            ),
            "exact_entry_field_disclosure": (
                "topic-schema <topic-uri> --entry <scope>"
            ),
            "event_match_field_disclosure": (
                "topic-schema <topic-uri> --match-group <group>"
            ),
            "advanced_field_catalog": (
                "topic-schema <topic-uri> --catalog"
            ),
            "lifecycle": {
                "wait-topic": "bounded; unsubscribe",
                "stream-topic": (
                    "explicit event-count bound plus optional timeout; unsubscribe"
                ),
            },
        },
        "business_input": business.as_gateway_dict(
            selected_row=args.row,
            selected_entry=args.entry,
            selected_match_group=args.match_group,
            selected_row_field_group=args.row_field_group,
            include_catalog=(
                args.catalog
                or args.api != SOUNDBANK_GENERATED_TOPIC_URI
            ),
        ),
    }
    if args.api == SOUNDBANK_GENERATED_TOPIC_URI and not args.catalog:
        # Long-tail field tables already use explicit catalog/selection
        # disclosure. Keep their fact recipes beside those same views.
        facts = payload["continuation"]["business_fact_argv"]
        if args.row is None:
            for key in ("event_row", "typed_event_row", "empty_event_row"):
                facts.pop(key)
        if args.entry is None:
            for key in ("exact_entry", "typed_exact_entry", "empty_exact_entry",
                        "exact_entry_object", "typed_exact_entry_object",
                        "exact_entry_row", "typed_exact_entry_row"):
                facts.pop(key)
    if args.api in {"ak.wwise.ui.signal.click", "ak.wwise.ui.signal.toggle"}:
        payload["continuation"]["owned_signal_observation"] = {
            "model": "--signal-model <owned-model-resource>",
            "widget": "--signal-widget <owned-widget-key>",
            "binding": "configuration_host_build_session_project_and_active_model_parents",
            "filter": "gateway_derived_native_options_and_exact_callback_identity",
            "unbounded_monitor_scope_read_timeout_seconds": DEFAULT_TIMEOUT,
        }
        payload["continuation"]["business_fact_argv"] = {}
        payload["business_input"]["options"]["rows"] = []
        payload["business_input"]["event_match"]["rows"] = []
        payload["business_input"]["event_match_groups"]["rows"] = []
        payload["business_input"]["gateway_derived_identity_fields"] = ["handle-id", "widget-id"]
    final_payload = attach_gateway_session_context(
        payload,
        args=args,
        env=env,
    )
    observed = gateway_json_document_size(
        final_payload,
        stop_after_bytes=MAX_TOPIC_SCHEMA_GATEWAY_RESULT_BYTES,
    )
    if observed > MAX_TOPIC_SCHEMA_GATEWAY_RESULT_BYTES:
        raise ValueError(
            "Topic business schema exceeds its fixed 32 KiB public "
            "output ceiling"
        )
    return payload
