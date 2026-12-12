"""Register versioned operations, strictly parse requests and bind lifecycle delegates."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from .authoring_model_business import MODEL_OPERATIONS, MODEL_READ_URI, validate_model_call, model_file_audit
from .authoring_layout import LAYOUT_READ_URIS
from .authoring_layout_business import LAYOUT_MUTATION_URIS, validate_layout_call

from .console_project_operations import PROJECT_FILE_URIS
from .canonical import canonical_json_bytes, canonical_sha256
from .runtime_inspection_business_contracts import (
    LOG_GET_URI,
    PROFILER_GET_CURSOR_TIME_URI,
    TRANSPORT_DESTROY_URI,
    TRANSPORT_GET_STATE_URI,
)
from .business_adapters import business_adapter
from .builders.identity import OBJECT_GET_URI
from .builders.metadata import (
    GET_PROPERTY_AND_REFERENCE_NAMES_URI,
    GET_PROPERTY_INFO_URI,
)
from .builders.debug_lua import (
    CLI_LUA_RESERVED_FIELDS,
    CORE_LUA_RESERVED_FIELDS,
    DebugLuaContractError,
    normalize_lua_wa_args,
    seal_inline_lua_source,
    seal_isolated_lua_file,
)
from .builders.schema import validate_semantic_payload, validate_resolved_semantic_payload
from .builders.switchcontainer import GET_ASSIGNMENTS_URI as SWITCHCONTAINER_GET_ASSIGNMENTS_URI
from . import (
    operation_debug,
    operation_delete,
    operation_guard,
    operation_import_contracts,
    operation_lua,
    operation_manifest_call,
    operation_object_create,
    operation_object_fields,
    operation_object_set,
    operation_object_text,
    operation_platform_link,
    operation_plugin_creation,
    operation_postconditions,
    operation_preparation,
    operation_rtpc,
    operation_soundbank_definition,
    operation_soundbank_external,
    operation_soundbank_generation,
    operation_soundbank_inclusions,
    operation_transfer,
    operation_ui_capture,
    operation_ui_command_workflow,
    operation_undo_group,
)
from .operation_preview import PREPARED_OPERATION_CONTRACT, PreparedOperation
from .operation_transport import _valid_transport_id
from .remote_transition import (
    DISCOVERY_URI as REMOTE_GET_AVAILABLE_CONSOLES_URI,
    STATUS_URI as REMOTE_GET_CONNECTION_STATUS_URI,
)
from .transport_action import LIST as TRANSPORT_GET_LIST_URI
from .operation_import_contracts import IMPORT_ITEM_OPTIONAL_FIELDS, IMPORT_ITEM_REQUIRED_FIELDS
from .operation_object_set import OBJECT_SET_IMPORT_VERSIONS
from .operation_field_metadata import (
    _non_empty_string,
    OBJECT_IS_PROPERTY_ENABLED_URI,
)
from .operation_identity import (
    _require_exact_keys,
    _validate_identity_payload_shape,
    IDENTITY_ARGUMENT_SCHEMA,
)
from .operation_languages import (
    _localize_waapi_file_path,
    GET_PROJECT_INFO_URI,
)
from .operation_object_reads import OBJECT_GET_TYPES_URI
from .operation_platform_link import OBJECT_IS_LINKED_URI
from .operation_plugin_creation import _raise_plugin_operation_error
from .operation_undo_group import (
    UNDO_GROUP_INNER_URIS_BY_VERSION as UNDO_GROUP_INNER_URIS_BY_VERSION,
    UNDO_GROUP_MAX_CALLS as UNDO_GROUP_MAX_CALLS,
    UNDO_GROUP_MAX_DISPLAY_NAME_LENGTH as UNDO_GROUP_MAX_DISPLAY_NAME_LENGTH,
)
from .operation_verification import (
    VERIFICATION_RESULT_CONTRACT,
    VerificationResult,
)
from . import operation_switch_assignment as switch_assignment
from .switch_assignment_business_contracts import SWITCH_ASSIGNMENT_BUSINESS_OPERATIONS
from .operation_contracts import (
    GET_INFO_URI,
    ROLE_VALIDATION_CONTRACT,
    OperationContractError,
    OperationRequest,
    ReadCall,
    _mapping_sequence,
    json_mapping as _json_mapping,
)
from .execution_contracts import ExecutionContractError, ExecutionContractRegistry
from .io_policy import IOPolicyError, validate_isolated_io
from .media_build_business_contracts import SOUNDBANK_GET_INCLUSIONS_URI
from .operation_import import (
    ImportContractError,
    normalize_auto_check_out_to_source_control,
)
from .operation_object import (
    ObjectCurveDescriptor,
    OBJECT_SET_REFERENCE_ARRAY_VERSIONS,
    DEFAULT_MAX_NODES,
    ObjectOperationContractError,
    normalize_object_forest,
    normalize_object_import,
    normalize_object_list_name,
    normalize_object_lists,
    normalize_property_descriptors,
    normalize_reference_descriptors,
    normalize_rtpc_descriptors,
    normalize_object_tree,
)
from .operation_plugin import (
    PluginOperationContractError,
    normalize_plugin_creation,
)
from .operation_ui_commands import (
    GET_COMMANDS_URI as UI_COMMAND_GET_COMMANDS_URI,
    LUA_COMMAND_VERSIONS as UI_COMMAND_LUA_VERSIONS,
    MAX_COMMANDS_PER_PLAN as UI_COMMAND_MAX_COMMANDS,
    USER_SUPPLIED_SOURCE_AUTHORITY as UI_COMMAND_SOURCE_AUTHORITY,
)
from .versions import SUPPORTED_WWISE_VERSION_KEYS
from .owned_control_inputs import OwnedControlInputDescriptor


OPERATION_REQUEST_CONTRACT = "waapi-skill.operation-request/v1"
INTERNAL_CANONICAL_INPUT_MODE = "internal_canonical"
COMPOSER_INPUT_MODE = "composer"
BUSINESS_DECLARATION_INPUT_MODE = "business_declaration"
INLINE_TYPED_INPUT_MODE = "inline_typed"
SUPPORTED_OPERATION_INPUT_MODES = frozenset(
    {
        INTERNAL_CANONICAL_INPUT_MODE,
        COMPOSER_INPUT_MODE,
        BUSINESS_DECLARATION_INPUT_MODE,
        INLINE_TYPED_INPUT_MODE,
    }
)
CLI_CONVERT_EXTERNAL_SOURCE_URI = "ak.wwise.cli.convertExternalSource"
AUTHORING_AUDIO_CONVERT_URI = "ak.wwise.core.audio.convert"
PACKAGED_TRANSACTION_READBACK_URIS = frozenset({MODEL_READ_URI}) | (LAYOUT_READ_URIS - {'ak.wwise.ui.layout.getViewHandle'}) | frozenset(
    {
        OBJECT_GET_URI,
        OBJECT_GET_TYPES_URI,
        OBJECT_IS_LINKED_URI,
        OBJECT_IS_PROPERTY_ENABLED_URI,
        GET_INFO_URI,
        GET_PROJECT_INFO_URI,
        GET_PROPERTY_AND_REFERENCE_NAMES_URI,
        GET_PROPERTY_INFO_URI,
        SOUNDBANK_GET_INCLUSIONS_URI,
        SWITCHCONTAINER_GET_ASSIGNMENTS_URI,
        "ak.wwise.core.blendContainer.getAssignments",
        REMOTE_GET_CONNECTION_STATUS_URI,
        REMOTE_GET_AVAILABLE_CONSOLES_URI,
        TRANSPORT_GET_LIST_URI,
        TRANSPORT_GET_STATE_URI,
        PROFILER_GET_CURSOR_TIME_URI,
        LOG_GET_URI,
        "ak.soundengine.getState",
        "ak.soundengine.getSwitch",
        UI_COMMAND_GET_COMMANDS_URI,
    }
)
OBJECT_DEDICATED_LIST_NAMES = frozenset({"effects", "rtpc"})

FORBIDDEN_MODEL_AUTHORED_COMMAND_FIELDS: Mapping[str, frozenset[str]] = {
    "ak.wwise.cli.generateSoundbank": frozenset(
        {
            "custom-global-closing-cmd",
            "custom-global-opening-cmd",
            "custom-post-gen-cmd",
            "custom-pre-gen-cmd",
        }
    ),
    "ak.wwise.cli.tabDelimitedImport": frozenset(
        {
            "custom-global-closing-cmd",
            "custom-global-opening-cmd",
        }
    ),
}


@dataclass(frozen=True, slots=True)
class OperationInputModeLane:
    """One explicit normal model-input choice for an operation/version lane.

    Lanes intentionally remain a sequence until validation.  A mapping would
    silently discard duplicate operation/version declarations before the
    Registry could reject them.
    """

    operation: str
    version: str
    input_mode: str


@dataclass(frozen=True, slots=True)
class OperationSpec:
    name: str
    uri: str
    family: str
    summary: str
    required_arguments: tuple[str, ...]
    optional_arguments: tuple[str, ...] = ()
    argument_contract: Mapping[str, Any] = field(default_factory=dict)
    identity_arguments: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    implemented: bool = True
    boundary: str | None = None
    supported_versions: tuple[str, ...] = SUPPORTED_WWISE_VERSION_KEYS
    selection_guidance: Mapping[str, Any] = field(default_factory=dict)
    parent_child_contract: Mapping[str, frozenset[str]] = field(
        default_factory=dict
    )
    file_read_policy: str | None = None
    next_step: str | None = None
    preview_owns: tuple[str, ...] = ()

    def as_compact_dict(self) -> dict[str, Any]:
        """Return the stable public inventory row without nested schemas."""

        return {
            "name": self.name,
            "uri": self.uri,
            "family": self.family,
            "summary": self.summary,
            "implemented": self.implemented,
            "boundary": self.boundary,
            "supported_versions": list(self.supported_versions),
            "required_arguments": list(self.required_arguments),
            "optional_arguments": list(self.optional_arguments),
        }

    def as_dict(self, *, version: str | None = None) -> dict[str, Any]:
        result = {
            "name": self.name,
            "uri": self.uri,
            "family": self.family,
            "summary": self.summary,
            "request_contract": OPERATION_REQUEST_CONTRACT,
            "required_arguments": list(self.required_arguments),
            "optional_arguments": list(self.optional_arguments),
            "additional_properties": False,
            "implemented": self.implemented,
            "boundary": self.boundary,
            "supported_versions": list(self.supported_versions),
            "argument_contract": _operation_argument_contract(
                self.name,
                self.argument_contract,
                version=version,
            ),
            "constraints": list(self.constraints),
        }
        if version is not None and version in self.supported_versions:
            result["input_mode"] = operation_input_mode(self.name, version)
        elif version is None:
            result["input_modes_by_version"] = operation_input_modes_by_version(
                self.name
            )
        if self.file_read_policy is not None:
            result["file_read_policy"] = self.file_read_policy
        if self.next_step is not None:
            result["next_step"] = self.next_step
        if self.preview_owns:
            result["preview_owns"] = list(self.preview_owns)
        if self.selection_guidance:
            result["selection_guidance"] = _json_mapping(self.selection_guidance)
        if self.parent_child_contract:
            result["parent_child_contract"] = {
                parent_type: sorted(child_types)
                for parent_type, child_types in sorted(
                    self.parent_child_contract.items()
                )
            }
        if self.identity_arguments:
            result["identity_contract"] = {
                "one_of": [
                    "id",
                    "path",
                    "exact-type-name",
                    "direct-child",
                    "scoped-name",
                ],
                "argument_fields": list(self.identity_arguments),
                "runtime_live_resolution_required": True,
                "exact_selector_goes_directly_to_preview": True,
                "separate_query_object_required": False,
                "separate_query_object_rule": (
                    "Do not query merely to translate an already exact id, "
                    "complete path, exact-type-name, direct-child, or "
                    "scoped-name selector; preview performs live resolution, "
                    "uniqueness, type, and parent checks. Query first only "
                    "when the user's target cannot yet be expressed by one "
                    "closed selector."
                ),
                "caller_rows_allowed": False,
            }
        return result


# Positive contract for dedicated operations whose adapters bind paths on the
# gateway machine. Generic ``waapi.call`` locality is derived separately from
# its versioned ``isolated_transaction`` execution route. Conditional UI
# descriptor paths and ``object.set`` import branches remain request-shaped and
# are classified by the locality module.
LOCAL_FILESYSTEM_OPERATION_ROLES: Mapping[str, tuple[str, ...]] = {
    "audio.import": (
        "arguments.imports[].audio_file",
        "live_project_files",
    ),
    "audio.importTabDelimited": (
        "arguments.import_file",
        "tab_file_audio_sources",
        "live_project_files",
    ),
    "lua.executeCliFile": (
        "arguments.io_root",
        "arguments.script_file",
    ),
    "lua.executeCoreFile": (
        "arguments.io_root",
        "arguments.script_file",
    ),
    "lua.executeCoreInline": ("arguments.io_root",),
    "soundbank.convertExternalSources": (
        "arguments.io_root",
        "arguments.sources[].input",
        "arguments.sources[].output",
    ),
    "soundbank.generate": (
        "arguments.io_root",
        "generated_artifacts",
        "live_project_path",
    ),
    "soundbank.processDefinitionFiles": (
        "arguments.files[]",
        "arguments.io_root",
        "live_project_path",
    ),
}
CONDITIONAL_LOCAL_FILESYSTEM_OPERATIONS = frozenset(
    {
        "object.set",
        "ui.commands.execute",
        "ui.commands.register",
        "ui.commands.unregister",
    }
)
DYNAMIC_LOCAL_FILESYSTEM_OPERATIONS = frozenset({"waapi.call"})
NO_LOCAL_FILESYSTEM_OPERATIONS = frozenset(
    {
        "debug.restartWaapiServers",
        "debug.setAsserts",
        "debug.setAutomationMode",
        "debug.testAssert",
        "debug.testCrash",
        "object.copy",
        "object.create",
        "object.createPlugin",
        "object.delete",
        "object.move",
        "object.setLinked",
        "object.setName",
        "object.setNotes",
        "object.setProperty",
        "object.setRTPC",
        "object.setReference",
        "soundbank.setInclusions",
        "switchContainer.addAssignment",
        "switchContainer.removeAssignment",
        "ui.captureScreen",
        "waapi.undoGroup",
    }
)


OPERATION_SPECS: Mapping[str, OperationSpec] = {
    **operation_undo_group.operation_specs(OperationSpec),
    **operation_manifest_call.operation_specs(OperationSpec),
    **operation_import_contracts.operation_specs(OperationSpec),
    **operation_object_create.operation_specs(OperationSpec),
    **operation_delete.operation_specs(OperationSpec),
    **operation_object_text.operation_specs(OperationSpec),
    **operation_object_fields.operation_specs(OperationSpec),
    **operation_platform_link.operation_specs(OperationSpec),
    **operation_plugin_creation.operation_specs(OperationSpec),
    **operation_rtpc.operation_specs(OperationSpec),
    **operation_object_set.operation_specs(OperationSpec),
    **operation_lua.operation_specs(OperationSpec),
    **operation_debug.operation_specs(OperationSpec),
    **operation_ui_command_workflow.operation_specs(OperationSpec),
    **operation_ui_capture.operation_specs(OperationSpec),
    **operation_transfer.operation_specs(OperationSpec),
    **operation_soundbank_inclusions.operation_specs(OperationSpec),
    **operation_soundbank_generation.operation_specs(OperationSpec),
    **operation_soundbank_external.operation_specs(OperationSpec),
    **operation_soundbank_definition.operation_specs(OperationSpec),
    **switch_assignment.operation_specs(OperationSpec, IDENTITY_ARGUMENT_SCHEMA),
}


_OPERATION_INPUT_MODE_DECLARATIONS: tuple[
    tuple[str, tuple[str, ...], str], ...
] = (
    ("audio.import", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("audio.importTabDelimited", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("debug.restartWaapiServers", ("2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("debug.setAsserts", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("debug.setAutomationMode", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("debug.testAssert", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("debug.testCrash", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("lua.executeCliFile", ("2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("lua.executeCoreFile", ("2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("lua.executeCoreInline", ("2025.1",), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.copy", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.create", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.createPlugin", ("2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.delete", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.move", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.set", ("2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setLinked", ("2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setName", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setNotes", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setProperty", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setRTPC", ("2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setReference", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("soundbank.convertExternalSources", ("2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("soundbank.generate", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("soundbank.processDefinitionFiles", ("2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("soundbank.setInclusions", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("switchContainer.addAssignment", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("switchContainer.removeAssignment", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("ui.captureScreen", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("ui.commands.execute", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("ui.commands.register", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("ui.commands.unregister", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("waapi.call", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), INTERNAL_CANONICAL_INPUT_MODE),
    ("waapi.undoGroup", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
)

OPERATION_INPUT_MODE_LANES: tuple[OperationInputModeLane, ...] = tuple(
    OperationInputModeLane(
        operation=operation,
        version=version,
        input_mode=input_mode,
    )
    for operation, versions, input_mode in _OPERATION_INPUT_MODE_DECLARATIONS
    for version in versions
)


def validate_operation_input_mode_lanes(
    lanes: Sequence[OperationInputModeLane],
) -> None:
    """Require exactly one reviewed normal input mode for every Registry lane."""

    expected = {
        (spec.name, version)
        for spec in OPERATION_SPECS.values()
        for version in spec.supported_versions
    }
    observed: set[tuple[str, str]] = set()
    for lane in lanes:
        if not isinstance(lane, OperationInputModeLane):
            raise OperationContractError(
                "INVALID_INPUT_MODE_REGISTRY",
                "operation input mode lanes must use OperationInputModeLane records.",
            )
        spec = OPERATION_SPECS.get(lane.operation)
        if spec is None:
            raise OperationContractError(
                "INVALID_INPUT_MODE_REGISTRY",
                f"operation input mode lane names unknown operation {lane.operation!r}.",
            )
        if lane.version not in spec.supported_versions:
            raise OperationContractError(
                "INVALID_INPUT_MODE_REGISTRY",
                "operation input mode registry contains an unsupported version lane: "
                f"{lane.operation!r} {lane.version!r}.",
            )
        if lane.input_mode not in SUPPORTED_OPERATION_INPUT_MODES:
            raise OperationContractError(
                "INVALID_INPUT_MODE_REGISTRY",
                f"operation input mode registry contains unknown input mode {lane.input_mode!r}.",
            )
        key = (lane.operation, lane.version)
        if key in observed:
            raise OperationContractError(
                "INVALID_INPUT_MODE_REGISTRY",
                "operation input mode registry contains a duplicate lane: "
                f"{lane.operation!r} {lane.version!r}.",
            )
        observed.add(key)
    missing = sorted(expected - observed)
    if missing:
        raise OperationContractError(
            "INVALID_INPUT_MODE_REGISTRY",
            "operation input mode registry has missing supported lanes.",
            details={"missing": [list(item) for item in missing]},
        )


def _operation_input_mode_index(
    lanes: Sequence[OperationInputModeLane],
) -> dict[tuple[str, str], str]:
    validate_operation_input_mode_lanes(lanes)
    return {
        (lane.operation, lane.version): lane.input_mode
        for lane in lanes
    }


def operation_input_mode(name: str, version: str) -> str:
    """Return the sole normal input mode for one exact operation/version key."""

    spec = OPERATION_SPECS.get(name)
    if spec is None:
        try:
            business_adapter(name).contract(version)
        except (KeyError, ValueError) as exc:
            raise OperationContractError(
                "UNKNOWN_OPERATION",
                f"Unknown closed operation {name!r}.",
                details={"operation": name, "supported": sorted(OPERATION_SPECS)},
            ) from exc
        return BUSINESS_DECLARATION_INPUT_MODE
    if version not in spec.supported_versions:
        raise OperationContractError(
            "UNAVAILABLE_IN_VERSION",
            f"{name} is not reflected for Wwise {version}.",
            details={
                "operation": name,
                "version": version,
                "supported_versions": list(spec.supported_versions),
            },
        )
    return _operation_input_mode_index(OPERATION_INPUT_MODE_LANES)[(name, version)]


def operation_uses_business_declaration(name: str, version: str) -> bool:
    """Return whether one named or reviewed native lane has a deep Adapter."""

    spec = OPERATION_SPECS.get(name)
    if spec is None:
        try:
            business_adapter(name).contract(version)
        except (KeyError, ValueError):
            return False
        return True
    if version not in spec.supported_versions:
        return False
    uses_business_declaration = (
        operation_input_mode(name, version) == BUSINESS_DECLARATION_INPUT_MODE
    )
    if uses_business_declaration:
        try:
            business_adapter(name)
        except KeyError as exc:  # pragma: no cover - Registry validation invariant
            raise OperationContractError(
                "BUSINESS_ADAPTER_UNAVAILABLE",
                f"{name} has no reviewed Business Declaration Adapter.",
            ) from exc
    return uses_business_declaration


def audio_import_business_contract(version: str) -> dict[str, Any]:
    """Publish Registry-owned audio.import business shape and safety metadata."""

    if operation_input_mode("audio.import", version) != BUSINESS_DECLARATION_INPUT_MODE:
        raise OperationContractError(
            "OPERATION_INPUT_MODE_INVALID",
            "audio.import does not expose the business declaration input mode.",
        )
    return business_adapter("audio.import").contract(version)


def operation_business_contract(name: str, version: str) -> dict[str, Any]:
    """Publish the Adapter-owned business contract for one exact lane."""

    if name not in OPERATION_SPECS:
        try:
            return business_adapter(name).contract(version)
        except (KeyError, ValueError) as exc:
            raise OperationContractError(
                "BUSINESS_ADAPTER_UNAVAILABLE",
                f"{name} has no reviewed Business Declaration Adapter.",
            ) from exc
    if operation_input_mode(name, version) != BUSINESS_DECLARATION_INPUT_MODE:
        raise OperationContractError(
            "OPERATION_INPUT_MODE_INVALID",
            f"{name} does not expose the business declaration input mode.",
        )
    try:
        return business_adapter(name).contract(version)
    except KeyError as exc:  # pragma: no cover - input-mode Registry invariant
        raise OperationContractError(
            "BUSINESS_ADAPTER_UNAVAILABLE",
            f"{name} has no reviewed Business Declaration Adapter.",
        ) from exc


def operation_input_modes_by_version(name: str) -> dict[str, str]:
    """Project one operation's unique normal lane for every supported version."""

    spec = describe_operation(name)
    index = _operation_input_mode_index(OPERATION_INPUT_MODE_LANES)
    return {
        version: index[(name, version)]
        for version in spec.supported_versions
    }


