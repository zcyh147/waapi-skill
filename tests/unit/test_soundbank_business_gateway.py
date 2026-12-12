from __future__ import annotations

from tests.support.gateway_config import set_gateway_config

import importlib.util
import json
import sys
from collections import deque
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest

from wwise_waapi.operation_composer import operation_composer_digest
from wwise_waapi.operation_drafts import OperationDraftStore
from wwise_waapi.operation_registry import operation_request_schema_digest
from wwise_waapi.transactions import TransactionStore


SCRIPT_PATH = (
    Path(__file__).resolve().parents[2]
    / "skills"
    / "waapi-skill"
    / "scripts"
    / "gateway.py"
)
SPEC = importlib.util.spec_from_file_location(
    "waapi_soundbank_business_gateway_script",
    SCRIPT_PATH,
)
assert SPEC is not None and SPEC.loader is not None
gateway = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gateway
SPEC.loader.exec_module(gateway)


PROJECT_ID = "{AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}"
BANK_ID = "{11111111-1111-1111-1111-111111111111}"
OBJECT_ID = "{22222222-2222-2222-2222-222222222222}"
OPERATIONS = {
    "soundbank.generate": ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"),
    "soundbank.setInclusions": ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"),
    "soundbank.convertExternalSources": ("2022.1", "2023.1", "2024.1", "2025.1"),
    "soundbank.processDefinitionFiles": ("2022.1", "2023.1", "2024.1", "2025.1"),
}


class FakeClient:
    def __init__(self, responses: Mapping[str, Sequence[Any]]) -> None:
        self.responses = {
            uri: deque(values) for uri, values in responses.items()
        }
        self.calls: list[tuple[str, Any, Any]] = []

    def call(self, uri: str, args: Any = None, options: Any = None) -> Any:
        self.calls.append((uri, args, options))
        values = self.responses.get(uri)
        if not values:
            raise AssertionError(f"Unexpected WAAPI call: {uri} {args!r} {options!r}")
        return values.popleft()

    def disconnect(self) -> None:
        return None


class InclusionCheckClient:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path

    def call(self, uri: str, args: Any = None, options: Any = None) -> Any:
        if uri == "ak.wwise.core.getInfo":
            return _info()
        if uri == "ak.wwise.core.getProjectInfo":
            return _project(self.tmp_path)
        if uri == "ak.wwise.core.object.get":
            requested_ids = (
                args.get("from", {}).get("id", [BANK_ID])
                if isinstance(args, Mapping)
                else [BANK_ID]
            )
            rows = []
            for requested_id in requested_ids:
                if str(requested_id).upper() == OBJECT_ID:
                    rows.append(
                        {
                            "id": OBJECT_ID,
                            "name": "Play_Harbor",
                            "type": "Event",
                            "path": r"\Events\Default Work Unit\Play_Harbor",
                            "parent": {
                                "id": "{DDDDDDDD-DDDD-DDDD-DDDD-DDDDDDDDDDDD}"
                            },
                            "notes": "",
                        }
                    )
                else:
                    rows.append(
                        {
                        "id": BANK_ID,
                        "name": "Harbor",
                        "type": "SoundBank",
                        "path": r"\SoundBanks\Default Work Unit\Harbor",
                        "parent": {
                            "id": "{CCCCCCCC-CCCC-CCCC-CCCC-CCCCCCCCCCCC}"
                        },
                        "notes": "",
                    }
                    )
            return {"return": rows}
        if uri == "ak.wwise.core.soundbank.getInclusions":
            return {"inclusions": []}
        raise AssertionError(f"Unexpected WAAPI call: {uri} {args!r} {options!r}")

    def disconnect(self) -> None:
        return None


def _env(tmp_path: Path) -> dict[str, str]:
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "wwise_version": "2025.1",
                "waapi_host": "127.0.0.1",
                "waapi_port": 31337,
                "project_modification_policy": "ask_before_changes",
            }
        ),
        encoding="utf-8",
    )
    return {
        "WAAPI_SKILL_CONFIG_PATH": str(config),
        "WWISE_WAAPI_HOST": "127.0.0.1",
        "WWISE_WAAPI_PORT": "31337",
        "WWISE_VERSION": "2025.1",
    }


def _info() -> dict[str, Any]:
    return {
        "displayName": "Wwise",
        "isCommandLine": True,
        "sessionId": "{BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB}",
        "processId": 4242,
        "processPath": "/Applications/Wwise/WwiseConsole",
        "apiVersion": 1,
        "platform": "macosx",
        "configuration": "release",
        "version": {
            "year": 2025,
            "major": 1,
            "minor": 0,
            "build": 1,
            "displayName": "v2025.1.0.1",
        },
    }


def _project(tmp_path: Path) -> dict[str, Any]:
    path = tmp_path / "project" / "SampleProject.wproj"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<Project />\n", encoding="utf-8")
    return {"id": PROJECT_ID, "name": "SampleProject", "path": str(path)}


def _offline(tmp_path: Path, *argv: str) -> tuple[int, dict[str, Any]]:
    return gateway.execute_gateway(
        ["--state-dir", str(tmp_path / "state"), *argv],
        env=_env(tmp_path),
        client_factory=lambda url: pytest.fail(f"offline command connected to {url}"),
    )


def _declare_plan(
    tmp_path: Path,
    *argv: str,
) -> tuple[int, dict[str, Any]]:
    client = FakeClient(
        {
            "ak.wwise.core.getInfo": [_info()],
            "ak.wwise.core.getProjectInfo": [_project(tmp_path)],
        }
    )
    return gateway.execute_gateway(
        ["--state-dir", str(tmp_path / "state"), *argv],
        env=_env(tmp_path),
        client_factory=lambda _url: client,
    )


def _bind(
    tmp_path: Path,
    *,
    draft_id: str,
    authority: str,
    revision: int,
    object_id: str,
    name: str,
    object_type: str,
    path: str,
    role: str,
) -> dict[str, Any]:
    client = FakeClient(
        {
            "ak.wwise.core.getInfo": [_info()],
            "ak.wwise.core.getProjectInfo": [_project(tmp_path)],
            "ak.wwise.core.object.get": [
                {
                    "return": [
                        {
                            "id": object_id,
                            "name": name,
                            "type": object_type,
                            "path": path,
                        }
                    ]
                }
            ],
        }
    )
    code, payload = gateway.execute_gateway(
        [
            "--state-dir",
            str(tmp_path / "state"),
            "draft-bind-object",
            draft_id,
            "--task-authority",
            authority,
            "--expected-revision",
            str(revision),
            "--object-id",
            object_id,
            "--role",
            role,
        ],
        env=_env(tmp_path),
        client_factory=lambda _url: client,
    )
    assert code == 0, payload
    return payload


@pytest.mark.parametrize(
    ("operation", "version"),
    [
        (operation, version)
        for operation, versions in OPERATIONS.items()
        for version in versions
    ],
)
def test_every_soundbank_schema_exposes_only_the_business_plan(
    tmp_path: Path,
    operation: str,
    version: str,
) -> None:
    code, payload = gateway.execute_gateway(
        ["--version", version, "operation-schema", operation],
        env=set_gateway_config(_env(tmp_path), wwise_version=version),
        client_factory=lambda url: pytest.fail(f"schema connected to {url}"),
    )

    assert code == 0, payload
    assert payload["operation"]["input_mode"] == "business_declaration"
    assert payload["business_adapter"]["declaration"]["subcommand"] == (
        "draft-declare-soundbank-plan"
    )
    assert payload["business_adapter"]["legacy_composer_public"] is False
    assert payload["business_adapter"]["legacy_inline_typed_public"] is False
    assert "composer" not in payload
    assert "typed_operation" not in payload
    if operation == "soundbank.processDefinitionFiles":
        adapter = payload["business_adapter"]
        assert adapter["definition_format"]["gamesync_exclusion_rows"] == [
            ["BANK", "-GameSyncExclusion", "State", "GROUP_NAME", "STATE_NAME"],
            ["BANK", "-GameSyncExclusion", "Switch", "GROUP_NAME", "SWITCH_NAME"],
            ["BANK", "-GameSyncExclusion", "Trigger", "TRIGGER_NAME"],
        ]
        assert set(adapter["verification_modes"]) == {"exact_inclusion_readback", "result_schema_only"}


def test_definition_2021_retains_the_actual_native_api_boundary(tmp_path: Path) -> None:
    """The documented query alternative does not emulate a missing function."""
    env = set_gateway_config(_env(tmp_path), wwise_version="2021.1")
    code, result = gateway.execute_gateway(["draft-start", "soundbank.processDefinitionFiles"], env=env,
        client_factory=lambda _: pytest.fail("unavailable Definition operation connected"))
    assert code == 2 and result["error_code"] == "UNAVAILABLE_IN_VERSION", result


@pytest.mark.parametrize(
    "operation",
    ("soundbank.generate", "soundbank.processDefinitionFiles"),
)
def test_shallow_soundbank_input_commands_are_rejected_without_state_change(
    tmp_path: Path,
    operation: str,
) -> None:
    code, started = _offline(tmp_path, "draft-start", operation)
    assert code == 0, started
    store = OperationDraftStore(tmp_path / "state")
    before = store.inspect(
        started["draft"]["draft_id"],
        task_authority=started["task_authority"],
    )

    if operation == "soundbank.generate":
        code, rejected = _offline(
            tmp_path,
            "draft-apply",
            started["draft"]["draft_id"],
            "--task-authority",
            started["task_authority"],
            "--expected-revision",
            "1",
            "--facts",
            "--action",
            "add_typed_fact",
            "--fact-action",
            "present",
            "--field-handle",
            "trh1-" + "0" * 24,
        )
    else:
        with pytest.raises(SystemExit) as removed:
            gateway.execute_gateway(
                [
                    "typed-operation",
                    operation,
                    "--schema-digest",
                    operation_request_schema_digest(operation, "2025.1"),
                    "--apply",
                    "--file",
                    str(tmp_path / "Harbor.tsv"),
                    "--io-root",
                    str(tmp_path),
                ],
                env=_env(tmp_path),
                client_factory=lambda url: pytest.fail(
                    f"retired typed operation connected to {url}"
                ),
            )
        assert removed.value.code == 2
        code, rejected = 2, {"removed_from_parser": True}

    assert code == 2, rejected
    after = store.inspect(
        started["draft"]["draft_id"],
        task_authority=started["task_authority"],
    )
    assert after.revision == before.revision == 1
    assert after.composition == before.composition


