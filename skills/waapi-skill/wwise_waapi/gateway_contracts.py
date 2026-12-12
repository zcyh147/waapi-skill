"""Shared command sets, deadlines, evidence contracts and live Gateway bounds."""

from __future__ import annotations

OFFLINE_CATALOG_COMMANDS = frozenset(
    {
        "capabilities",
        "describe",
        "operations",
        "operation-schema",
        "request-schema",
        "request-map-container",
        "request-array-item",
        "topic-schema",
        "query-schema",
        "object-types",
    }
)
DEFAULT_HOST = "127.0.0.1"
DEFAULT_TIMEOUT = 10.0
DEFAULT_METADATA_DISCOVERY_TIMEOUT = 30.0
DEFAULT_TRANSACTION_TIMEOUT = 150.0
GET_INFO_URI = "ak.wwise.core.getInfo"
GET_PROJECT_INFO_URI = "ak.wwise.core.getProjectInfo"
OBJECT_GET_URI = "ak.wwise.core.object.get"
GET_SELECTED_URI = "ak.wwise.ui.getSelectedObjects"
ENV_HOST = "WWISE_WAAPI_HOST"
ENV_PORT = "WWISE_WAAPI_PORT"
ENV_VERSION = "WWISE_VERSION"
ENV_EVIDENCE_DIR = "WWISE_EVIDENCE_DIR"
OFFLINE_COMMANDS = OFFLINE_CATALOG_COMMANDS | frozenset(
    {
        "config-show",
        "config-set",
        "draft-start",
        "draft-start-undo-child",
        "draft-apply",
        "draft-add-media",
        "draft-business-configure",
        "draft-clear-object-list",
        "draft-declare-field-change",
        "draft-declare-import-batch",
        "draft-declare-object-change",
        "draft-declare-switch-assignment",
        "draft-declare-rtpc",
        "draft-declare-existing",
        "draft-declare-new",
        "draft-remove-declaration",
        "draft-revise-declaration",
        "draft-inspect",
        "draft-cancel",
        "transaction-show",
        "confirm",
        "reject",
    }
)
GATEWAY_RESULT_CONTRACT = "waapi-skill.gateway-result/v1"
TOPIC_STREAM_RECORD_CONTRACT = "waapi-skill.topic-stream/v1"
GATEWAY_DEADLINE_PROVENANCE = "waapi-skill.gateway-deadline/v1"
GATEWAY_RESULT_CEILING_PROVENANCE = "waapi-skill.gateway-live-result-json-ceiling/v1"
SUBSCRIPTION_CLEANUP_AFTER_RETRY = "unsubscribed_after_retry"
PROJECT_IDENTITY_FIELDS = ("id", "name", "path")
MAX_GATEWAY_RESULT_JSON_BYTES = 1024 * 1024
MAX_METADATA_DISCOVERY_GATEWAY_RESULT_BYTES = 32 * 1024
TOPIC_STREAM_DEFAULT_IDLE_SECONDS = 300.0
MAX_TOPIC_SCHEMA_GATEWAY_RESULT_BYTES = 32 * 1024