validate_operation_input_mode_lanes(OPERATION_INPUT_MODE_LANES)


def list_operation_specs() -> tuple[OperationSpec, ...]:
    return tuple(OPERATION_SPECS[name] for name in sorted(OPERATION_SPECS))


def describe_operation(name: str) -> OperationSpec:
    try:
        return OPERATION_SPECS[name]
    except KeyError as exc:
        raise OperationContractError(
            "UNKNOWN_OPERATION",
            f"Unknown closed operation {name!r}.",
            details={"operation": name, "supported": sorted(OPERATION_SPECS)},
        ) from exc


def existing_reference_source_business_kind(
    operation: str, version: str, live_type: str,
) -> str | None:
    """Comparison noun for the named reference operation's existing source.

    The five pinned object-type indexes reflect MusicStinger (class 2490384).
    It is a native embedded-object class, not a creatable
    SemanticKind. This fact classifies an already singleton-bound source;
    it grants neither reference availability nor metadata/value authority.
    """
    if (operation == "object.setReference"
            and version in {"2021.1", "2022.1", "2023.1", "2024.1", "2025.1"}
            and version in OPERATION_SPECS[operation].supported_versions
            and live_type == "MusicStinger"):
        return "music-stinger"
    return None


def operation_request_machine_contract(name: str, version: str) -> dict[str, Any]:
    """Return the versioned machine contract that governs request validity.

    Human summaries and routing guidance are deliberately excluded: editing
    prose must not invalidate an otherwise unchanged Operation Draft.  Fields
    that affect accepted request values, identities, file policy, or Preview
    ownership remain bound into the contract.
    """

    spec = describe_operation(name)
    if version not in SUPPORTED_WWISE_VERSION_KEYS:
        raise OperationContractError(
            "UNSUPPORTED_VERSION",
            f"Unsupported Wwise version {version!r}.",
            details={"supported_versions": list(SUPPORTED_WWISE_VERSION_KEYS)},
        )
    if version not in spec.supported_versions:
        raise OperationContractError(
            "UNAVAILABLE_IN_VERSION",
            f"{name} is not reflected for Wwise {version}.",
            details={
                "operation": name,
                "version": version,
                "supported_versions": list(spec.supported_versions),
            },
        )
    if not spec.implemented:
        raise OperationContractError(
            "OPERATION_BOUNDARY",
            f"{name} does not yet have a closed executable verifier.",
            details={"operation": name, "boundary": spec.boundary},
        )
    constraints = list(spec.constraints)
    if name == "audio.importTabDelimited" and version == "2025.1":
        constraints.append("WwiseConsole 2025.1.7 build 9143 blocks GUID Object Path TSV cells before preview and execution: retained native evidence interpreted them as literal object names and created unintended objects; other host/version GUID semantics remain unproven pending scope decision")
        constraints.append("WwiseConsole 2025.1.7 build 9143 blocks combined localized existing-owner fields/media rows reusing an existing language Source: both shared and distinct Source-path native configurations added an extra Source despite correct fields and copied bytes; preparation and prewrite checks enforce this observed host boundary, not an API-absence claim or proven cause; owner-only, pure-media and other-host forms retain their existing boundaries")
    if name == "audio.importTabDelimited":
        constraints.append("localized typed Sound Voice owner-only rows support createNew/useExisting/replaceExisting with live metadata-proven fields; create/replace require explicit prerequisite columns and replacement retires the complete old GUID subtree, while existing useExisting may retain satisfied prerequisites and preserves Source identities and files; localized existing-owner regular or bounded inline WAV media binds the exact selected-language Source and preserves other Source files; combined owner-field/media rows retain the exact observed-host guard and table bytes are never rewritten")
    return {
        "additional_properties": False,
        "argument_contract": _operation_argument_contract(
            spec.name,
            spec.argument_contract,
            version=version,
        ),
        "constraints": constraints,
        "contract": "waapi-skill.operation-request-schema/v1",
        "file_read_policy": spec.file_read_policy,
        "identity_arguments": list(spec.identity_arguments),
        "operation": spec.name,
        "optional_arguments": list(spec.optional_arguments),
        "parent_child_contract": {
            parent_type: sorted(child_types)
            for parent_type, child_types in sorted(spec.parent_child_contract.items())
        },
        "preview_owns": list(spec.preview_owns),
        "request_contract": OPERATION_REQUEST_CONTRACT,
        "required_arguments": list(spec.required_arguments),
        "version": version,
    }