def test_definition_file_plan_is_one_complete_offline_business_declaration(
    tmp_path: Path,
) -> None:
    definition = tmp_path / "Harbor.tsv"
    definition.write_text('Harbor\t"Play_Harbor"\tEvent\n', encoding="utf-8")
    io_root = tmp_path / "io"
    io_root.mkdir()
    code, started = _offline(
        tmp_path,
        "draft-start",
        "soundbank.processDefinitionFiles",
    )
    assert code == 0, started
    binding = started["draft"]["next_action_binding"]
    assert binding["required_next_phase"] == "declare_complete_soundbank_plan"
    assert "draft-declare-soundbank-plan" in binding["declaration"][
        "fixed_argv_prefix"
    ]
    assert binding["declaration"]["fixed_argv_prefix_copy_instruction"][
        "action"
    ] == "copy_verbatim_then_append_one_complete_soundbank_business_plan"

    code, declared = _declare_plan(
        tmp_path,
        "draft-declare-soundbank-plan",
        started["draft"]["draft_id"],
        "--task-authority",
        started["task_authority"],
        "--expected-revision",
        "1",
        "--definition-file",
        str(definition),
        "--io-root",
        str(io_root),
    )
    assert code == 0, declared
    assert declared["draft"]["next_action_binding"]["required_next_phase"] == (
        "check_complete_business_declaration"
    )

    materialized = OperationDraftStore(tmp_path / "state").materialize_request(
        started["draft"]["draft_id"],
        task_authority=started["task_authority"],
        expected_revision=2,
        schema_digest=gateway.operation_draft_schema_digest(
            "soundbank.processDefinitionFiles",
            "2025.1",
        ),
        composer_digest=operation_composer_digest(
            "soundbank.processDefinitionFiles",
            "2025.1",
        ),
    )
    assert materialized.request["arguments"] == {
        "files": [str(definition)],
        "io_root": str(io_root),
    }


def test_set_inclusions_binds_objects_then_declares_only_business_rows(
    tmp_path: Path,
) -> None:
    code, started = _offline(
        tmp_path,
        "draft-start",
        "soundbank.setInclusions",
    )
    assert code == 0, started
    draft_id = started["draft"]["draft_id"]
    authority = started["task_authority"]
    assert "composer" not in started
    assert "typed_operation" not in started

    bank = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=1,
        object_id=BANK_ID,
        name="Harbor",
        object_type="SoundBank",
        path=r"\SoundBanks\Default Work Unit\Harbor",
        role="soundbank",
    )
    inclusion = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=2,
        object_id=OBJECT_ID,
        name="Harbor_Ambience",
        object_type="ActorMixer",
        path=r"\Actor-Mixer Hierarchy\Default Work Unit\Harbor_Ambience",
        role="inclusion_object",
    )
    code, declared = _declare_plan(
        tmp_path,
        "draft-declare-soundbank-plan",
        draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        "3",
        "--mode",
        "replace",
        "--soundbank-handle",
        bank["bound_object"]["handle"],
        "--inclusion",
        inclusion["bound_object"]["handle"],
        "events",
        "media",
    )
    assert code == 0, declared

    materialized = OperationDraftStore(tmp_path / "state").materialize_request(
        draft_id,
        task_authority=authority,
        expected_revision=4,
        schema_digest=gateway.operation_draft_schema_digest(
            "soundbank.setInclusions",
            "2025.1",
        ),
        composer_digest=operation_composer_digest(
            "soundbank.setInclusions",
            "2025.1",
        ),
    )
    assert materialized.request["arguments"] == {
        "soundbank": {"kind": "id", "value": BANK_ID},
        "mode": "replace",
        "inclusions": [
            {
                "object": {"kind": "id", "value": OBJECT_ID},
                "filters": ["events", "media"],
            }
        ],
    }


def test_set_inclusions_rejects_handles_bound_for_the_wrong_business_roles(
    tmp_path: Path,
) -> None:
    code, started = _offline(tmp_path, "draft-start", "soundbank.setInclusions")
    assert code == 0, started
    draft_id = started["draft"]["draft_id"]
    authority = started["task_authority"]
    bank = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=1,
        object_id=BANK_ID,
        name="Harbor",
        object_type="SoundBank",
        path=r"\SoundBanks\Default Work Unit\Harbor",
        role="inclusion_object",
    )
    inclusion = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=2,
        object_id=OBJECT_ID,
        name="Harbor_Ambience",
        object_type="ActorMixer",
        path=r"\Actor-Mixer Hierarchy\Default Work Unit\Harbor_Ambience",
        role="soundbank",
    )

    code, rejected = _declare_plan(
        tmp_path,
        "draft-declare-soundbank-plan",
        draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        "3",
        "--mode",
        "replace",
        "--soundbank-handle",
        bank["bound_object"]["handle"],
        "--inclusion",
        inclusion["bound_object"]["handle"],
        "events",
    )

    assert code == 2, rejected
    assert rejected["error_code"] == "BOUND_OBJECT_ROLE_MISMATCH"


def test_soundbank_draft_derives_type_for_one_exact_name_without_a_separate_query(
    tmp_path: Path,
) -> None:
    code, started = _offline(tmp_path, "draft-start", "soundbank.generate")
    assert code == 0, started
    next_action = started["draft"]["next_action_binding"]
    assert next_action["declaration"]["optional_field_policy"] == {
        "append_only_when": "explicitly_present_in_user_request",
        "unspecified": "omit",
        "infer_defaults": False,
    }
    assert next_action["declaration"]["append"][-1] == (
        "--io-root <exact-caller-owned-authority-root-containing-project-cache-"
        "and-all-generated-output-not-the-final-output-directory>"
    )
    binding = next_action["object_binding"]
    assert binding["direct_query_before_binding"] == "forbidden"
    exact_name = binding["role_routes"]["soundbank"]["by_exact_name"]
    assert exact_name["fixed_argv_prefix"][-2:] == [
        "--exact-type-name",
        "SoundBank",
    ]
    assert exact_name["append"] == ["<exact-object-name>"]
    assert "<exact-wwise-type>" not in json.dumps(binding)
    assert binding["role_routes"]["soundbank"]["fixed_role"] == "soundbank"
    assert binding["role_routes"]["event"]["fixed_role"] == "event"
    assert binding["role_routes"]["aux_bus"]["fixed_role"] == "aux_bus"
    client = FakeClient(
        {
            "ak.wwise.core.getInfo": [_info()],
            "ak.wwise.core.getProjectInfo": [_project(tmp_path)],
            "ak.wwise.core.object.get": [
                {
                    "return": [
                        {
                            "id": BANK_ID,
                            "name": "Harbor",
                            "type": "SoundBank",
                            "path": r"\SoundBanks\Default Work Unit\Harbor",
                        }
                    ]
                }
            ],
        }
    )
    code, bound = gateway.execute_gateway(
        [
            "--state-dir",
            str(tmp_path / "state"),
            "draft-bind-object",
            started["draft"]["draft_id"],
            "--task-authority",
            started["task_authority"],
            "--expected-revision",
            "1",
            "--role",
            "soundbank",
            "--exact-type-name",
            "SoundBank",
            "Harbor",
        ],
        env=_env(tmp_path),
        client_factory=lambda _url: client,
    )

    assert code == 0, bound
    assert bound["bound_object"]["handle"].startswith("boh1-")
    assert bound["bound_object"]["business_kind"] == "soundbank"
    assert bound["bound_object"]["business_kind_resolution"] == {
        "status": "resolved",
        "candidates": [],
        "reflected_type": "SoundBank",
        "source": "closed_role_exact_type_selector",
    }
    object_calls = [
        call for call in client.calls if call[0] == "ak.wwise.core.object.get"
    ]
    assert object_calls == [
        (
            "ak.wwise.core.object.get",
            {"waql": 'from type SoundBank where name = "Harbor" take 2'},
            {"return": ["id", "name", "type", "path", "classId"]},
        )
    ]


def test_generate_plan_binds_business_objects_and_derives_native_switches(
    tmp_path: Path,
) -> None:
    code, started = _offline(tmp_path, "draft-start", "soundbank.generate")
    assert code == 0, started
    draft_id = started["draft"]["draft_id"]
    authority = started["task_authority"]
    bank = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=1,
        object_id=BANK_ID,
        name="Harbor",
        object_type="SoundBank",
        path=r"\SoundBanks\Default Work Unit\Harbor",
        role="soundbank",
    )
    event = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=2,
        object_id=OBJECT_ID,
        name="Play_Harbor",
        object_type="Event",
        path=r"\Events\Default Work Unit\Play_Harbor",
        role="event",
    )
    aux_id = "{33333333-3333-3333-3333-333333333333}"
    aux = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=3,
        object_id=aux_id,
        name="Harbor_Reverb",
        object_type="AuxBus",
        path=r"\Master-Mixer Hierarchy\Default Work Unit\Harbor_Reverb",
        role="aux_bus",
    )
    io_root = tmp_path / "io"
    io_root.mkdir()

    code, declared = _declare_plan(
        tmp_path,
        "draft-declare-soundbank-plan",
        draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        "4",
        "--soundbank",
        bank["bound_object"]["handle"],
        "localized",
        "--event",
        bank["bound_object"]["handle"],
        event["bound_object"]["handle"],
        "--aux-bus",
        bank["bound_object"]["handle"],
        aux["bound_object"]["handle"],
        "--generation-inclusion",
        bank["bound_object"]["handle"],
        "events",
        "media",
        "--soundbank-rebuild",
        bank["bound_object"]["handle"],
        "true",
        "--platform",
        "Windows",
        "--language",
        "English(US)",
        "--clear-audio-file-cache",
        "true",
        "--io-root",
        str(io_root),
    )
    assert code == 0, declared

    materialized = OperationDraftStore(tmp_path / "state").materialize_request(
        draft_id,
        task_authority=authority,
        expected_revision=5,
        schema_digest=gateway.operation_draft_schema_digest(
            "soundbank.generate",
            "2025.1",
        ),
        composer_digest=operation_composer_digest(
            "soundbank.generate",
            "2025.1",
        ),
    )
    assert materialized.request["arguments"] == {
        "soundbanks": [
            {
                "name": "Harbor",
                "artifact_expectation": "localized",
                "events": [{"kind": "id", "value": OBJECT_ID}],
                "aux_busses": [{"kind": "id", "value": aux_id}],
                "inclusions": ["event", "media"],
                "rebuild": True,
            }
        ],
        "platforms": ["Windows"],
        "languages": ["English(US)"],
        "skip_languages": False,
        "write_to_disk": True,
        "clear_audio_file_cache": True,
        "io_root": str(io_root),
    }


def test_external_source_plan_keeps_exact_artifacts_inside_business_envelope(
    tmp_path: Path,
) -> None:
    source = tmp_path / "Harbor.wsources"
    source.write_text("<ExternalSourcesList SchemaVersion=\"1\" />\n", encoding="utf-8")
    io_root = tmp_path / "io"
    output = io_root / "Windows"
    output.mkdir(parents=True)
    code, started = _offline(
        tmp_path,
        "draft-start",
        "soundbank.convertExternalSources",
    )
    assert code == 0, started

    code, declared = _declare_plan(
        tmp_path,
        "draft-declare-soundbank-plan",
        started["draft"]["draft_id"],
        "--task-authority",
        started["task_authority"],
        "--expected-revision",
        "1",
        "--source",
        str(source),
        "Windows",
        str(output),
        "--io-root",
        str(io_root),
    )
    assert code == 0, declared

    materialized = OperationDraftStore(tmp_path / "state").materialize_request(
        started["draft"]["draft_id"],
        task_authority=started["task_authority"],
        expected_revision=2,
        schema_digest=gateway.operation_draft_schema_digest(
            "soundbank.convertExternalSources",
            "2025.1",
        ),
        composer_digest=operation_composer_digest(
            "soundbank.convertExternalSources",
            "2025.1",
        ),
    )
    assert materialized.request["arguments"] == {
        "sources": [
            {
                "input": str(source),
                "platform": "Windows",
                "output": str(output),
            }
        ],
        "io_root": str(io_root),
    }


def test_invalid_complete_soundbank_plan_is_rejected_atomically(
    tmp_path: Path,
) -> None:
    code, started = _offline(
        tmp_path,
        "draft-start",
        "soundbank.convertExternalSources",
    )
    assert code == 0, started
    store = OperationDraftStore(tmp_path / "state")
    before = store.inspect(
        started["draft"]["draft_id"],
        task_authority=started["task_authority"],
    )

    code, rejected = _declare_plan(
        tmp_path,
        "draft-declare-soundbank-plan",
        started["draft"]["draft_id"],
        "--task-authority",
        started["task_authority"],
        "--expected-revision",
        "1",
        "--source",
        str(tmp_path / "Harbor.wsources"),
        "Windows",
        str(tmp_path / "io"),
    )

    assert code == 2, rejected
    assert rejected["error_code"] == "BUSINESS_VALUE_INVALID"
    after = store.inspect(
        started["draft"]["draft_id"],
        task_authority=started["task_authority"],
    )
    assert after.revision == before.revision == 1
    assert after.composition == before.composition


def test_generate_plan_preserves_every_explicit_false_rebuild_choice(
    tmp_path: Path,
) -> None:
    code, started = _offline(tmp_path, "draft-start", "soundbank.generate")
    assert code == 0, started
    draft_id = started["draft"]["draft_id"]
    authority = started["task_authority"]
    bank = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=1,
        object_id=BANK_ID,
        name="Harbor",
        object_type="SoundBank",
        path=r"\SoundBanks\Default Work Unit\Harbor",
        role="soundbank",
    )
    io_root = tmp_path / "io"
    io_root.mkdir()

    code, declared = _declare_plan(
        tmp_path,
        "draft-declare-soundbank-plan",
        draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        "2",
        "--soundbank",
        bank["bound_object"]["handle"],
        "nonlocalized",
        "--soundbank-rebuild",
        bank["bound_object"]["handle"],
        "false",
        "--platform",
        "Windows",
        "--rebuild-soundbanks",
        "false",
        "--clear-audio-file-cache",
        "false",
        "--rebuild-init-bank",
        "false",
        "--io-root",
        str(io_root),
    )
    assert code == 0, declared

    materialized = OperationDraftStore(tmp_path / "state").materialize_request(
        draft_id,
        task_authority=authority,
        expected_revision=3,
        schema_digest=gateway.operation_draft_schema_digest(
            "soundbank.generate",
            "2025.1",
        ),
        composer_digest=operation_composer_digest(
            "soundbank.generate",
            "2025.1",
        ),
    )
    assert materialized.request["arguments"] == {
        "soundbanks": [
            {
                "name": "Harbor",
                "artifact_expectation": "nonlocalized",
                "rebuild": False,
            }
        ],
        "platforms": ["Windows"],
        "skip_languages": True,
        "write_to_disk": True,
        "rebuild_soundbanks": False,
        "clear_audio_file_cache": False,
        "rebuild_init_bank": False,
        "io_root": str(io_root),
    }


@pytest.mark.parametrize(
    "legacy_flag",
    ("--rebuild-soundbank", "--no-rebuild-soundbank", "--no-rebuild-soundbanks"),
)
def test_removed_mutually_exclusive_rebuild_flags_are_not_public(
    legacy_flag: str,
) -> None:
    with pytest.raises(SystemExit):
        gateway.build_parser().parse_args(
            [
                "draft-declare-soundbank-plan",
                "od1-placeholder",
                legacy_flag,
                "boh1-placeholder",
            ]
        )


def test_business_inclusion_plan_checks_and_seals_one_immutable_preview(
    tmp_path: Path,
) -> None:
    code, started = _offline(
        tmp_path,
        "draft-start",
        "soundbank.setInclusions",
    )
    assert code == 0, started
    draft_id = started["draft"]["draft_id"]
    authority = started["task_authority"]
    bank = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=1,
        object_id=BANK_ID,
        name="Harbor",
        object_type="SoundBank",
        path=r"\SoundBanks\Default Work Unit\Harbor",
        role="soundbank",
    )
    inclusion = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=2,
        object_id=OBJECT_ID,
        name="Play_Harbor",
        object_type="Event",
        path=r"\Events\Default Work Unit\Play_Harbor",
        role="inclusion_object",
    )
    assert inclusion["bound_object"]["business_kind"] == "event"
    assert inclusion["bound_object"]["business_kind_resolution"] == {
        "status": "resolved",
        "candidates": [],
        "reflected_type": "Event",
        "source": "stable_live_type",
    }
    code, declared = _declare_plan(
        tmp_path,
        "draft-declare-soundbank-plan",
        draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        "3",
        "--mode",
        "replace",
        "--soundbank-handle",
        bank["bound_object"]["handle"],
        "--inclusion",
        inclusion["bound_object"]["handle"],
        "events",
    )
    assert code == 0, declared
    expected = OperationDraftStore(tmp_path / "state").materialize_request(
        draft_id,
        task_authority=authority,
        expected_revision=4,
        schema_digest=gateway.operation_draft_schema_digest(
            "soundbank.setInclusions",
            "2025.1",
        ),
        composer_digest=operation_composer_digest(
            "soundbank.setInclusions",
            "2025.1",
        ),
    ).request

    check_code, checked = gateway.execute_gateway(
        [
            "--state-dir",
            str(tmp_path / "state"),
            "draft-check",
            draft_id,
            "--task-authority",
            authority,
            "--expected-revision",
            "4",
        ],
        env=_env(tmp_path),
        client_factory=lambda _url: InclusionCheckClient(tmp_path),
    )
    assert check_code == 0, checked

    preview_code, previewed = gateway.execute_gateway(
        [
            "--state-dir",
            str(tmp_path / "state"),
            "preview-from-draft",
            draft_id,
            "--task-authority",
            authority,
            "--expected-revision",
            str(checked["draft"]["revision"]),
        ],
        env=_env(tmp_path),
        client_factory=lambda _url: InclusionCheckClient(tmp_path),
    )
    assert preview_code == 0, previewed
    assert previewed["agent_result"]["request"] == expected
    stored = TransactionStore(tmp_path / "state").load_preview(
        previewed["transaction_id"]
    )
    assert stored.artifact["request"] == expected


# A Definition uses three native type codes and two WAQL number formats.
# Keep the wire expectations independent of the production selector table.
_DEFINITION_DIRECTIVES = {
    "Event": ("", 10),
    "Effect": ("-EffectShareset\t", 17),
    "AuxBus": ("-AuxBus\t", 20),
    "DialogueEvent": ("-DialogueEvent\t", None),
}
_SHORT_ID_FIELDS = ("id", "name", "type", "path", "parent", "notes", "shortId")