def operation_request_schema_digest(name: str, version: str) -> str:
    """Bind one Draft to the exact Registry-owned request machine contract."""

    return canonical_sha256(operation_request_machine_contract(name, version))


def validate_operation_identity_fragment(
    operation: str,
    version: str,
    *,
    role: str,
    payload: Any,
) -> dict[str, Any]:
    """Validate one typed identity through an exact Registry operation lane."""

    machine = operation_request_machine_contract(operation, version)
    if role not in machine["identity_arguments"]:
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role!r} is not an identity argument for {operation!r}.",
        )
    try:
        descriptors = normalize_reference_descriptors(
            [{"name": role, "target": payload}],
            request_path=f"$.arguments.{role}",
        )
    except ObjectOperationContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    if len(descriptors) != 1:  # pragma: no cover - normalizer invariant
        raise RuntimeError("one operation identity fragment did not normalize once")
    return descriptors[0].target.as_dict()


def parse_operation_request(payload: Mapping[str, Any], *, expected_version: str | None = None) -> OperationRequest:
    if not isinstance(payload, Mapping):
        raise OperationContractError("INVALID_REQUEST", "Operation request must be a JSON object.")
    _require_exact_keys(payload, required=("contract", "version", "operation", "arguments"), context="request")
    if payload.get("contract") != OPERATION_REQUEST_CONTRACT:
        raise OperationContractError(
            "INVALID_CONTRACT",
            f"contract must be {OPERATION_REQUEST_CONTRACT!r}.",
            details={"actual": payload.get("contract")},
        )
    version = payload.get("version")
    if version not in SUPPORTED_WWISE_VERSION_KEYS:
        raise OperationContractError(
            "UNSUPPORTED_VERSION",
            f"Unsupported Wwise version {version!r}.",
            details={"supported_versions": list(SUPPORTED_WWISE_VERSION_KEYS)},
        )
    if expected_version is not None and version != expected_version:
        raise OperationContractError(
            "VERSION_MISMATCH",
            f"Operation request is for {version}, but live Wwise is {expected_version}.",
            details={"request_version": version, "live_version": expected_version},
        )
    operation = payload.get("operation")
    if not isinstance(operation, str):
        raise OperationContractError("INVALID_REQUEST", "operation must be a string.")
    spec = describe_operation(operation)
    if version not in spec.supported_versions:
        raise OperationContractError(
            "UNAVAILABLE_IN_VERSION",
            f"{operation} is not reflected for Wwise {version}.",
            details={"operation": operation, "version": version, "supported_versions": list(spec.supported_versions)},
        )
    if not spec.implemented:
        raise OperationContractError(
            "OPERATION_BOUNDARY",
            f"{operation} does not yet have a closed executable verifier.",
            details={"operation": operation, "boundary": spec.boundary},
        )
    arguments = payload.get("arguments")
    if not isinstance(arguments, Mapping):
        raise OperationContractError("INVALID_REQUEST", "arguments must be a JSON object.")
    _require_exact_keys(arguments, required=spec.required_arguments, optional=spec.optional_arguments, context=operation)
    if "voice_source_staging" in arguments:
        from .voice_source_staging import validate_request
        validate_request(operation, str(version), arguments)
    _validate_nested_request_shape(operation, arguments, version=str(version))
    if operation == "waapi.call":
        _public_call_arguments(str(version), arguments)
    elif operation == "waapi.undoGroup":
        build_undo_group_execution_plan(str(version), arguments)
    return OperationRequest(OPERATION_REQUEST_CONTRACT, str(version), operation, dict(arguments))