def _definition_lookup(version: str, object_type: str, number: int) -> dict[str, Any]:
    _, native_code = _DEFINITION_DIRECTIVES[object_type]
    if native_code is None:
        literal = f"{number}.0" if version in {"2022.1", "2023.1"} else str(number)
        return {"waql": f"from type DialogueEvent where shortId = {literal} take 2"}
    return {"from": {"id": [{"shortId": number, "type": native_code}]}, "transform": [{"range": [0, 2]}]}


def _definition_rows(object_type: str, number: int, readback: str) -> list[dict[str, Any]]:
    event = {"id": OBJECT_ID, "name": "Target", "type": object_type, "path": r"\Objects\Target", "shortId": number}
    if readback == "wrong-type":
        event["type"] = "Sound"
    elif readback == "missing-short-id":
        del event["shortId"]
    elif readback == "malformed-guid":
        event["id"] = "unbound"
    elif readback == "empty":
        return []
    elif readback in {"duplicate", "collision"}:
        return [event, {**event, "id": OBJECT_ID if readback == "duplicate" else BANK_ID}]
    elif readback not in {"unique", "short-id-drift"}:
        event["shortId"] = {"wrong-short-id": number ^ 1, "bool": True, "string": str(number), "null": None}[readback]
    return [event]


# The same identity checks follow every selector. Exercise each malformed
# response here, including the original high decimal WAQL counterexamples.
@pytest.mark.parametrize("version,object_type,number,readback,error", [
    ("2022.1", "Event", 123, "wrong-type", "INVALID_TARGET_TYPE"),
    ("2023.1", "Effect", 123, "wrong-short-id", "IDENTITY_MISMATCH"),
    ("2024.1", "AuxBus", 1, "bool", "IDENTITY_MISMATCH"),
    ("2025.1", "DialogueEvent", 123, "string", "IDENTITY_MISMATCH"),
    ("2022.1", "DialogueEvent", 123, "missing-short-id", "IDENTITY_MISMATCH"),
    ("2022.1", "DialogueEvent", 123, "null", "IDENTITY_MISMATCH"),
    ("2024.1", "Event", 123, "malformed-guid", "IDENTITY_MISMATCH"),
    ("2025.1", "Effect", 123, "empty", "AMBIGUOUS_IDENTITY"),
    ("2023.1", "AuxBus", 123, "duplicate", "AMBIGUOUS_IDENTITY"),
    ("2024.1", "DialogueEvent", 123, "collision", "AMBIGUOUS_IDENTITY"),
] + [("2023.1", "DialogueEvent", 3970659059, readback, error) for readback, error in [
    ("wrong-type", "INVALID_TARGET_TYPE"), ("wrong-short-id", "IDENTITY_MISMATCH"),
    ("bool", "IDENTITY_MISMATCH"), ("string", "IDENTITY_MISMATCH"),
    ("missing-short-id", "IDENTITY_MISMATCH"), ("null", "IDENTITY_MISMATCH"),
    ("malformed-guid", "IDENTITY_MISMATCH"), ("empty", "AMBIGUOUS_IDENTITY"),
    ("duplicate", "AMBIGUOUS_IDENTITY"), ("collision", "AMBIGUOUS_IDENTITY"),
]])
def test_definition_short_id_rejects_invalid_readback(
    version: str, object_type: str, number: int, readback: str, error: str,
) -> None:
    from wwise_waapi.operation_contracts import OperationContractError
    from wwise_waapi.operation_soundbank_definition import prepare_oracle

    inclusion = {"object_type": object_type, "identity": {"kind": "short_id", "value": number}, "filters": ["media"]}
    plan = {"soundbanks": [{"name": "Harbor", "expected_inclusions": [inclusion]}]}
    lookup = _definition_lookup(version, object_type, number)
    rows = _definition_rows(object_type, number, readback)

    def read(uri, args, options):
        assert uri == "ak.wwise.core.object.get"
        if args == {"waql": 'from type SoundBank where name = "Harbor" take 2'}:
            return {"return": []}
        assert args == lookup
        assert options == {"return": list(_SHORT_ID_FIELDS)}
        return {"return": rows}

    with pytest.raises(OperationContractError) as caught:
        prepare_oracle(plan, version=version, roles={}, read=read)
    assert caught.value.error_code == error
    details = caught.value.details
    if error == "AMBIGUOUS_IDENTITY":
        assert details["rows"] == rows
    elif readback == "missing-short-id":
        assert "shortId" not in details["row"]
    elif readback == "null":
        assert details["row"]["shortId"] is None
    elif readback == "bool":
        assert details["row"]["shortId"] is True
    else:
        assert details["row"] == rows[0]
    if error != "INVALID_TARGET_TYPE":
        assert details["short_id"] == number and type(details["short_id"]) is int


# Every supported lane still seals every directive and every decimal boundary.
# At the public boundary keep all three failures per lookup mechanism.
@pytest.mark.parametrize("version,object_type,number,readback,error", [
    (version, object_type, 123, "unique", None)
    for version in OPERATIONS["soundbank.processDefinitionFiles"]
    for object_type in _DEFINITION_DIRECTIVES
] + [
    (version, "DialogueEvent", number, "unique", None)
    for version in OPERATIONS["soundbank.processDefinitionFiles"]
    for number in (0, 2147483647, 2147483648, 3970659059, 4294967295)
] + [
    (version, object_type, number, readback, error)
    for version, object_type, number, mismatch, ambiguity in (
        ("2022.1", "Event", 1, "bool", "empty"),
        ("2023.1", "Effect", 123, "malformed-guid", "duplicate"),
        ("2024.1", "AuxBus", 123, "wrong-short-id", "collision"),
        ("2023.1", "DialogueEvent", 3970659059, "missing-short-id", "collision"),
        ("2025.1", "DialogueEvent", 4294967295, "null", "duplicate"),
    )
    for readback, error in (
        ("wrong-type", "INVALID_TARGET_TYPE"),
        (mismatch, "IDENTITY_MISMATCH"),
        (ambiguity, "AMBIGUOUS_IDENTITY"),
    )
] + [
    ("2023.1", "DialogueEvent", 3970659059, "short-id-drift", None),
])
def test_definition_short_id_draft_checks_and_seals_unique_guid(
    tmp_path: Path, version: str, object_type: str, number: int, readback: str, error: str | None,
) -> None:
    from tests.unit.test_operation_registry_soundbank import _project as project_fixture

    io_root, project = project_fixture(tmp_path)
    definition = Path(project["directories"]["root"]) / "Definition.tsv"
    directive, _ = _DEFINITION_DIRECTIVES[object_type]
    filters = "Event\tMedia" if object_type in {"Event", "DialogueEvent"} else "Structure\tMedia"
    definition.write_text(f"Harbor\t{directive}{number}\t{filters}\n", encoding="utf-8")
    lookup = _definition_lookup(version, object_type, number)
    rows = _definition_rows(object_type, number, readback)
    calls = []
    class Client:
        def call(self, uri, args=None, options=None):
            calls.append((uri, args, options))
            if uri == "ak.wwise.core.getInfo":
                info = _info()
                info["version"].update(year=int(version[:4]), displayName=f"v{version}.0.1")
                return info
            if uri == "ak.wwise.core.getProjectInfo":
                return project
            if uri == "ak.wwise.core.object.get":
                if args == lookup:
                    return {"return": rows}
                if args.get("from", {}).get("id") == [OBJECT_ID]:
                    return {"return": rows}
                return {"return": []}
            raise AssertionError((uri, args, options))
        def disconnect(self):
            pass
    client = Client()
    env = set_gateway_config(_env(tmp_path), wwise_version=version)
    def run(*argv):
        return gateway.execute_gateway(["--state-dir", str(tmp_path / "state"), *argv], env=env, client_factory=lambda _: client)
    code, started = run("draft-start", "soundbank.processDefinitionFiles")
    assert code == 0, started
    draft_id, authority = started["draft"]["draft_id"], started["task_authority"]
    code, declared = run("draft-declare-soundbank-plan", draft_id, "--task-authority", authority,
        "--expected-revision", "1", "--definition-file", str(definition), "--io-root", str(io_root))
    assert code == 0, declared
    code, checked = run("draft-check", draft_id, "--task-authority", authority, "--expected-revision", str(declared["draft"]["revision"]))
    assert ("ak.wwise.core.object.get", lookup,
            {"return": list(_SHORT_ID_FIELDS)}) in calls
    if error:
        assert code == 2 and checked["error_code"] == error, checked
        assert not any(uri == "ak.wwise.core.soundbank.processDefinitionFiles" for uri, _, _ in calls)
        assert not list((tmp_path / "state" / "transactions").glob("*"))
        return
    assert code == 0, checked
    code, previewed = run("preview-from-draft", draft_id, "--task-authority", authority,
        "--expected-revision", str(checked["draft"]["revision"]))
    assert code == 0, previewed
    stored = TransactionStore(tmp_path / "state").load_preview(previewed["transaction_id"])
    prepared = stored.artifact["prepared_operation"]
    document = prepared["verification_plan"]["plan"]["documents"][0]
    identity = document["rows"][0]["identity"]
    assert identity == {"kind": "short_id", "value": number, "source_format": "decimal"}
    assert type(identity["value"]) is int
    role = prepared["resolved_roles"]["definition.bank[0].inclusion[0]"]
    assert role["object"] == OBJECT_ID and role["row"]["shortId"] == number and type(role["row"]["shortId"]) is int
    assert not any(uri == "ak.wwise.core.soundbank.processDefinitionFiles" for uri, _, _ in calls)

    if readback == "short-id-drift":
        tx = previewed["transaction_id"]
        code, shown = run("transaction-show", tx)
        assert code == 0, shown
        code, confirmed = run("confirm", tx, "--confirmation-token", shown["confirmation"]["token"])
        assert code == 0, confirmed
        rows[0]["shortId"] = number + 1
        before_execute = len(calls)
        code, executed = run("execute", tx)
        assert code == 2 and executed["error_code"] == "ROLE_GUARD_MISMATCH", executed
        assert ("ak.wwise.core.object.get", {"from": {"id": [OBJECT_ID]}},
                {"return": list(_SHORT_ID_FIELDS)}) in calls[before_execute:]
        assert not any(uri == "ak.wwise.core.soundbank.processDefinitionFiles" for uri, _, _ in calls)


def test_generate_temporary_bank_preserves_memory_and_language_choices(tmp_path: Path) -> None:
    code, started = _offline(tmp_path, "draft-start", "soundbank.generate")
    assert code == 0, started
    draft_id, authority = started["draft"]["draft_id"], started["task_authority"]
    event = _bind(tmp_path, draft_id=draft_id, authority=authority, revision=1,
        object_id=OBJECT_ID, name="Play_Harbor", object_type="Event",
        path=r"\Events\Default Work Unit\Play_Harbor", role="event")
    code, declared = _declare_plan(tmp_path, "draft-declare-soundbank-plan", draft_id,
        "--task-authority", authority, "--expected-revision", "2",
        "--temporary-soundbank", "Harbor_Temporary", "nonlocalized",
        "--event", "Harbor_Temporary", event["bound_object"]["handle"],
        "--platform", "Windows", "--write-to-disk", "false",
        "--skip-languages", "false", "--language", "English(US)",
        "--io-root", str(tmp_path))
    assert code == 0, declared
    request = OperationDraftStore(tmp_path / "state").materialize_request(draft_id,
        task_authority=authority, expected_revision=3,
        schema_digest=gateway.operation_draft_schema_digest("soundbank.generate", "2025.1"),
        composer_digest=operation_composer_digest("soundbank.generate", "2025.1")).request
    assert request["arguments"] == {"soundbanks": [{"name": "Harbor_Temporary",
        "artifact_expectation": "nonlocalized", "temporary": True, "events": [{"kind": "id", "value": OBJECT_ID}]}],
        "platforms": ["Windows"], "write_to_disk": False, "skip_languages": False,
        "languages": ["English(US)"], "io_root": str(tmp_path)}


@pytest.mark.parametrize("selection", ["all", "temporary"])
def test_generation_business_choice_reaches_immutable_preview_and_truthful_verifier(tmp_path: Path, selection: str) -> None:
    from tests.unit.test_operation_registry_soundbank import _project as generation_project, GenerateReader, _row
    from wwise_waapi.operation_registry import verify_prepared_operation
    io_root, project = generation_project(tmp_path)
    bank = _row(BANK_ID, "Harbor", "SoundBank", r"\SoundBanks\Default Work Unit\Harbor")
    class Client:
        def call(self, uri, args=None, options=None):
            if uri == "ak.wwise.core.getInfo":
                return _info()
            if uri == "ak.wwise.core.object.get" and args.get("waql") == "from type SoundBank take 65":
                return {"return": [bank]}
            return GenerateReader(project)(uri, args, options)
        def disconnect(self):
            pass
    def run(*argv):
        return gateway.execute_gateway(["--state-dir", str(tmp_path / "state"), *argv],
            env=_env(tmp_path), client_factory=lambda _url: Client())
    code, started = run("draft-start", "soundbank.generate")
    assert code == 0, started
    draft_id, authority = started["draft"]["draft_id"], started["task_authority"]
    choice = ["--all-user-soundbanks", "nonlocalized"] if selection == "all" else ["--temporary-soundbank", "New_Bank", "nonlocalized"]
    code, declared = run("draft-declare-soundbank-plan", draft_id, "--task-authority", authority,
        "--expected-revision", "1", *choice, "--platform", "Mac", "--io-root", str(io_root),
        "--write-to-disk", "native-default", "--skip-languages", "native-default")
    assert code == 0, declared
    code, checked = run("draft-check", draft_id, "--task-authority", authority, "--expected-revision", "2")
    assert code == 0, checked
    code, previewed = run("preview-from-draft", draft_id, "--task-authority", authority,
        "--expected-revision", str(checked["draft"]["revision"]))
    assert code == 0, previewed
    stored = TransactionStore(tmp_path / "state").load_preview(previewed["transaction_id"])
    prepared = stored.artifact["prepared_operation"]
    assert "business_state_requires_artifacts" in json.dumps(previewed)
    assert "writeToDisk" not in prepared["dispatch"]["args"]
    assert "skipLanguages" not in prepared["dispatch"]["args"]
    assert prepared["dispatch"]["args"]["soundbanks"] == ([] if selection == "all" else [{"name": "New_Bank"}])
    verified = verify_prepared_operation(prepared, execution_result={"result": {}}, read_call=Client().call)
    assert verified.ok and verified.business_state_verified is False
    assert verified.status == "result_schema_checked"


def test_generate_explicit_empty_definition_and_language_choices_remain_selectable(tmp_path: Path) -> None:
    code, started = _offline(tmp_path, "draft-start", "soundbank.generate")
    assert code == 0, started
    draft_id, authority = started["draft"]["draft_id"], started["task_authority"]
    code, declared = _declare_plan(tmp_path, "draft-declare-soundbank-plan", draft_id,
        "--task-authority", authority, "--expected-revision", "1",
        "--temporary-soundbank", "Empty_Bank", "nonlocalized",
        "--empty-events", "Empty_Bank", "--empty-aux-busses", "Empty_Bank",
        "--empty-generation-inclusions", "Empty_Bank", "--all-languages",
        "--skip-languages", "false", "--platform", "Windows", "--io-root", str(tmp_path))
    assert code == 0, declared
    request = OperationDraftStore(tmp_path / "state").materialize_request(draft_id,
        task_authority=authority, expected_revision=2,
        schema_digest=gateway.operation_draft_schema_digest("soundbank.generate", "2025.1"),
        composer_digest=operation_composer_digest("soundbank.generate", "2025.1")).request
    assert request["arguments"]["soundbanks"] == [{"name": "Empty_Bank", "temporary": True,
        "artifact_expectation": "nonlocalized", "events": [], "aux_busses": [], "inclusions": []}]
    assert request["arguments"]["languages"] == []
    assert request["arguments"]["write_to_disk"] is True


@pytest.mark.parametrize("foreign_bank", [False, True])
def test_all_user_generation_supports_bound_bank_layout_overrides(tmp_path: Path, foreign_bank: bool) -> None:
    from tests.unit.test_operation_registry_soundbank import _project as generation_project, GenerateReader, _row
    from wwise_waapi.operation_registry import verify_prepared_operation, validate_prepared_roles
    io_root, project = generation_project(tmp_path)
    root_bank = _row(BANK_ID, "Harbor", "SoundBank", r"\SoundBanks\Default Work Unit\Harbor")
    voice_bank = _row(OBJECT_ID, "Dialogue", "SoundBank", r"\SoundBanks\Default Work Unit\Dialogue")
    class Client:
        def call(self, uri, args=None, options=None):
            if uri == "ak.wwise.core.getInfo":
                return _info()
            if uri == "ak.wwise.core.object.get":
                if args.get("waql") == "from type SoundBank take 65":
                    return {"return": [root_bank] if foreign_bank else [root_bank, voice_bank]}
                if args.get("from", {}).get("id") == [OBJECT_ID]:
                    return {"return": [voice_bank]}
            return GenerateReader(project)(uri, args, options)
        def disconnect(self):
            pass
    def run(*argv):
        return gateway.execute_gateway(["--state-dir", str(tmp_path / "state"), *argv],
            env=_env(tmp_path), client_factory=lambda _url: Client())
    code, started = run("draft-start", "soundbank.generate")
    assert code == 0, started
    draft_id, authority = started["draft"]["draft_id"], started["task_authority"]
    code, bound = run("draft-bind-object", draft_id, "--task-authority", authority,
        "--expected-revision", "1", "--object-id", OBJECT_ID, "--role", "soundbank")
    assert code == 0, bound
    code, invalid = run("draft-declare-soundbank-plan", draft_id, "--task-authority", authority,
        "--expected-revision", "2", "--all-user-soundbanks", "nonlocalized",
        "--soundbank-rebuild", bound["bound_object"]["handle"], "true",
        "--platform", "Mac", "--io-root", str(io_root))
    assert code == 2, invalid
    code, declared = run("draft-declare-soundbank-plan", draft_id, "--task-authority", authority,
        "--expected-revision", "2", "--all-user-soundbanks", "nonlocalized",
        "--all-user-bank-expectation", bound["bound_object"]["handle"], "localized",
        "--platform", "Mac", "--io-root", str(io_root))
    assert code == 0, declared
    code, checked = run("draft-check", draft_id, "--task-authority", authority, "--expected-revision", "3")
    if foreign_bank:
        assert code == 2 and checked["error_code"] == "INVALID_SCOPE", checked
        return
    assert code == 0, checked
    code, previewed = run("preview-from-draft", draft_id, "--task-authority", authority,
        "--expected-revision", str(checked["draft"]["revision"]))
    assert code == 0, previewed
    prepared = TransactionStore(tmp_path / "state").load_preview(previewed["transaction_id"]).artifact["prepared_operation"]
    assert validate_prepared_roles(prepared, read_call=Client().call)["ok"] is True
    assert prepared["dispatch"]["args"]["soundbanks"] == []
    assert prepared["dispatch"]["args"]["skipLanguages"] is False
    assert "all_user_bank_expectations" not in prepared["dispatch"]["args"]
    assert prepared["verification_plan"]["plan"]["scope"]["artifact_expectations"] == [
        {"name": "Harbor", "mode": "nonlocalized"}, {"name": "Dialogue", "mode": "localized"}]
    output = Path(project["platforms"][0]["soundBankPath"])
    output.mkdir(parents=True)
    (output / "Harbor.bnk").write_bytes(b"BKHD-Harbor")
    assert not verify_prepared_operation(prepared, execution_result={"result": {}}, read_call=Client().call).ok
    (output / "English(US)").mkdir()
    (output / "English(US)" / "Dialogue.bnk").write_bytes(b"BKHD-Dialogue")
    assert verify_prepared_operation(prepared, execution_result={"result": {}}, read_call=Client().call).ok