def build_undo_group_execution_plan(
    version: str,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the exact immutable same-connection Undo Group call plan."""

    return operation_undo_group.execution_plan(version, arguments, parse_child=_parse_undo_child)


def _parse_undo_child(raw_child_binding, *, version, index):
    validation = None
    if not isinstance(raw_child_binding, Mapping):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"waapi.undoGroup calls[{index}] must be a JSON object.",
        )
    _require_exact_keys(
        raw_child_binding,
        required=("schema_digest", "request"),
        context=f"waapi.undoGroup calls[{index}]",
    )
    child_payload = raw_child_binding.get("request")
    if not isinstance(child_payload, Mapping):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"waapi.undoGroup calls[{index}].request must be an object.",
        )
    child = parse_operation_request(child_payload, expected_version=version)
    if child.operation == "waapi.undoGroup":
        raise OperationContractError(
            "UNDO_GROUP_INNER_NOT_ALLOWED",
            "Nested Undo Group child calls are not allowed.",
            details={"index": index},
        )
    if child.operation == "waapi.call":
        api_value = child.arguments.get("api")
        if not isinstance(api_value, str):
            raise OperationContractError(
                "INVALID_ARGUMENT", "Undo Group waapi.call child lacks its API."
            )
        from .typed_requests import request_contract

        expected_child_schema_digest = request_contract(
            version, api_value
        ).schema_digest
        api, args, options, _execution_contract = _public_call_arguments(
            version, child.arguments
        )
        validation = validate_semantic_payload(
            api, args, options, version=version
        )
    else:
        child_spec = describe_operation(child.operation)
        api = child_spec.uri
        from .typed_operations import compound_child_request_contract

        expected_child_schema_digest = compound_child_request_contract(
            child.operation, version
        ).schema_digest
        # Dedicated children retain their closed semantic arguments here;
        # live preparation below resolves them to the exact native call.
        args = {}
        options = {}
    if raw_child_binding.get("schema_digest") != expected_child_schema_digest:
        raise OperationContractError(
            "UNDO_GROUP_CHILD_SCHEMA_MISMATCH",
            "Undo Group child schema digest is stale or belongs to another contract.",
            details={"index": index, "operation": child.operation},
        )
    return child, expected_child_schema_digest, api, args, options, validation


def _public_call_arguments(
    version: str,
    arguments: Mapping[str, Any],
) -> tuple[str, Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]]:
    api = arguments.get("api")
    if not isinstance(api, str) or not api.startswith("ak."):
        raise OperationContractError("INVALID_ARGUMENT", "waapi.call api must be a reflected ak.* URI.")
    raw_args = arguments.get("args", {})
    raw_options = arguments.get("options", {})
    if not isinstance(raw_args, Mapping) or not isinstance(raw_options, Mapping):
        raise OperationContractError("INVALID_ARGUMENT", "waapi.call args and options must be JSON objects.")
    try:
        from .authoring_core_manifest import requires_core_supplement

        registry = ExecutionContractRegistry()
        contract = (registry.authoring_ui_describe(version, api)
                    if requires_core_supplement(version, api) or api in LAYOUT_MUTATION_URIS | MODEL_OPERATIONS else registry.describe(version, api))
    except ExecutionContractError as exc:
        raise OperationContractError(
            "UNAVAILABLE_IN_VERSION",
            str(exc),
            details={"api": api, "version": version},
        ) from exc
    if contract.route == "compound_transaction_member":
        raise OperationContractError(
            "UNDO_GROUP_COMPOSITE_REQUIRED",
            f"{api!r} is session-scoped and cannot execute as an independent waapi.call transaction; use waapi.undoGroup.",
            details={
                "api": api,
                "version": version,
                "required_operation": "waapi.undoGroup",
                "route": contract.route,
            },
        )
    dedicated_operations = sorted(
        spec.name
        for spec in OPERATION_SPECS.values()
        if spec.name not in {"waapi.call", "waapi.undoGroup"}
        and spec.implemented
        and spec.uri == api
        and version in spec.supported_versions
    )
    if dedicated_operations:
        raise OperationContractError(
            "DEDICATED_OPERATION_REQUIRED",
            f"{api!r} has a packaged dedicated operation and cannot be called through waapi.call.",
            details={
                "api": api,
                "version": version,
                "required_operations": dedicated_operations,
            },
        )
    allowed_routes = {"transaction", "managed_transaction", "isolated_transaction"}
    if contract.route not in allowed_routes:
        raise OperationContractError(
            "PUBLIC_ROUTE_MISMATCH",
            f"waapi.call transaction cannot execute {api!r} through route {contract.route!r}.",
            details={
                "api": api,
                "version": version,
                "route": contract.route,
                "gateway_commands": list(contract.gateway_commands),
            },
        )
    forbidden_fields = FORBIDDEN_MODEL_AUTHORED_COMMAND_FIELDS.get(api, frozenset())
    supplied_forbidden = tuple(sorted(field for field in forbidden_fields if field in raw_args))
    if supplied_forbidden:
        raise OperationContractError(
            "MODEL_AUTHORED_COMMAND_BLOCKED",
            "Packaged waapi.call does not accept custom command-line hooks.",
            details={"api": api, "fields": list(supplied_forbidden)},
        )
    if api in MODEL_OPERATIONS:
        try:
            validate_model_call(version, api, raw_args, raw_options, arguments.get("model_binding"))
        except ValueError as exc:
            raise OperationContractError("INVALID_AUTHORING_RESOURCE_BINDING", str(exc)) from exc
    elif "model_binding" in arguments:
        raise OperationContractError("INVALID_ARGUMENT", "Authoring resource binding belongs only to its closed operations")
    if api in LAYOUT_MUTATION_URIS:
        try:
            validate_layout_call(version, api, raw_args, raw_options, arguments.get('layout_binding'))
        except ValueError as exc:
            raise OperationContractError('INVALID_LAYOUT_BUSINESS_BINDING', str(exc)) from exc
    elif 'layout_binding' in arguments:
        raise OperationContractError('INVALID_ARGUMENT', 'Layout binding is reserved for closed Authoring layout operations')
    validation = validate_semantic_payload(api, raw_args, raw_options, version=version,
        authoring_ui_profile=api in LAYOUT_MUTATION_URIS | MODEL_OPERATIONS)
    if api in PROJECT_FILE_URIS:
        validation = validate_resolved_semantic_payload(api, raw_args, raw_options, version=version)
    from .edit_history_contracts import HISTORY_VERSIONS
    if api in HISTORY_VERSIONS:
        from .edit_history_business import validate_history_binding, validate_history_reference, REFERENCE_CONTRACT
        try:
            binding = arguments.get("history_binding")
            if isinstance(binding, Mapping) and binding.get("contract") == REFERENCE_CONTRACT:
                validate_history_reference(api, version, binding)
            else:
                validate_history_binding(api, version, binding)
            if raw_args != {} or raw_options != {}:
                raise ValueError("Latest-history actions accept only the sealed empty native request")
        except ValueError as exc:
            raise OperationContractError("HISTORY_EXPECTATION_REQUIRED", str(exc)) from exc
    elif "history_binding" in arguments:
        raise OperationContractError("INVALID_ARGUMENT", "History expectation belongs only to standalone undo/redo")
    provider_binding = arguments.get("provider_profile_binding")
    if api == "ak.wwise.core.sourceControl.setProvider":
        from .source_control_profiles import validate_binding
        try:
            bound = validate_binding(provider_binding)
            if raw_args != {"provider": bound["provider"]} or raw_options != {}:
                raise ValueError("Protected provider call accepts only its sealed public provider intent")
        except ValueError as exc:
            raise OperationContractError("SOURCE_CONTROL_PROFILE_PROOF_REQUIRED", str(exc)) from exc
    elif provider_binding is not None:
        raise OperationContractError("INVALID_ARGUMENT", "Provider profile proof belongs only to setProvider")
    source_control_binding = arguments.get("source_control_binding")
    if source_control_binding is not None:
        from .source_control_object_files import validate_object_file_binding
        try:
            bound_files = validate_object_file_binding(api, source_control_binding)
            native_files = raw_args.get("files", [])
            if "moves" in source_control_binding:
                from .source_control_object_moves import validate_move_binding
                pairs = validate_move_binding(source_control_binding, bound_files)
                native_pairs = list(zip(native_files, raw_args.get("newFiles", [])))
                if any(pair not in native_pairs for pair in pairs):
                    raise ValueError("A bound move row is not present in the sealed native source/destination pairs")
            else:
                for row in bound_files:
                    path = str(Path(_localize_waapi_file_path(row["file_path"], field="source-control bound file path")).resolve(strict=False))
                    if path not in native_files:
                        raise ValueError("A bound object file is not present in the sealed native file scope")
        except ValueError as exc:
            raise OperationContractError("SOURCE_CONTROL_OBJECT_FILE_BINDING_INVALID", str(exc)) from exc
    result_projection = arguments.get("result_projection")
    if result_projection is not None:
        if api != "ak.wwise.core.sourceControl.getSourceFiles":
            raise OperationContractError(
                "RESULT_PROJECTION_NOT_APPLICABLE",
                "waapi.call result_projection is owned only by the closed source-file listing route.",
                details={"api": api},
            )
        if (
            not isinstance(result_projection, Mapping)
            or set(result_projection) != {"kind", "max_results"}
            or result_projection.get("kind") != "source-control-files"
            or isinstance(result_projection.get("max_results"), bool)
            or not isinstance(result_projection.get("max_results"), int)
            or not 1 <= int(result_projection["max_results"]) <= 1_000
        ):
            raise OperationContractError(
                "INVALID_RESULT_PROJECTION",
                "source-control file projection requires kind and max_results from 1 to 1000.",
                details={"api": api},
            )
    _enforce_versioned_public_call_boundaries(
        version=version,
        api=api,
        args=raw_args,
    )
    if api == TRANSPORT_DESTROY_URI and not _valid_transport_id(raw_args.get("transport")):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "ak.wwise.core.transport.destroy requires a uint32 transport ID.",
            details={"api": api, "transport": raw_args.get("transport")},
        )
    io_root = arguments.get("io_root")
    if io_root is not None and not isinstance(io_root, str):
        raise OperationContractError("INVALID_ARGUMENT", "waapi.call io_root must be an absolute path string.")
    io_audit: Mapping[str, Any] | None = None
    if contract.route == "isolated_transaction":
        try:
            io_audit = validate_isolated_io(
                version=version,
                uri=api,
                args=raw_args,
                options=raw_options,
                io_root=io_root,
            ).as_dict()
        except IOPolicyError as exc:
            raise OperationContractError(
                exc.error_code,
                str(exc),
                details={"io_policy": exc.as_dict()},
            ) from exc
    elif io_root is not None:
        raise OperationContractError(
            "IO_ROOT_NOT_APPLICABLE",
            "waapi.call io_root is accepted only for isolated_transaction routes.",
            details={"api": api, "version": version, "route": contract.route},
        )
    if api == 'ak.wwise.ui.model.registerWafm' and isinstance(raw_args.get('wafm'), str):
        io_audit = model_file_audit(arguments['model_binding'])
    return api, dict(raw_args), dict(raw_options), {
        **contract.as_dict(),
        "request_validation": validation.as_dict(),
        "request_validation_strength": (
            "partial_reflected_schema"
            if validation.unresolved_refs
            else "complete_reflected_schema"
        ),
        "io_audit": dict(io_audit) if io_audit is not None else None,
    }


def _enforce_versioned_public_call_boundaries(
    *,
    version: str,
    api: str,
    args: Mapping[str, Any],
) -> None:
    """Reject reflected request shapes that are partial in a proven Wwise lane."""

    if version in {"2024.1", "2025.1"} and api == AUTHORING_AUDIO_CONVERT_URI:
        required_shape = "non-empty ordered array of non-empty strings"
        for field in ("objects", "platforms", "languages"):
            value = args.get(field)
            if not isinstance(value, list) or not value:
                raise OperationContractError(
                    "VERSION_BEHAVIOR_BOUNDARY",
                    f"Wwise {version} audio.convert {field} must be a {required_shape}.",
                    details={
                        "api": api,
                        "version": version,
                        "field": field,
                        "required_shape": required_shape,
                        "received_type": type(value).__name__,
                    },
                )
            invalid_index = next(
                (
                    index
                    for index, item in enumerate(value)
                    if not isinstance(item, str) or not item.strip()
                ),
                None,
            )
            if invalid_index is not None:
                raise OperationContractError(
                    "VERSION_BEHAVIOR_BOUNDARY",
                    f"Wwise {version} audio.convert {field} must be a {required_shape}.",
                    details={
                        "api": api,
                        "version": version,
                        "field": field,
                        "required_shape": required_shape,
                        "invalid_index": invalid_index,
                        "received_type": type(value[invalid_index]).__name__,
                    },
                )
        return

    if version != "2022.1" or api != CLI_CONVERT_EXTERNAL_SOURCE_URI:
        return

    source_files = args.get("source-file")
    if isinstance(source_files, list) and len(source_files) > 1:
        raise OperationContractError(
            "VERSION_BEHAVIOR_BOUNDARY",
            "Wwise 2022.1 convertExternalSource processes only the first "
            "source-file when several .wsources files are supplied; the "
            "packaged interface rejects that partial-success shape.",
            details={
                "api": api,
                "version": version,
                "field": "source-file",
                "supplied_count": len(source_files),
                "supported_shape": "one .wsources file per platform per transaction",
                "next_step": (
                    "Supply one caller-prepared union .wsources file or use "
                    "separately previewed transactions."
                ),
            },
        )

    source_by_platform = args.get("source-by-platform")
    if not isinstance(source_by_platform, list):
        return
    if len(source_by_platform) == 2 and all(
        isinstance(item, str) for item in source_by_platform
    ):
        pairs = (source_by_platform,)
    else:
        pairs = tuple(
            row
            for row in source_by_platform
            if isinstance(row, list)
            and len(row) == 2
            and all(isinstance(item, str) for item in row)
        )
    platforms = [str(row[0]).casefold() for row in pairs]
    duplicates = sorted(
        {
            platform
            for platform in platforms
            if platforms.count(platform) > 1
        }
    )
    if duplicates:
        raise OperationContractError(
            "VERSION_BEHAVIOR_BOUNDARY",
            "Wwise 2022.1 convertExternalSource processes only the last "
            "source-by-platform entry for a repeated platform; the packaged "
            "interface rejects that partial-success shape.",
            details={
                "api": api,
                "version": version,
                "field": "source-by-platform",
                "duplicate_platforms": duplicates,
                "supported_shape": "one .wsources file per platform per transaction",
                "next_step": (
                    "Supply one caller-prepared union .wsources file per "
                    "platform or use separately previewed transactions."
                ),
            },
        )


def prepare_operation(
    request: OperationRequest,
    *,
    read_call: ReadCall,
    history_resolver=None,
    copy_proof_context=None,
    compound_child=False,
) -> PreparedOperation:
    """Bind the registered URI and strict parsers before any preflight read."""
    spec = describe_operation(request.operation)
    return operation_preparation.prepare(
        request, uri=spec.uri, read_call=read_call, history_resolver=history_resolver,
        copy_proof_context=copy_proof_context, compound_child=compound_child,
        parse_request=parse_operation_request, parse_call=_public_call_arguments,
        build_plan=build_undo_group_execution_plan, prepare_child=prepare_operation,
        verify_copy=verify_prepared_operation,
    )


def prepare_object_set_batch_check(
    request: OperationRequest,
    *,
    read_call: ReadCall,
) -> ReadCall:
    """Run batch diagnostics through the canonical preview pipeline."""
    return operation_object_set.prepare_batch_check(
        request, read_call=read_call, prepare_operation=prepare_operation,
    )


def validate_prepared_roles(
    prepared: Mapping[str, Any],
    *,
    read_call: ReadCall,
    history_resolver=None,
    copy_proof_context=None,
) -> Mapping[str, Any]:
    """Revalidate a sealed Preview using the same strict parser for replay and children."""
    return operation_guard.validate(
        prepared, read_call=read_call, history_resolver=history_resolver,
        copy_proof_context=copy_proof_context, parse_request=parse_operation_request,
        parse_call=_public_call_arguments, build_plan=build_undo_group_execution_plan,
        validate_child=validate_prepared_roles, prepare=prepare_operation,
        verify_copy=verify_prepared_operation, resolve_uri=lambda name: describe_operation(name).uri,
    )


def verify_prepared_operation(
    prepared: Mapping[str, Any],
    *,
    execution_result: Mapping[str, Any],
    read_call: ReadCall,
    history_resolver=None,
    compound_path_context=None,
    compound_created_children=(),
    compound_phase_path_context=None,
) -> VerificationResult:
    """Run the closed postcondition for one persisted prepared operation."""
    return operation_postconditions.verify(
        prepared, execution_result=execution_result, read_call=read_call,
        history_resolver=history_resolver, compound_path_context=compound_path_context,
        compound_created_children=compound_created_children,
        compound_phase_path_context=compound_phase_path_context,
        verify_child=verify_prepared_operation, validate_roles=validate_prepared_roles,
    )


def _validate_import_source_control_option(
    arguments: Mapping[str, Any],
    *,
    version: str,
) -> None:
    try:
        normalize_auto_check_out_to_source_control(
            arguments.get("auto_check_out_to_source_control"),
            version=version,
            supplied="auto_check_out_to_source_control" in arguments,
        )
    except ImportContractError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details=exc.details,
        ) from exc


def _validate_nested_request_shape(
    operation: str,
    arguments: Mapping[str, Any],
    *,
    version: str,
) -> None:
    if operation == "object.copy" and "verify_saved_source" in arguments and type(arguments["verify_saved_source"]) is not bool:
        raise OperationContractError("INVALID_ARGUMENT", "verify_saved_source must be a boolean.")
    if operation == "ui.commands.execute":
        request = OperationRequest(
            OPERATION_REQUEST_CONTRACT,
            version,
            operation,
            dict(arguments),
        )
        operation_ui_command_workflow.build_plan(request, arguments=arguments)
        return
    if operation == "ui.commands.unregister":
        owned_mode = "commands" in arguments
        existing_mode = (
            "command_ids" in arguments or "acknowledgement" in arguments
        )
        if owned_mode == existing_mode:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "ui.commands.unregister requires exactly one request mode: "
                "closed command descriptors, or command_ids plus acknowledgement.",
            )
        if existing_mode:
            if set(arguments) != {"command_ids", "acknowledgement"}:
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "Existing-ID ui.commands.unregister accepts only command_ids and acknowledgement.",
                )
            request = OperationRequest(
                OPERATION_REQUEST_CONTRACT,
                version,
                operation,
                dict(arguments),
            )
            operation_ui_command_workflow.build_plan(request, arguments=arguments)
            return
        if set(arguments) - {"commands", "source_authority"}:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                    "Descriptor-backed ui.commands.unregister accepts only commands and source_authority.",
            )
    if operation in {"ui.commands.register", "ui.commands.unregister"}:
        context_operation = operation
        raw_commands = arguments.get("commands")
        if (
            not isinstance(raw_commands, list)
            or not 1 <= len(raw_commands) <= UI_COMMAND_MAX_COMMANDS
            or not all(isinstance(item, Mapping) for item in raw_commands)
        ):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                f"{context_operation} commands must contain 1-"
                f"{UI_COMMAND_MAX_COMMANDS} JSON objects.",
            )
        for index, raw_command in enumerate(raw_commands):
            command = dict(raw_command)
            _require_exact_keys(
                command,
                required=("id", "display_name", "handler"),
                optional=(
                    "context_menu",
                    "default_shortcut",
                    "main_menu",
                ),
                context=f"{context_operation} commands[{index}]",
            )
            handler = command.get("handler")
            if not isinstance(handler, Mapping):
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    f"{context_operation} commands[{index}].handler must be a JSON object.",
                )
            kind = handler.get("kind")
            optional_by_kind = {
                "notification": (),
                "program": (
                    "argument_tokens",
                    "program_path",
                    "redirect_outputs",
                    "start_mode",
                    "working_directory",
                ),
                "lua_script": (
                    "argument_tokens",
                    "lua_module_directories",
                    "lua_script_path",
                    "lua_selected_return",
                    "start_mode",
                    "working_directory",
                ),
            }
            if kind not in optional_by_kind:
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    f"{context_operation} commands[{index}].handler.kind is unsupported.",
                    details={"kind": kind},
                )
            if kind == "lua_script" and version not in UI_COMMAND_LUA_VERSIONS:
                raise OperationContractError(
                    "UNAVAILABLE_IN_VERSION",
                    f"{context_operation} lua_script handlers are not available in Wwise {version}.",
                    details={
                        "version": version,
                        "supported_versions": sorted(UI_COMMAND_LUA_VERSIONS),
                    },
                )
            required = (
                ("kind", "program_path")
                if kind == "program"
                else (
                    ("kind", "lua_script_path")
                    if kind == "lua_script"
                    else ("kind",)
                )
            )
            _require_exact_keys(
                handler,
                required=required,
                optional=tuple(
                    field_name
                    for field_name in optional_by_kind[str(kind)]
                    if field_name not in required
                ),
                context=f"{context_operation} commands[{index}].handler",
            )
            for field_name, required, optional in (
                (
                    "context_menu",
                    (),
                    ("base_path", "enabled_for", "visible_for"),
                ),
                ("main_menu", ("base_path",), ()),
            ):
                value = command.get(field_name)
                if value is None:
                    continue
                if not isinstance(value, Mapping):
                    raise OperationContractError(
                        "INVALID_ARGUMENT",
                        f"{context_operation} commands[{index}].{field_name} must be a JSON object.",
                    )
                _require_exact_keys(
                    value,
                    required=required,
                    optional=optional,
                    context=(
                        f"{context_operation} commands[{index}].{field_name}"
                    ),
                )
        requires_source_authority = any(
            isinstance(command.get("handler"), Mapping)
            and command["handler"].get("kind") in {"program", "lua_script"}
            for command in raw_commands
        )
        authority = arguments.get("source_authority")
        if requires_source_authority and authority is None:
            raise OperationContractError(
                "SOURCE_AUTHORITY_REQUIRED",
                f"{context_operation} requires source_authority for Program or Lua handlers.",
                details={"expected": UI_COMMAND_SOURCE_AUTHORITY},
            )
        if authority is not None and authority != UI_COMMAND_SOURCE_AUTHORITY:
            raise OperationContractError(
                "INVALID_SOURCE_AUTHORITY",
                f"{context_operation} source_authority uses an unknown assertion.",
                details={"expected": UI_COMMAND_SOURCE_AUTHORITY},
            )
        return
    if operation in {"lua.executeCliFile", "lua.executeCoreFile"}:
        try:
            seal_isolated_lua_file(
                arguments.get("script_file"),
                io_root=arguments.get("io_root"),
                source_authority=arguments.get("source_authority"),
            )
            normalize_lua_wa_args(
                arguments.get("wa_args"),
                reserved_fields=(
                    CLI_LUA_RESERVED_FIELDS
                    if operation == "lua.executeCliFile"
                    else CORE_LUA_RESERVED_FIELDS
                ),
            )
        except DebugLuaContractError as exc:
            raise OperationContractError(
                exc.error_code,
                str(exc),
                details=exc.details,
            ) from exc
        if "watchdog_seconds" in arguments:
            watchdog = arguments.get("watchdog_seconds")
            if (
                operation != "lua.executeCliFile"
                or version not in {"2024.1", "2025.1"}
            ):
                raise OperationContractError(
                    "UNAVAILABLE_IN_VERSION",
                    "watchdog_seconds is available only for lua.executeCliFile in Wwise 2024.1-2025.1.",
                    details={"operation": operation, "version": version},
                )
            if isinstance(watchdog, bool) or not isinstance(watchdog, int) or watchdog < 0:
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "watchdog_seconds must be a non-negative integer.",
                )
        return
    if operation == "lua.executeCoreInline":
        try:
            seal_inline_lua_source(
                arguments.get("lua_code"),
                io_root=arguments.get("io_root"),
                source_authority=arguments.get("source_authority"),
            )
            normalize_lua_wa_args(
                arguments.get("wa_args"),
                reserved_fields=CORE_LUA_RESERVED_FIELDS,
            )
        except DebugLuaContractError as exc:
            raise OperationContractError(
                exc.error_code,
                str(exc),
                details=exc.details,
            ) from exc
        return
    if operation in {"debug.setAsserts", "debug.setAutomationMode"}:
        if not isinstance(arguments.get("enable"), bool):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                f"{operation} enable must be a JSON boolean.",
            )
        return
    if operation in {
        "debug.restartWaapiServers",
        "debug.testAssert",
        "debug.testCrash",
    }:
        if arguments:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                f"{operation} accepts no caller-authored native fields.",
            )
        return
    if operation == "audio.import":
        import_items = _mapping_sequence(arguments.get("imports"), field="imports")
        scopes: list[tuple[str, Mapping[str, Any]]] = []
        defaults = arguments.get("defaults")
        if defaults is not None:
            if not isinstance(defaults, Mapping):
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "audio.import defaults must be a JSON object.",
                )
            _require_exact_keys(
                defaults,
                required=(),
                optional=IMPORT_ITEM_OPTIONAL_FIELDS,
                context="audio.import defaults",
            )
            scopes.append(("audio.import defaults", defaults))
        for index, item in enumerate(import_items):
            _require_exact_keys(
                item,
                required=IMPORT_ITEM_REQUIRED_FIELDS,
                optional=IMPORT_ITEM_OPTIONAL_FIELDS,
                context=f"audio.import imports[{index}]",
            )
            scopes.append((f"audio.import imports[{index}]", item))
        for scope_name, item in scopes:
            event = item.get("event")
            if event is not None:
                if not isinstance(event, Mapping):
                    raise OperationContractError(
                        "INVALID_ARGUMENT",
                        f"{scope_name}.event must be a structured JSON object.",
                    )
                _require_exact_keys(
                    event,
                    required=("path",),
                    optional=("action",),
                    context=f"{scope_name}.event",
                )
            if "import_location" in item:
                _validate_identity_payload_shape(
                    item.get("import_location"),
                    role=f"{scope_name}.import_location",
                )
            references = item.get("references", [])
            if references is not None:
                if not isinstance(references, list):
                    raise OperationContractError(
                        "INVALID_ARGUMENT",
                        f"{scope_name}.references must be a JSON array.",
                    )
                for reference_index, reference in enumerate(references):
                    if not isinstance(reference, Mapping):
                        raise OperationContractError(
                            "INVALID_ARGUMENT",
                            f"{scope_name}.references[{reference_index}] must be a JSON object.",
                        )
                    _validate_identity_payload_shape(
                        reference.get("target"),
                        role=f"{scope_name}.references[{reference_index}].target",
                    )
        _validate_import_source_control_option(arguments, version=version)
        return
    if operation == "audio.importTabDelimited":
        _validate_identity_payload_shape(arguments.get("import_location"), role="import_location")
        _validate_import_source_control_option(arguments, version=version)
        return
    if operation == "ui.captureScreen":
        if "view_name" in arguments:
            _non_empty_string(arguments.get("view_name"), field="view_name")
        if "view_channel" in arguments:
            channel = arguments.get("view_channel")
            if isinstance(channel, bool) or not isinstance(channel, int) or not 1 <= channel <= 4:
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "ui.captureScreen view_channel must be an integer from 1 through 4.",
                )
        if "rect" in arguments:
            rect = arguments.get("rect")
            if not isinstance(rect, Mapping):
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "ui.captureScreen rect must be a JSON object.",
                )
            _require_exact_keys(
                rect,
                required=("x", "y", "width", "height"),
                context="ui.captureScreen rect",
            )
            for field_name in ("x", "y", "width", "height"):
                value = rect.get(field_name)
                minimum = 1 if field_name in {"width", "height"} else 0
                if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                    raise OperationContractError(
                        "INVALID_ARGUMENT",
                        f"ui.captureScreen rect.{field_name} must be an integer >= {minimum}.",
                    )
        return
    if operation == "object.createPlugin":
        _validate_identity_payload_shape(arguments.get("target"), role="target")
        try:
            normalize_plugin_creation(arguments.get("plugin"))
        except PluginOperationContractError as exc:
            _raise_plugin_operation_error(exc)
        return
    if operation == "object.create":
        _validate_identity_payload_shape(arguments.get("parent"), role="parent")
        conflict = arguments.get("on_name_conflict", "fail")
        if "platform" in arguments:
            _non_empty_string(arguments.get("platform"), field="platform")
        if "list" in arguments:
            try:
                normalize_object_list_name(
                    arguments.get("list"),
                    request_path="$.arguments.list",
                )
            except ObjectOperationContractError as exc:
                raise OperationContractError(
                    exc.error_code,
                    str(exc),
                    details=exc.details,
                ) from exc
            if conflict == "replace":
                raise OperationContractError(
                    "LIST_REPLACE_REQUIRES_OBJECT_SET",
                    "object.create list insertion does not expose destructive replace; use a closed object.set list with list_mode=replaceAll.",
                )
        replace_owned_root_supplied = "replace_owned_root" in arguments
        if conflict == "replace":
            if not replace_owned_root_supplied:
                raise OperationContractError(
                    "REPLACE_OWNERSHIP_REQUIRED",
                    "object.create with on_name_conflict=replace requires replace_owned_root.",
                )
            _validate_identity_payload_shape(
                arguments.get("replace_owned_root"),
                role="replace_owned_root",
            )
        elif replace_owned_root_supplied:
            raise OperationContractError(
                "REPLACE_OWNERSHIP_NOT_ALLOWED",
                "replace_owned_root is accepted only when object.create uses on_name_conflict=replace.",
                details={"on_name_conflict": conflict},
            )
        node = {
            key: arguments[key]
            for key in ("type", "name", "notes", "properties", "references", "children")
            if key in arguments
        }
        try:
            normalized = normalize_object_tree(
                node,
                on_name_conflict=conflict,
                replace_owned=replace_owned_root_supplied,
            )
            if any(isinstance(reference.target, (tuple, ObjectCurveDescriptor)) for item in normalized.nodes for reference in item.references):
                raise OperationContractError("NATIVE_VALUE_UNION_UNAVAILABLE", "Pinned object.create propertyValue accepts scalar references or null, never arrays or inline curves.")
        except ObjectOperationContractError as exc:
            raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        return
    if operation == "object.delete":
        _validate_identity_payload_shape(arguments.get("object"), role="object")
        try:
            normalize_auto_check_out_to_source_control(
                arguments.get("auto_check_out_to_source_control"),
                version=version,
                supplied="auto_check_out_to_source_control" in arguments,
            )
        except ImportContractError as exc:
            raise OperationContractError(
                exc.error_code,
                str(exc),
                details=exc.details,
            ) from exc
        return
    if operation in {"object.setName", "object.setNotes"}:
        _validate_identity_payload_shape(arguments.get("object"), role="object")
        return
    if operation in {"object.setProperty", "object.setReference"}:
        _validate_identity_payload_shape(arguments.get("object"), role="object")
        if (
            operation == "object.setReference"
            and arguments.get("target") is not None
        ):
            _validate_identity_payload_shape(arguments.get("target"), role="target")
        if "platform" in arguments:
            _non_empty_string(arguments.get("platform"), field="platform")
        return
    if operation == "object.setLinked":
        _validate_identity_payload_shape(arguments.get("object"), role="object")
        _non_empty_string(arguments.get("property"), field="property")
        _non_empty_string(arguments.get("platform"), field="platform")
        if not isinstance(arguments.get("linked"), bool):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "object.setLinked linked must be a JSON boolean.",
            )
        return
    if operation == "object.setRTPC":
        _validate_identity_payload_shape(arguments.get("object"), role="object")
        owned = isinstance(arguments.get("control_input"), Mapping) and "new_control_input" in arguments["control_input"]
        if not owned:
            _validate_identity_payload_shape(arguments.get("control_input"), role="control_input")
        if owned:
            paths = ["$.objects[0].lists[0].objects[0]", "$.objects[0].lists[0].objects[0].control_input"]
            bindings = arguments.get("graph_result_bindings")
            if not isinstance(bindings, list) or [row.get("request_path") for row in bindings] != paths:
                raise OperationContractError("PLANNED_REFERENCE_BINDING_INVALID", "New named RTPC outcomes require their exact graph occurrence bindings.")
        elif "graph_result_bindings" in arguments:
            raise OperationContractError("PLANNED_REFERENCE_BINDING_INVALID", "Existing-input named RTPC updates retain their exact identity contract.")
        mode = arguments.get("mode", "add_or_replace")
        if mode not in {"add", "add_or_replace"}:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "object.setRTPC mode must be add or add_or_replace.",
                details={"mode": mode},
            )
        descriptor_payload = {
            "property": arguments.get("property"),
            "control_input": arguments.get("control_input"),
            "points": arguments.get("points"),
            **({"notes": arguments.get("notes")} if "notes" in arguments else {}),
        }
        try:
            normalize_rtpc_descriptors(
                [descriptor_payload],
                request_path="$.arguments.rtpcs",
                max_rtpcs=1,
            )
        except ObjectOperationContractError as exc:
            raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        return
    if operation == "object.set":
        raw_objects = _mapping_sequence(arguments.get("objects"), field="objects")
        if not raw_objects:
            raise OperationContractError(
                "INVALID_SCOPE",
                "object.set requires at least one existing target object.",
            )
        if len(raw_objects) > 32:
            raise OperationContractError(
                "LIMIT_EXCEEDED",
                "object.set supports at most 32 existing target objects per request.",
                details={"count": len(raw_objects), "limit": 32},
            )
        conflict = arguments.get("on_name_conflict", "fail")
        list_mode = arguments.get("list_mode", "append")
        if "platform" in arguments:
            _non_empty_string(arguments.get("platform"), field="platform")
        descriptor_keys: set[bytes] = set()
        total_nodes = len(raw_objects)
        saw_list_assignment = False
        for index, item in enumerate(raw_objects):
            _require_exact_keys(
                item,
                required=("object",),
                optional=(
                    "name",
                    "notes",
                    "platform",
                    "list_mode",
                    "on_name_conflict",
                    "properties",
                    "references",
                    "import",
                    "children",
                    "lists",
                    "music_playlist",
                    "music_transitions",
                ),
                context=f"object.set objects[{index}]",
            )
            _validate_identity_payload_shape(item.get("object"), role=f"objects[{index}].object")
            if "platform" in item:
                _non_empty_string(item.get("platform"), field=f"objects[{index}].platform")
            row_conflict = item.get("on_name_conflict", conflict)
            row_list_mode = item.get("list_mode", list_mode)
            descriptor_key = canonical_json_bytes(item.get("object"))
            if descriptor_key in descriptor_keys:
                raise OperationContractError(
                    "DUPLICATE_TARGET",
                    "object.set target identity descriptors must be unique.",
                    details={"index": index, "identity": item.get("object")},
                )
            descriptor_keys.add(descriptor_key)
            if not any(
                field in item
                for field in (
                    "name",
                    "notes",
                    "properties",
                    "references",
                    "import",
                    "children",
                    "lists",
                    "music_playlist",
                    "music_transitions",
                )
            ):
                raise OperationContractError(
                    "NO_OP",
                    f"object.set objects[{index}] must request at least one field, child, or list change.",
                )
            if "music_transitions" in item:
                if len(raw_objects) != 1 or set(item) != {"object", "music_transitions"} or set(arguments) != {"objects"}:
                    raise OperationContractError("MUSIC_TRANSITION_STANDALONE_REQUIRED",
                        "A TransitionRoot/rule declaration requires one existing owner and its own transaction.")
                from .music_transitions import validate_descriptor as validate_transitions
                total_nodes += validate_transitions(item["music_transitions"], version)
            if "music_playlist" in item:
                if len(raw_objects) != 1 or set(item) != {"object", "music_playlist"} or set(arguments) != {"objects"}:
                    raise OperationContractError("MUSIC_PLAYLIST_STANDALONE_REQUIRED",
                        "A complete Music Playlist declaration requires one existing owner and its own transaction.")
                from .music_playlist import validate_descriptor
                total_nodes += validate_descriptor(item["music_playlist"], version)
            try:
                normalize_property_descriptors(
                    item.get("properties", []),
                    request_path=f"$.objects[{index}].properties",
                )
                normalized_references = normalize_reference_descriptors(
                    item.get("references", []),
                    request_path=f"$.objects[{index}].references",
                    allow_unions=True,
                )
                total_nodes += sum(isinstance(reference.target, (ObjectCurveDescriptor, OwnedControlInputDescriptor)) for reference in normalized_references)
                if "import" in item:
                    if version not in OBJECT_SET_IMPORT_VERSIONS:
                        raise OperationContractError(
                            "VERSION_BEHAVIOR_BOUNDARY",
                            "object.set import is available only in Wwise 2023.1-2025.1.",
                            details={"version": version},
                        )
                    normalize_object_import(
                        item.get("import"),
                        request_path=f"$.objects[{index}].import",
                    )
                forest = normalize_object_forest(
                    item.get("children", []),
                    on_name_conflict=row_conflict,
                    replace_owned=row_conflict == "replace",
                    base_path=f"$.objects[{index}].children",
                    allow_platform=True,
                    allow_language=True,
                    allow_import=version in OBJECT_SET_IMPORT_VERSIONS,
                )
                total_nodes += len(forest.nodes) + sum(isinstance(reference.target, ObjectCurveDescriptor)
                    for node in forest.nodes for reference in node.references)
                lists = normalize_object_lists(
                    item.get("lists", []),
                    request_path=f"$.objects[{index}].lists",
                    allow_platform=True,
                    allow_language=True,
                    allow_import=version in OBJECT_SET_IMPORT_VERSIONS,
                )
                nested_lists = [descriptor for node in [*forest.nodes, *(node for descriptor in lists for node in descriptor.nodes)] for descriptor in node.lists]
                list_nodes = sum(len(descriptor.nodes) for descriptor in lists)
                total_nodes += list_nodes + sum(isinstance(reference.target, ObjectCurveDescriptor)
                    for descriptor in lists for node in descriptor.nodes for reference in node.references)
                all_references = [*normalized_references,
                    *(reference for node in forest.nodes for reference in node.references),
                    *(reference for descriptor in lists for node in descriptor.nodes for reference in node.references)]
                reference_lists = any(isinstance(reference.target, tuple) for reference in all_references)
                saw_list_assignment = saw_list_assignment or bool(lists) or bool(nested_lists) or reference_lists
                if version not in OBJECT_SET_REFERENCE_ARRAY_VERSIONS and any(
                    isinstance(reference.target, tuple) for reference in all_references
                ):
                    raise OperationContractError("NATIVE_VALUE_UNION_UNAVAILABLE",
                        "String reference arrays require the pinned object.set 2023.1-2025.1 alternative; the recursive owned objectArray is a separate branch.")
                if row_list_mode == "append" and any(
                    not descriptor.objects for descriptor in lists
                ):
                    raise OperationContractError(
                        "NO_OP",
                        f"object.set objects[{index}] append lists must contain at least one object.",
                    )
                if (
                    item.get("list_mode") == "replaceAll"
                    and not lists and not nested_lists and not reference_lists
                ):
                    raise OperationContractError(
                        "NO_OP",
                        f"object.set objects[{index}] list_mode=replaceAll requires one closed List assignment (owned objects or documented references).",
                    )
            except ObjectOperationContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if list_mode == "replaceAll" and not saw_list_assignment:
            raise OperationContractError(
                "NO_OP",
                "object.set list_mode=replaceAll requires at least one closed List assignment (owned objects or documented references).",
            )
        if total_nodes > DEFAULT_MAX_NODES:
            raise OperationContractError(
                "NODE_LIMIT_EXCEEDED",
                "object.set target and child nodes exceed the single bounded result budget.",
                details={"count": total_nodes, "limit": DEFAULT_MAX_NODES},
            )
        return
    if operation == "soundbank.generate":
        soundbanks = _mapping_sequence(arguments.get("soundbanks"), field="soundbanks")
        artifact_expectations: list[str] = []
        for bank_index, bank in enumerate(soundbanks):
            _require_exact_keys(
                bank,
                required=("name", "artifact_expectation"),
                optional=("events", "aux_busses", "inclusions", "rebuild", "temporary"),
                context=f"soundbank.generate soundbanks[{bank_index}]",
            )
            artifact_expectation = bank.get("artifact_expectation")
            if artifact_expectation not in {
                "nonlocalized",
                "localized",
                "mixed",
            }:
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "soundbank.generate soundbanks[] artifact_expectation must "
                    "be nonlocalized, localized, or mixed.",
                    details={
                        "index": bank_index,
                        "actual": artifact_expectation,
                    },
                )
            if "temporary" in bank and not isinstance(bank["temporary"], bool):
                raise OperationContractError("INVALID_ARGUMENT", "temporary must be boolean.")
            artifact_expectations.append(str(artifact_expectation))
            for field_name in ("events", "aux_busses"):
                if field_name not in bank:
                    continue
                values = bank.get(field_name)
                if not isinstance(values, list):
                    raise OperationContractError("INVALID_ARGUMENT", f"soundbanks[{bank_index}].{field_name} must be an array.")
                for value_index, value in enumerate(values):
                    _validate_identity_payload_shape(
                        value,
                        role=f"soundbanks[{bank_index}].{field_name}[{value_index}]",
                    )
        if "all_user_bank_expectations" in arguments:
            if "all_user_soundbanks" not in arguments:
                raise OperationContractError("INVALID_SCOPE", "Bank artifact overrides require all-user scope.")
            overrides = _mapping_sequence(arguments["all_user_bank_expectations"], field="all_user_bank_expectations")
            if len(overrides) > 64:
                raise OperationContractError("LIMIT_EXCEEDED", "All-user artifact overrides exceed the 64-bank bound.")
            for index, override in enumerate(overrides):
                _require_exact_keys(override, required=("soundbank", "artifact_expectation"),
                    context=f"all_user_bank_expectations[{index}]")
                _validate_identity_payload_shape(override["soundbank"], role=f"all_user_bank_expectations[{index}].soundbank")
                if override["artifact_expectation"] not in {"nonlocalized", "localized", "mixed"}:
                    raise OperationContractError("INVALID_ARGUMENT", "Bank artifact override needs a disclosed layout.")
                artifact_expectations.append(override["artifact_expectation"])
        for field in ("skip_languages", "write_to_disk"):
            if field in arguments and not isinstance(arguments[field], bool):
                raise OperationContractError("INVALID_ARGUMENT", f"{field} must be a boolean.")
        if arguments.get("skip_languages") is True and any(
            mode in {"localized", "mixed"} for mode in artifact_expectations
        ):
            raise OperationContractError("INVALID_SCOPE", "Localized artifact expectations conflict with skip_languages=true.")
        languages = arguments.get("languages", [])
        if not isinstance(languages, list) or not all(isinstance(language, str) and language.strip() for language in languages):
            raise OperationContractError("INVALID_ARGUMENT", "languages must be a bounded list of nonempty project language names or IDs.")
        if any(language.casefold() == "sfx" for language in languages):
            raise OperationContractError("INVALID_SCOPE", "SFX is not a localized project language.")
        all_mode = arguments.get("all_user_soundbanks")
        if not soundbanks and all_mode not in {"nonlocalized", "localized", "mixed"}:
            raise OperationContractError("INVALID_SCOPE", "An empty bank list requires explicit all_user_soundbanks scope.")
        if soundbanks and all_mode is not None:
            raise OperationContractError("INVALID_SCOPE", "All-user scope cannot be combined with selected banks.")
        return
    if operation == "soundbank.convertExternalSources":
        for index, row in enumerate(_mapping_sequence(arguments.get("sources"), field="sources")):
            _require_exact_keys(
                row,
                required=("input", "platform"),
                optional=("output",),
                context=f"soundbank.convertExternalSources sources[{index}]",
            )
        return
    if operation == "soundbank.processDefinitionFiles":
        files = arguments.get("files")
        if not isinstance(files, list) or not files or not all(isinstance(item, str) for item in files):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "soundbank.processDefinitionFiles files must be a non-empty JSON string array.",
            )
        return
    if operation == "soundbank.setInclusions":
        _validate_identity_payload_shape(arguments.get("soundbank"), role="soundbank")
        for index, item in enumerate(_mapping_sequence(arguments.get("inclusions"), field="inclusions")):
            _require_exact_keys(item, required=("object", "filters"), context=f"inclusions[{index}]")
            _validate_identity_payload_shape(item.get("object"), role=f"inclusions[{index}].object")
        return
    if operation in SWITCH_ASSIGNMENT_BUSINESS_OPERATIONS:
        for field_name in switch_assignment.ROLES:
            _validate_identity_payload_shape(arguments.get(field_name), role=field_name)
        return


_UNAVAILABLE_VERSION_SCHEMA = object()


def _project_supported_version_contract(value: Any, *, version: str) -> Any:
    """Remove Registry schema nodes that do not belong to one exact lane."""

    if isinstance(value, Mapping):
        supported = value.get("supported_versions")
        if supported is not None:
            if not isinstance(supported, list) or not all(
                isinstance(item, str) for item in supported
            ):
                raise RuntimeError("Registry supported_versions must be a string array")
            if version not in supported:
                return _UNAVAILABLE_VERSION_SCHEMA
        projected: dict[str, Any] = {}
        for key, item in value.items():
            child = _project_supported_version_contract(item, version=version)
            if child is not _UNAVAILABLE_VERSION_SCHEMA:
                projected[str(key)] = child
        properties = projected.get("properties")
        if isinstance(properties, Mapping):
            allowed = set(properties)
            for keyword in ("required", "optional"):
                names = projected.get(keyword)
                if isinstance(names, list):
                    projected[keyword] = [name for name in names if name in allowed]
        return projected
    if isinstance(value, list):
        projected_items = []
        for item in value:
            child = _project_supported_version_contract(item, version=version)
            if child is not _UNAVAILABLE_VERSION_SCHEMA:
                projected_items.append(child)
        return projected_items
    return value


def _operation_argument_contract(
    operation: str,
    value: Mapping[str, Any],
    *,
    version: str | None,
) -> dict[str, Any]:
    contract = _json_mapping(value)
    if version is not None and operation in {
        "object.set",
        "audio.importTabDelimited",
        "lua.executeCliFile",
        "lua.executeCoreFile",
        "lua.executeCoreInline",
        "ui.commands.register",
        "ui.commands.unregister",
    }:
        projected = _project_supported_version_contract(contract, version=version)
        if not isinstance(projected, dict):  # pragma: no cover - root invariant
            raise RuntimeError("Operation argument contract is unavailable in its own version lane")
        contract = projected
    if operation == "waapi.undoGroup":
        # The normal Composer owns child-operation discovery and typed facts.
        # The canonical Registry records only Gateway-generated bound requests;
        # it never exposes native URI/args/options as a public child grammar.
        return contract
    if operation == "object.create":
        contract["default_container_parent_contract"] = (
            operation_object_create._object_create_default_container_parent_contract(version=version)
        )
        contract["same_name_merge_path_contract"] = (
            operation_object_create._object_create_same_name_merge_path_contract(version=version)
        )
        return contract
    if operation == "object.set":
        contract["default_container_target_contract"] = (
            operation_object_set._object_set_default_container_target_contract(version=version)
        )
        return contract
    if operation != "audio.import":
        return contract

    return operation_import_contracts.project_paths(contract, version=version)


__all__ = [
    "COMPOSER_INPUT_MODE",
    "BUSINESS_DECLARATION_INPUT_MODE",
    "audio_import_business_contract",
    "INLINE_TYPED_INPUT_MODE",
    "CONDITIONAL_LOCAL_FILESYSTEM_OPERATIONS",
    "DYNAMIC_LOCAL_FILESYSTEM_OPERATIONS",
    "LOCAL_FILESYSTEM_OPERATION_ROLES",
    "NO_LOCAL_FILESYSTEM_OPERATIONS",
    "INTERNAL_CANONICAL_INPUT_MODE",
    "OPERATION_INPUT_MODE_LANES",
    "OPERATION_REQUEST_CONTRACT",
    "PREPARED_OPERATION_CONTRACT",
    "VERIFICATION_RESULT_CONTRACT",
    "ROLE_VALIDATION_CONTRACT",
    "SUPPORTED_OPERATION_INPUT_MODES",
    "OperationContractError",
    "OperationInputModeLane",
    "OperationRequest",
    "OperationSpec",
    "PreparedOperation",
    "VerificationResult",
    "describe_operation",
    "list_operation_specs",
    "operation_input_mode",
    "operation_input_modes_by_version",
    "operation_uses_business_declaration",
    "operation_business_contract",
    "operation_request_machine_contract",
    "operation_request_schema_digest",
    "parse_operation_request",
    "prepare_object_set_batch_check",
    "prepare_operation",
    "validate_operation_input_mode_lanes",
    "validate_operation_identity_fragment",
    "validate_prepared_roles",
    "verify_prepared_operation",
]