@pytest.mark.parametrize("version,fault", [(v, None) for v in ("2022.1", "2023.1", "2024.1", "2025.1")] +
    [("2025.1", f) for f in ("outside-setting", "empty-setting", "missing-setting", "wrong-project", "missing-field", "malformed-field", "live-setting-drift", "unsafe-setting", "setting-drift", "platform-drift", "source-drift", "missing-output", "extra-output", "explicit-output")])
def test_external_source_omitted_output_binds_live_project_platform_setting(tmp_path, version, fault):
    from tests.unit.test_operation_registry_soundbank import _project as project_fixture
    io_root, project = project_fixture(tmp_path)
    project_root = Path(project["directories"]["root"])
    project["directories"]["cache"] = str(io_root / "custom-cache")
    project["platforms"][0]["name"] = "StudioMac"
    source = project_root / "external.wav"
    source.write_bytes(b"RIFF" + b"0" * 64)
    source_list = project_root / "external.wsources"
    source_list.write_text('<ExternalSourcesList SchemaVersion="1"><Source Path="external.wav" /></ExternalSourcesList>', encoding="utf-8")
    import xml.etree.ElementTree as ET
    document = ET.Element("WwiseDocument", {"Type": "Project", "SchemaVersion":
        {"2022.1": "110", "2023.1": "119", "2024.1": "123", "2025.1": "133"}[version],
        "WwiseVersion": f"v{version}.0", "WwiseBuild": "1"})
    owning_project = ET.SubElement(ET.SubElement(document, "ProjectInfo"), "Project", {"Name": project["name"], "ID": project["id"]})
    platforms = ET.SubElement(owning_project, "Platforms")
    ET.SubElement(platforms, "Platform", {"Name": "StudioMac", "ReferencePlatform": "Mac", "ID": project["platforms"][0]["id"]})
    properties = ET.SubElement(owning_project, "PropertyList")
    setting = ET.SubElement(properties, "Property", {"Name": "ExternalSourcesOutputPath", "Type": "string"})
    value = ET.SubElement(ET.SubElement(setting, "ValueList"), "Value", {"Platform": "StudioMac"})
    value.text = "../external-output/StudioMac"
    # The same token exists in shared/override class metadata. It is not the
    # owning Project setting and must never supply this operation's output.
    decoy = ET.SubElement(ET.SubElement(document, "SharedPropertyList"), "Property", {"Name": "ExternalSourcesOutputPath", "Type": "string"})
    ET.SubElement(ET.SubElement(decoy, "ValueList"), "Value").text = "wrong-scope"
    output = io_root / "external-output" / "StudioMac" / "external.wem"
    if fault == "outside-setting":
        value.text = "../../unowned-output"
    elif fault == "empty-setting":
        value.text = ""
    elif fault == "missing-setting":
        properties.remove(setting)
    elif fault == "unsafe-setting":
        value.text = "$(Unbound)/external"
    project_file = Path(project["path"])
    project_file.write_bytes(ET.tostring(document, encoding="utf-8", xml_declaration=True))
    if fault in {"empty-setting", "missing-setting"}:
        output = project_root / ".cache" / "ExternalSources" / "StudioMac" / "external.wem"
    live_value = None
    calls = []
    class Client:
        def call(self, uri, args=None, options=None):
            calls.append((uri, args, options))
            if uri == "ak.wwise.core.getInfo":
                info = _info()
                info["version"].update(year=int(version[:4]), displayName=f"v{version}.0.1")
                return info
            if uri == "ak.wwise.core.getProjectInfo":
                return project
            if uri == "ak.wwise.core.object.get":
                assert args == {"from": {"id": [project["id"]]}}
                assert options == {"return": ["id", "@ExternalSourcesOutputPath"], "platform": project["platforms"][0]["id"]}
                row = {"id": BANK_ID if fault == "wrong-project" else project["id"]}
                if fault != "missing-field":
                    actual = live_value if live_value is not None else (value.text or "") if fault != "missing-setting" else ""
                    row["@ExternalSourcesOutputPath"] = 123 if fault == "malformed-field" else actual
                return {"return": [row]}
            if uri == "ak.wwise.core.soundbank.convertExternalSources":
                expected_row = {"input": str(source_list), "platform": project["platforms"][0]["id"]}
                if fault == "explicit-output":
                    expected_row["output"] = str(output.parent)
                assert args == {"sources": [expected_row]}
                output.parent.mkdir(parents=True, exist_ok=True)
                if fault != "missing-output":
                    output.write_bytes(b"WEM!" + b"1" * 32)
                if fault == "extra-output":
                    (output.parent / "unplanned.tmp").write_bytes(b"unexpected")
                return {}
            raise AssertionError((uri, args, options))
        def disconnect(self):
            pass
    env = set_gateway_config(_env(tmp_path), wwise_version=version)
    def run(*argv):
        return gateway.execute_gateway(["--state-dir", str(tmp_path / "state"), *argv], env=env, client_factory=lambda _: Client())
    code, started = run("draft-start", "soundbank.convertExternalSources")
    assert code == 0, started
    draft, authority = started["draft"]["draft_id"], started["task_authority"]
    explicit_output = [str(output.parent)] if fault == "explicit-output" else []
    code, declared = run("draft-declare-soundbank-plan", draft, "--task-authority", authority,
        "--expected-revision", "1", "--source", str(source_list), "StudioMac", *explicit_output, "--io-root", str(io_root))
    assert code == 0, declared
    code, checked = run("draft-check", draft, "--task-authority", authority, "--expected-revision", str(declared["draft"]["revision"]))
    if fault in {"outside-setting", "wrong-project", "missing-field", "malformed-field", "unsafe-setting"}:
        assert code == 2, checked
        assert not any(uri.endswith("convertExternalSources") for uri, _, _ in calls)
        return
    assert code == 0, checked
    code, preview = run("preview-from-draft", draft, "--task-authority", authority, "--expected-revision", str(checked["draft"]["revision"]))
    assert code == 0, preview
    prepared = TransactionStore(tmp_path / "state").load_preview(preview["transaction_id"]).artifact["prepared_operation"]
    assert prepared["verification_plan"]["plan"]["requests"][0]["output_root"] == str(output.parent)
    tx = preview["transaction_id"]
    code, shown = run("transaction-show", tx)
    assert code == 0, shown
    code, confirmed = run("confirm", tx, "--confirmation-token", shown["confirmation"]["token"])
    assert code == 0, confirmed
    if fault == "live-setting-drift":
        live_value = "../different-live-output/StudioMac"
    elif fault == "setting-drift":
        value.text = "../different-output/StudioMac"
        project_file.write_bytes(ET.tostring(document, encoding="utf-8", xml_declaration=True))
    elif fault == "platform-drift":
        project["platforms"][0]["baseName"] = "ChangedMac"
    elif fault == "source-drift":
        source.write_bytes(b"changed-source")
    code, executed = run("execute", tx)
    if fault in {"setting-drift", "live-setting-drift", "platform-drift", "source-drift"}:
        assert code == 2 and executed["error_code"] == "ROLE_GUARD_MISMATCH", executed
        assert not any(uri.endswith("convertExternalSources") for uri, _, _ in calls)
        return
    assert code == 0, executed
    code, verified = run("verify", tx)
    if fault in {"missing-output", "extra-output"}:
        assert code == 2, verified
    else:
        assert code == 0, verified
        assert output.is_file()
        assert source.read_bytes() == b"RIFF" + b"0" * 64
    assert sum(uri.endswith("convertExternalSources") for uri, _, _ in calls) == 1


@pytest.mark.parametrize("version", ("2022.1", "2023.1", "2024.1", "2025.1"))
@pytest.mark.parametrize("scenario,fault", [("repeated", fault) for fault in ("none", "file-drift", "identity-drift", "outside-root")]
    + [(kind, "none") for kind in ("State", "Switch", "Trigger", "duplicate-row", "nonempty")]
    + [("State", fault) for fault in ("sync-wrong-type", "sync-wrong-parent", "sync-ambiguous", "sync-drift")])
def test_definition_ordered_repeated_bank_files_disclose_result_only_before_authorization(
    tmp_path: Path, version: str, scenario: str, fault: str,
) -> None:
    from tests.unit.test_operation_registry_soundbank import _project as project_fixture, DefinitionReader, EVENT_ID
    io_root, project = project_fixture(tmp_path)
    root = Path(project["directories"]["root"])
    first, second = root / "first.tsv", root / "second.tsv"
    first.write_text(f"Gameplay_Main\t{EVENT_ID}\tEvent\n", encoding="utf-8")
    second.write_text(f"Gameplay_Main\t{EVENT_ID}\tMedia\n", encoding="utf-8")
    if fault == "outside-root":
        second = tmp_path / "unowned.tsv"
        second.write_text(f"Gameplay_Main\t{EVENT_ID}\tMedia\n", encoding="utf-8")
    is_sync = scenario in {"State", "Switch", "Trigger"}
    if scenario == "duplicate-row":
        second.write_text(f"Gameplay_Main\t{EVENT_ID}\tEvent\nGameplay_Main\t{EVENT_ID}\tMedia\n", encoding="utf-8")
    if is_sync:
        names = '\t"Weather"\t"Rain"\n' if scenario == "Switch" else "\tWeather\tRain\n"
        second.write_text("Gameplay_Main\t-GameSyncExclusion\t" + scenario +
            (names if scenario != "Trigger" else "\tLightning\n"), encoding="utf-8")
    files = [second, first] if scenario == "repeated" else [second]
    reader = DefinitionReader(project, version=version)
    if scenario == "nonempty":
        reader.target_exists = True
    group_id = "{CCCCCCCC-CCCC-CCCC-CCCC-CCCCCCCCCCCC}"
    sync_id = "{DDDDDDDD-DDDD-DDDD-DDDD-DDDDDDDDDDDD}"
    group = {"id": group_id, "name": "Weather", "type": scenario + "Group", "path": "\\Game Syncs\\Weather"}
    sync = {"id": sync_id, "name": "Lightning" if scenario == "Trigger" else "Rain", "type": scenario,
        "path": "\\Game Syncs\\Weather\\Rain", "parent": {"id": group_id}}
    if fault == "sync-wrong-type":
        sync["type"] = "Sound"
    elif fault == "sync-wrong-parent":
        sync["parent"] = {"id": EVENT_ID}
    calls = []
    class Client:
        def call(self, uri, args=None, options=None):
            calls.append((uri, args, options))
            if uri == "ak.wwise.core.getInfo":
                info = _info()
                info["version"].update(year=int(version[:4]), displayName=f"v{version}.0.1")
                return info
            if uri.endswith("processDefinitionFiles"):
                assert args == {"files": list(map(str, files))}
                # Deliberately no synthetic union or target creation: an empty
                # native result cannot prove any undocumented merge outcome.
                return {}
            if is_sync and uri == "ak.wwise.core.object.get":
                query = args.get("waql", "")
                if f"from type {scenario}Group " in query:
                    return {"return": [group]}
                if "select children" in query or "from type Trigger " in query:
                    return {"return": [sync, sync] if fault == "sync-ambiguous" else [sync]}
                if args.get("from", {}).get("id") == [group_id]:
                    return {"return": [group]}
                ids = args.get("from", {}).get("id", [])
                if sync_id in ids:
                    return {"return": [row for row in [reader.event, reader.control, group, sync] if row["id"] in ids]}
            if uri == "ak.wwise.core.object.get" and len(args.get("from", {}).get("id", [])) > 1:
                ids = args["from"]["id"]
                return {"return": [row for row in [reader.event, reader.control, reader.target] if row["id"] in ids]}
            return reader(uri, args or {}, options or {})
        def disconnect(self):
            pass
    env = set_gateway_config(_env(tmp_path), wwise_version=version)
    def run(*argv):
        return gateway.execute_gateway(["--state-dir", str(tmp_path / "state"), *argv], env=env, client_factory=lambda _: Client())
    code, started = run("draft-start", "soundbank.processDefinitionFiles")
    assert code == 0, started
    draft, authority = started["draft"]["draft_id"], started["task_authority"]
    code, declared = run("draft-declare-soundbank-plan", draft, "--task-authority", authority,
        "--expected-revision", "1", *[value for path in files for value in ("--definition-file", str(path))], "--io-root", str(io_root))
    assert code == 0, json.dumps(declared, indent=2)
    code, checked = run("draft-check", draft, "--task-authority", authority, "--expected-revision", "2")
    if fault in {"sync-wrong-type", "sync-wrong-parent", "sync-ambiguous"}:
        assert code == 2 and checked["error_code"] == ("AMBIGUOUS_IDENTITY" if fault == "sync-ambiguous" else "IDENTITY_MISMATCH"), checked
        assert not any(uri.endswith("processDefinitionFiles") for uri, _, _ in calls)
        return
    if fault == "outside-root":
        assert code == 2 and checked["error_code"] == "PATH_OUTSIDE_IO_ROOT", checked
        assert not any(uri.endswith("processDefinitionFiles") for uri, _, _ in calls)
        return
    assert code == 0, checked
    code, preview = run("preview-from-draft", draft, "--task-authority", authority, "--expected-revision", str(checked["draft"]["revision"]))
    assert code == 0, preview
    tx = preview["transaction_id"]
    prepared = TransactionStore(tmp_path / "state").load_preview(tx).artifact["prepared_operation"]
    assert prepared["dispatch"]["args"] == {"files": list(map(str, files))}
    documents = prepared["verification_plan"]["plan"]["documents"]
    assert [row["path"] for row in documents] == list(map(str, files))
    assert len({row["file_proof"]["sha256"] for row in documents}) == len(files)
    assert prepared["verification_plan"]["definition_oracle"]["banks"][0]["expected_inclusions"] is None
    assert "result_schema_only" in json.dumps(preview)
    code, shown = run("transaction-show", tx)
    assert code == 0 and "result_schema_only" in json.dumps(shown), shown
    code, confirmed = run("confirm", tx, "--confirmation-token", shown["confirmation"]["token"])
    assert code == 0, confirmed
    if fault == "file-drift":
        second.write_text("changed", encoding="utf-8")
    elif fault == "identity-drift":
        reader.event["name"] = "Changed"
    elif fault == "sync-drift":
        sync["name"] = "Changed"
    code, executed = run("execute", tx)
    if fault in {"file-drift", "identity-drift", "sync-drift"}:
        assert code == 2 and executed["error_code"] == "ROLE_GUARD_MISMATCH", executed
        assert not any(uri.endswith("processDefinitionFiles") for uri, _, _ in calls)
        return
    assert code == 0, executed
    code, verified = run("verify", tx)
    assert code == 0, verified
    assert verified["verification"]["status"] == "result_schema_checked"
    assert verified["verification"]["business_state_verified"] is False
    code, replay = run("execute", tx)
    assert code == 2, replay
    assert sum(uri.endswith("processDefinitionFiles") for uri, _, _ in calls) == 1


@pytest.mark.parametrize("version", ['2025.1'])
@pytest.mark.parametrize("columns,error", [
    ("-State\tWeather\tRain", "INVALID_DEFINITION_ROW"),
    ("State\tWeather", "INVALID_DEFINITION_ROW"),
    ("State\tWeather\tRain\tMedia", "INVALID_DEFINITION_ROW"),
    ("Trigger\tLightning\tMedia", "INVALID_DEFINITION_ROW"),
    ("Trigger\t123", "INVALID_DEFINITION_IDENTITY"),
    ("Switch\tWeather\t0x123", "INVALID_DEFINITION_IDENTITY"),
    ("Trigger\t{22222222-2222-2222-2222-222222222222}", "INVALID_DEFINITION_IDENTITY"),
])
def test_definition_gamesync_invalid_forms_stop_at_public_check(tmp_path: Path, version: str, columns: str, error: str) -> None:
    from tests.unit.test_operation_registry_soundbank import _project as project_fixture
    io_root, project = project_fixture(tmp_path)
    definition = Path(project["directories"]["root"]) / "invalid.tsv"
    definition.write_text("Harbor\t-GameSyncExclusion\t" + columns + "\n", encoding="utf-8")
    calls = []
    class Client:
        def call(self, uri, args=None, options=None):
            calls.append(uri)
            if uri == "ak.wwise.core.getInfo":
                info = _info()
                info["version"].update(year=int(version[:4]), displayName=f"v{version}.0.1")
                return info
            if uri == "ak.wwise.core.getProjectInfo":
                return project
            pytest.fail(f"Invalid Definition dispatched {uri}")
        def disconnect(self):
            pass
    env = set_gateway_config(_env(tmp_path), wwise_version=version)
    def run(*argv):
        return gateway.execute_gateway(["--state-dir", str(tmp_path / "state"), *argv], env=env, client_factory=lambda _: Client())
    code, started = run("draft-start", "soundbank.processDefinitionFiles")
    assert code == 0, started
    draft, authority = started["draft"]["draft_id"], started["task_authority"]
    code, declared = run("draft-declare-soundbank-plan", draft, "--task-authority", authority,
        "--expected-revision", "1", "--definition-file", str(definition), "--io-root", str(io_root))
    assert code == 0, declared
    code, rejected = run("draft-check", draft, "--task-authority", authority, "--expected-revision", "2")
    assert code == 2 and rejected["error_code"] == error, rejected
    assert not any(uri.endswith("processDefinitionFiles") for uri in calls)
    assert not list((tmp_path / "state" / "transactions").glob("*.json"))


class GenerationPlatformFlow:
    """Public Gateway flow with two independently declared project platforms."""
    def __init__(self, tmp_path, version):
        from tests.unit.test_operation_registry_soundbank import _project as generation_project, _copy_2021_project, WWISE_2021_PROJECT_ID
        from copy import deepcopy
        self.tmp_path, self.version, self.calls = tmp_path, version, []
        if version == '2021.1':
            self.io_root, self.project_file = _copy_2021_project(tmp_path)
            self.project = {'id': WWISE_2021_PROJECT_ID, 'name': 'SampleProject', 'path': str(self.project_file)}
            self.expected_ids = ['{9C6217D5-DD11-4795-87C1-6CE02853C541}', '{6E0CB257-C6C8-4C5C-8366-2740DFC441EC}']
        else:
            self.io_root, self.project = generation_project(tmp_path)
            self.project_file = Path(self.project['path'])
            windows = deepcopy(self.project['platforms'][0])
            windows.update(id='{EEEEEEEE-EEEE-EEEE-EEEE-EEEEEEEEEEEE}', name='Windows', baseName='Windows',
                soundBankPath=str(self.project_file.parent / 'GeneratedSoundBanks/Windows'),
                copiedMediaPath=str(self.project_file.parent / 'GeneratedSoundBanks/Windows/Media'))
            self.project['platforms'].append(windows)
            self.expected_ids = ['{BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB}', '{EEEEEEEE-EEEE-EEEE-EEEE-EEEEEEEEEEEE}']
        self.env = set_gateway_config(_env(tmp_path), wwise_version=version)

    def call(self, uri, args=None, options=None):
        self.calls.append((uri, args, options))
        if uri == 'ak.wwise.core.getInfo':
            info = _info()
            info['version'].update(year=int(self.version[:4]), displayName=f'v{self.version}.0.1')
            return info
        if uri == 'ak.wwise.core.getProjectInfo':
            return self.project
        if uri == 'ak.wwise.core.object.get':
            if 'SoundBank' in args.get('waql', ''):
                return {'return': []}
            return {'return': [{'id': self.project['id'], 'name': 'SampleProject', 'type': 'Project',
                'path': '\\', 'filePath': str(self.project_file), 'workunitIsDirty': False}]}
        if uri == 'ak.wwise.core.soundbank.generate':
            return {}
        raise AssertionError((uri, args, options))

    def disconnect(self):
        pass

    def run(self, *argv):
        return gateway.execute_gateway(['--state-dir', str(self.tmp_path / 'state'), *argv],
            env=self.env, client_factory=lambda _: self)

    def start(self):
        code, started = self.run('draft-start', 'soundbank.generate')
        assert code == 0, started
        self.draft, self.authority = started['draft']['draft_id'], started['task_authority']
        return started

    def declare(self, *platform_flags):
        return self.run('draft-declare-soundbank-plan', self.draft, '--task-authority', self.authority,
            '--expected-revision', '1', '--temporary-soundbank', 'Platform_Bank', 'nonlocalized',
            *platform_flags, '--io-root', str(self.io_root), '--write-to-disk', 'false')

    def preview(self):
        code, checked = self.run('draft-check', self.draft, '--task-authority', self.authority, '--expected-revision', '2')
        assert code == 0, checked
        code, previewed = self.run('preview-from-draft', self.draft, '--task-authority', self.authority,
            '--expected-revision', str(checked['draft']['revision']))
        assert code == 0, previewed
        self.tx = previewed['transaction_id']
        self.prepared = TransactionStore(self.tmp_path / 'state').load_preview(self.tx).artifact['prepared_operation']
        return previewed


@pytest.mark.parametrize('version', OPERATIONS['soundbank.generate'])
@pytest.mark.parametrize('selection', ['all', 'subset'])
def test_generate_explicit_all_platforms_reaches_bounded_immutable_preview(tmp_path, version, selection):
    flow = GenerationPlatformFlow(tmp_path, version)
    if selection == 'all':
        code, schema = flow.run('--version', version, 'operation-schema', 'soundbank.generate')
        assert code == 0, schema
        declaration = schema['business_adapter']['declaration']
        assert declaration['schema']['properties']['all_platforms']['const'] is True
        assert declaration['schema']['oneOf'] == [
            {'required': ['platforms'], 'not': {'required': ['all_platforms']}},
            {'required': ['all_platforms'], 'not': {'required': ['platforms']}}]
    started = flow.start()
    assert '--all-platforms' in json.dumps(started)
    code, declared = flow.declare(*(['--all-platforms'] if selection == 'all' else ['--platform', 'Mac']))
    assert code == 0, declared
    previewed = flow.preview()
    scope = flow.prepared['verification_plan']['plan']['scope']
    assert scope['all_platforms'] is (selection == 'all')
    assert scope['all_platform_scope_strategy'] == ('bounded_live_enumeration' if selection == 'all' else None)
    assert scope['implicit_all_platforms_allowed'] is False
    expected = flow.expected_ids if selection == 'all' else flow.expected_ids[:1]
    assert flow.prepared['dispatch']['args']['platforms'] == expected
    assert [row['name'] for row in scope['platforms']] == (['Mac', 'Windows'] if selection == 'all' else ['Mac'])
    assert [row['id'] for row in flow.prepared['verification_plan']['plan']['artifact_plan']['platforms']] == expected
    assert ('all_platforms' in json.dumps(previewed)) is (selection == 'all')
    assert 'Mac' in json.dumps(previewed)
    visible_scope = previewed['preview_summary']['verification_plan']['verification_scope']
    if selection == 'all':
        assert 'Windows' in json.dumps(previewed)
        assert [(row['id'], row['name']) for row in visible_scope['all_configured_platforms']] == list(zip(expected, ['Mac', 'Windows']))
        assert visible_scope['platform_scope_strategy'] == 'bounded_live_enumeration'
        for visible, planned in zip(visible_scope['all_configured_platforms'], flow.prepared['verification_plan']['plan']['artifact_plan']['platforms']):
            assert visible['bank_output_root'] == planned['soundBankPath']
            assert visible['copied_media_output_root'] == planned['copiedMediaPath']
    else:
        assert 'all_configured_platforms' not in visible_scope
    assert not any(uri.endswith('soundbank.generate') for uri, _, _ in flow.calls)
    # The new scope choice does not authorize its own execution.
    code, refused = flow.run('execute', flow.tx)
    assert code == 2, refused
    assert not any(uri.endswith('soundbank.generate') for uri, _, _ in flow.calls)
    code, shown = flow.run('transaction-show', flow.tx)
    assert code == 0, shown
    code, confirmed = flow.run('confirm', flow.tx, '--confirmation-token', shown['confirmation']['token'])
    assert code == 0, confirmed
    code, executed = flow.run('execute', flow.tx)
    assert code == 0, executed
    code, verified = flow.run('verify', flow.tx)
    assert code == 0, verified
    flow.run('execute', flow.tx)
    assert sum(uri.endswith('soundbank.generate') for uri, _, _ in flow.calls) == 1


@pytest.mark.parametrize('version', ['2025.1'])
@pytest.mark.parametrize('selection', ['missing', 'contradictory'])
def test_generate_platform_selection_is_explicit_and_invalid_declaration_is_atomic(tmp_path, version, selection):
    flow = GenerationPlatformFlow(tmp_path, version)
    flow.start()
    code, rejected = flow.declare(*([] if selection == 'missing' else ['--all-platforms', '--platform', 'Mac']))
    assert code == 2, rejected
    assert not any(uri.endswith('soundbank.generate') for uri, _, _ in flow.calls)
    # The same revision remains usable with one explicit narrow selector.
    code, declared = flow.declare('--platform', 'Mac')
    assert code == 0, declared


@pytest.mark.parametrize('version,fault', [('2021.1', 'platform-added'), ('2025.1', 'platform-added'), ('2025.1', 'configuration')])
def test_generate_all_platforms_revalidates_scope_and_configuration_before_one_write(tmp_path, version, fault):
    flow = GenerationPlatformFlow(tmp_path, version)
    flow.start()
    code, declared = flow.declare('--all-platforms')
    assert code == 0, declared
    flow.preview()
    code, shown = flow.run('transaction-show', flow.tx)
    assert code == 0, shown
    code, confirmed = flow.run('confirm', flow.tx, '--confirmation-token', shown['confirmation']['token'])
    assert code == 0, confirmed
    if fault == 'configuration':
        set_gateway_config(flow.env, waapi_port=31338)
    elif version == '2021.1':
        import xml.etree.ElementTree as ET
        tree = ET.parse(flow.project_file)
        platforms = tree.find('./ProjectInfo/Project/Platforms')
        ET.SubElement(platforms, 'Platform', {'Name': 'Linux', 'ReferencePlatform': 'Linux',
            'ID': '{FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF}'})
        tree.write(flow.project_file, encoding='utf-8', xml_declaration=True)
    else:
        from copy import deepcopy
        added = deepcopy(flow.project['platforms'][0])
        added.update(id='{FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF}', name='NewMac')
        flow.project['platforms'].append(added)
    code, rejected = flow.run('execute', flow.tx)
    assert code == 2, rejected
    if fault == 'configuration':
        assert rejected['error_code'] == 'GatewayInputError'
        assert 'configuration changed' in rejected['message']
    else:
        assert rejected['error_code'] == 'ROLE_GUARD_MISMATCH'
    assert not any(uri.endswith('soundbank.generate') for uri, _, _ in flow.calls)


@pytest.mark.parametrize('fault', ['empty', 'duplicate', 'oversized'])
def test_generate_all_platform_inventory_fails_closed_before_preview(tmp_path, fault):
    from copy import deepcopy
    flow = GenerationPlatformFlow(tmp_path, '2025.1')
    if fault == 'empty':
        flow.project['platforms'] = []
    elif fault == 'duplicate':
        flow.project['platforms'].append(deepcopy(flow.project['platforms'][0]))
    else:
        for index in range(15):
            added = deepcopy(flow.project['platforms'][0])
            added.update(id=f'{{{index + 1:08X}-FFFF-FFFF-FFFF-FFFFFFFFFFFF}}', name=f'Platform_{index}')
            flow.project['platforms'].append(added)
    flow.start()
    code, declared = flow.declare('--all-platforms')
    assert code == 0, declared
    code, rejected = flow.run('draft-check', flow.draft, '--task-authority', flow.authority, '--expected-revision', '2')
    assert code == 2, rejected
    assert rejected['error_code'] == ('DUPLICATE_SCOPE' if fault == 'duplicate' else 'INVALID_SCOPE'), rejected
    assert not any(uri.endswith('soundbank.generate') for uri, _, _ in flow.calls)
