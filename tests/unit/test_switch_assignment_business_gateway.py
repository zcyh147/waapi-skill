from __future__ import annotations

import importlib.util
import json
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest

from wwise_waapi.operation_composer import operation_composer_digest
from wwise_waapi.operation_drafts import OperationDraftStore


SCRIPT_PATH = (
    Path(__file__).resolve().parents[2]
    / "skills"
    / "waapi-skill"
    / "scripts"
    / "gateway.py"
)
SPEC = importlib.util.spec_from_file_location(
    "waapi_switch_assignment_business_gateway_script",
    SCRIPT_PATH,
)
assert SPEC is not None and SPEC.loader is not None
gateway = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gateway
SPEC.loader.exec_module(gateway)


PROJECT_ID = "{AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}"
CONTAINER_ID = "{11111111-1111-1111-1111-111111111111}"
CHILD_ID = "{22222222-2222-2222-2222-222222222222}"
VALUE_ID = "{33333333-3333-3333-3333-333333333333}"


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
            raise AssertionError(
                f"Unexpected WAAPI call: {uri} {args!r} {options!r}"
            )
        return values.popleft()

    def disconnect(self) -> None:
        return None


class StaleCheckClient:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.calls: list[tuple[str, Any, Any]] = []

    def call(self, uri: str, args: Any = None, options: Any = None) -> Any:
        self.calls.append((uri, args, options))
        if uri == "ak.wwise.core.getInfo":
            return _info()
        if uri == "ak.wwise.core.getProjectInfo":
            return _project(self.tmp_path)
        if uri == "ak.wwise.core.object.get":
            return {
                "return": [
                    {
                        "id": CONTAINER_ID,
                        "name": "Footsteps",
                        "type": "SwitchContainer",
                        "path": (
                            r"\Actor-Mixer Hierarchy\Default Work Unit\Footsteps"
                        ),
                    },
                    {
                        "id": CHILD_ID,
                        "name": "Snow_Step",
                        "type": "Sound",
                        "path": (
                            r"\Actor-Mixer Hierarchy\Default Work Unit\Moved\Snow_Step"
                        ),
                    },
                    {
                        "id": VALUE_ID,
                        "name": "Snow",
                        "type": "Switch",
                        "path": r"\Switches\Default Work Unit\Surface\Snow",
                    },
                ]
            }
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


def _project(tmp_path: Path) -> dict[str, Any]:
    path = tmp_path / "project" / "SampleProject.wproj"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<Project />\n", encoding="utf-8")
    return {"id": PROJECT_ID, "name": "SampleProject", "path": str(path)}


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


def _offline(tmp_path: Path, *argv: str) -> tuple[int, dict[str, Any]]:
    return gateway.execute_gateway(
        ["--state-dir", str(tmp_path / "state"), *argv],
        env=_env(tmp_path),
        client_factory=lambda url: pytest.fail(f"offline command connected to {url}"),
    )


def _bind(
    tmp_path: Path,
    *,
    draft_id: str,
    authority: str,
    revision: int,
    role: str,
    object_id: str,
    name: str,
    object_type: str,
    path: str,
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
            "--role",
            role,
            "--object-id",
            object_id,
        ],
        env=_env(tmp_path),
        client_factory=lambda _url: client,
    )
    assert code == 0, payload
    return payload


def test_switch_assignment_continuation_owns_the_next_binding_role(
    tmp_path: Path,
) -> None:
    code, started = _offline(
        tmp_path,
        "draft-start",
        "switchContainer.addAssignment",
    )

    assert code == 0, started
    binding = started["draft"]["next_action_binding"]["object_binding"]
    assert binding["next_role"] == "switch_container"
    assert binding["by_id"]["fixed_argv_prefix"][-2:] == [
        "--role",
        "switch_container",
    ]
    assert binding["by_path_segments"]["fixed_argv_prefix"][-2:] == [
        "--role",
        "switch_container",
    ]


def test_switch_assignment_binds_named_child_from_complete_parent_without_query(
    tmp_path: Path,
) -> None:
    code, started = _offline(
        tmp_path,
        "draft-start",
        "switchContainer.removeAssignment",
    )
    assert code == 0, started
    draft_id = started["draft"]["draft_id"]
    authority = started["task_authority"]
    container = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=1,
        role="switch_container",
        object_id=CONTAINER_ID,
        name="Player_Footsteps",
        object_type="SwitchContainer",
        path=(
            r"\Containers\Default Work Unit\WAAPI Skill Integration V2"
            r"\PlayerFootstepsMaintenance\Player_Footsteps"
        ),
    )

    binding = container["draft"]["next_action_binding"]["object_binding"]
    by_path = binding["by_path_segments"]
    assert re.search(
        r"['\"]?--role['\"]?\s+['\"]?child['\"]?$",
        by_path["fixed_argv_prefix_copy"],
    )
    scoped = by_path["scoped_child_of_complete_parent"]
    assert scoped["append_child"] == [
        "--scoped-child-name",
        "<exact-direct-child-name>",
    ]
    assert scoped["append_parent_repeated"] == [
        "--parent-path-segment",
        "<one-exact-parent-path-segment-without-separators>",
    ]
    assert scoped["direct_query_before_binding"] == "forbidden"

    child_path = (
        r"\Containers\Default Work Unit\WAAPI Skill Integration V2"
        r"\PlayerFootstepsMaintenance\Player_Footsteps\Mud"
    )
    client = FakeClient(
        {
            "ak.wwise.core.getInfo": [_info()],
            "ak.wwise.core.getProjectInfo": [_project(tmp_path)],
            "ak.wwise.core.object.get": [
                {
                    "return": [
                        {
                            "id": CHILD_ID,
                            "name": "Mud",
                            "type": "RandomSequenceContainer",
                            "path": child_path,
                        }
                    ]
                },
                {"return": [{"id": CHILD_ID, "@RandomOrSequence": 1}]},
            ],
        }
    )
    bind_code, bound = gateway.execute_gateway(
        [
            "--state-dir",
            str(tmp_path / "state"),
            "draft-bind-object",
            draft_id,
            "--task-authority",
            authority,
            "--expected-revision",
            "2",
            "--role",
            "child",
            "--scoped-child-name",
            "Mud",
            "--parent-path-segment",
            "Containers",
            "--parent-path-segment",
            "Default Work Unit",
            "--parent-path-segment",
            "WAAPI Skill Integration V2",
            "--parent-path-segment",
            "PlayerFootstepsMaintenance",
            "--parent-path-segment",
            "Player_Footsteps",
        ],
        env=_env(tmp_path),
        client_factory=lambda _url: client,
    )

    assert bind_code == 0, bound
    object_get = next(
        call for call in client.calls if call[0] == "ak.wwise.core.object.get"
    )
    assert object_get[1] == {"from": {"path": [child_path]}}
    assert bound["bound_object"]["name"] == "Mud"
    assert bound["bound_object"]["business_kind"] == "random-container"


def test_scoped_child_binding_rejects_missing_complete_parent_before_connecting(
    tmp_path: Path,
) -> None:
    code, started = _offline(
        tmp_path,
        "draft-start",
        "switchContainer.removeAssignment",
    )

    bind_code, rejected = gateway.execute_gateway(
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
            "switch_container",
            "--scoped-child-name",
            "Mud",
        ],
        env=_env(tmp_path),
        client_factory=lambda url: pytest.fail(f"invalid input connected to {url}"),
    )

    assert bind_code == 2
    assert rejected["error_code"] == "GatewayInputError"
    assert "requires one complete parent path" in rejected["message"]


@pytest.mark.parametrize(
    "operation",
    (
        "switchContainer.addAssignment",
        "switchContainer.removeAssignment",
    ),
)
def test_gateway_binds_three_roles_then_materializes_assignment(
    tmp_path: Path,
    operation: str,
) -> None:
    start_code, started = _offline(tmp_path, "draft-start", operation)
    assert start_code == 0, started
    assert started["draft"]["allowed_actions"] == ["bind-object"]
    assert "typed_operation" not in started
    assert started["draft"]["next_action_binding"]["object_binding"][
        "next_role"
    ] == "switch_container"
    draft_id = started["draft"]["draft_id"]
    authority = started["task_authority"]

    container = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=1,
        role="switch_container",
        object_id=CONTAINER_ID,
        name="Footsteps",
        object_type="SwitchContainer",
        path=r"\Actor-Mixer Hierarchy\Default Work Unit\Footsteps",
    )
    assert container["draft"]["next_action_binding"]["object_binding"][
        "next_role"
    ] == "child"
    assert gateway.gateway_json_document_size(
        container
    ) <= gateway.MAX_GATEWAY_RESULT_JSON_BYTES
    # Host paths and Windows command encoding vary. Check the three exact
    # continuations separately, retaining the compact business-summary budget.
    summary = json.loads(json.dumps(container))
    object_binding = summary["draft"]["next_action_binding"]["object_binding"]
    prefix = [
        "python",
        SCRIPT_PATH.with_name("run.py").as_posix(),
        "gateway.py",
        "draft-bind-object",
        draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        "2",
    ]
    for selector in ("by_id", "by_verified_creation", "by_path_segments"):
        action = object_binding[selector]
        expected = prefix if selector == "by_verified_creation" else [
            *prefix, "--role", "child"
        ]
        assert action.pop("fixed_argv_prefix_copy") == (
            gateway.operation_draft_copy_command(expected)
        )
        assert action["fixed_argv_prefix_copy_instruction"]["source_field"] == (
            "fixed_argv_prefix_copy"
        )
    assert len(
        json.dumps(summary, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ) <= 5_500
    assert set(container["draft"]["next_action_binding"]) == {
        "contract",
        "required_next_phase",
        "object_binding",
        "shell_tool_timeout_ms",
        "then_read_next_response",
        "precompute_or_increment_revision",
    }
    child = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=2,
        role="child",
        object_id=CHILD_ID,
        name="Snow_Step",
        object_type="Sound",
        path=r"\Actor-Mixer Hierarchy\Default Work Unit\Footsteps\Snow_Step",
    )
    assert child["draft"]["next_action_binding"]["object_binding"][
        "next_role"
    ] == "state_or_switch"
    value = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=3,
        role="state_or_switch",
        object_id=VALUE_ID,
        name="Snow",
        object_type="Switch",
        path=r"\Switches\Default Work Unit\Surface\Snow",
    )
    binding = value["draft"]["next_action_binding"]
    assert binding["required_next_phase"] == (
        "declare_complete_switch_assignment"
    )
    declaration = binding["declaration"]
    assert declaration["append"] == [
        "--switch-container-handle",
        "<bound-switch-container-handle>",
        "--child-handle",
        "<bound-child-handle>",
        "--state-or-switch-handle",
        "<bound-state-or-switch-handle>",
    ]
    declaration_text = json.dumps(declaration).casefold()
    assert "direct-child" not in declaration_text
    assert "scoped-name" not in declaration_text

    declare_code, declared = _offline(
        tmp_path,
        "draft-declare-switch-assignment",
        draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        "4",
        "--switch-container-handle",
        container["bound_object"]["handle"],
        "--child-handle",
        child["bound_object"]["handle"],
        "--state-or-switch-handle",
        value["bound_object"]["handle"],
    )
    assert declare_code == 0, declared
    assert declared["draft"]["next_action_binding"]["required_next_phase"] == (
        "check_complete_business_declaration"
    )

    materialized = OperationDraftStore(tmp_path / "state").materialize_request(
        draft_id,
        task_authority=authority,
        expected_revision=5,
        schema_digest=gateway.operation_draft_schema_digest(
            operation,
            "2025.1",
        ),
        composer_digest=operation_composer_digest(operation, "2025.1"),
    )
    assert materialized.request["arguments"] == {
        "switch_container": {"kind": "id", "value": CONTAINER_ID},
        "child": {"kind": "id", "value": CHILD_ID},
        "state_or_switch": {"kind": "id", "value": VALUE_ID},
    }


@pytest.mark.parametrize("role_argv", ((), ("--role", "child")))
def test_switch_assignment_binding_rejects_missing_or_wrong_role_atomically(
    tmp_path: Path,
    role_argv: tuple[str, ...],
) -> None:
    start_code, started = _offline(
        tmp_path,
        "draft-start",
        "switchContainer.addAssignment",
    )
    assert start_code == 0, started
    draft_id = started["draft"]["draft_id"]
    authority = started["task_authority"]
    client = FakeClient(
        {
            "ak.wwise.core.getInfo": [_info()],
            "ak.wwise.core.getProjectInfo": [_project(tmp_path)],
        }
    )

    code, rejected = gateway.execute_gateway(
        [
            "--state-dir",
            str(tmp_path / "state"),
            "draft-bind-object",
            draft_id,
            "--task-authority",
            authority,
            "--expected-revision",
            "1",
            *role_argv,
            "--object-id",
            CONTAINER_ID,
        ],
        env=_env(tmp_path),
        client_factory=lambda _url: client,
    )

    assert code == 2
    assert "requires --role switch_container" in json.dumps(rejected)
    record = OperationDraftStore(tmp_path / "state").inspect(
        draft_id,
        task_authority=authority,
    )
    assert record.revision == 1
    assert record.composition == {
        "contract": "waapi-skill.operation-composition/v1"
    }


def test_switch_assignment_declaration_rejects_swapped_role_handles_atomically(
    tmp_path: Path,
) -> None:
    start_code, started = _offline(
        tmp_path,
        "draft-start",
        "switchContainer.addAssignment",
    )
    assert start_code == 0, started
    draft_id = started["draft"]["draft_id"]
    authority = started["task_authority"]
    container = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=1,
        role="switch_container",
        object_id=CONTAINER_ID,
        name="Footsteps",
        object_type="SwitchContainer",
        path=r"\Actor-Mixer Hierarchy\Default Work Unit\Footsteps",
    )
    child = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=2,
        role="child",
        object_id=CHILD_ID,
        name="Snow_Step",
        object_type="Sound",
        path=r"\Actor-Mixer Hierarchy\Default Work Unit\Footsteps\Snow_Step",
    )
    value = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=3,
        role="state_or_switch",
        object_id=VALUE_ID,
        name="Snow",
        object_type="Switch",
        path=r"\Switches\Default Work Unit\Surface\Snow",
    )

    code, rejected = _offline(
        tmp_path,
        "draft-declare-switch-assignment",
        draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        "4",
        "--switch-container-handle",
        child["bound_object"]["handle"],
        "--child-handle",
        container["bound_object"]["handle"],
        "--state-or-switch-handle",
        value["bound_object"]["handle"],
    )

    assert code == 2
    assert rejected["error_code"] == "BOUND_OBJECT_ROLE_MISMATCH"
    record = OperationDraftStore(tmp_path / "state").inspect(
        draft_id,
        task_authority=authority,
    )
    assert record.revision == 4
    assert record.composition is not None
    session = record.composition["business_session"]
    assert session["declarations"] == []


def test_switch_assignment_draft_check_rejects_bound_role_drift(
    tmp_path: Path,
) -> None:
    start_code, started = _offline(
        tmp_path,
        "draft-start",
        "switchContainer.addAssignment",
    )
    assert start_code == 0, started
    draft_id = started["draft"]["draft_id"]
    authority = started["task_authority"]
    container = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=1,
        role="switch_container",
        object_id=CONTAINER_ID,
        name="Footsteps",
        object_type="SwitchContainer",
        path=r"\Actor-Mixer Hierarchy\Default Work Unit\Footsteps",
    )
    child = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=2,
        role="child",
        object_id=CHILD_ID,
        name="Snow_Step",
        object_type="Sound",
        path=r"\Actor-Mixer Hierarchy\Default Work Unit\Footsteps\Snow_Step",
    )
    value = _bind(
        tmp_path,
        draft_id=draft_id,
        authority=authority,
        revision=3,
        role="state_or_switch",
        object_id=VALUE_ID,
        name="Snow",
        object_type="Switch",
        path=r"\Switches\Default Work Unit\Surface\Snow",
    )
    declare_code, declared = _offline(
        tmp_path,
        "draft-declare-switch-assignment",
        draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        "4",
        "--switch-container-handle",
        container["bound_object"]["handle"],
        "--child-handle",
        child["bound_object"]["handle"],
        "--state-or-switch-handle",
        value["bound_object"]["handle"],
    )
    assert declare_code == 0, declared

    check_client = StaleCheckClient(tmp_path)
    check_code, rejected = gateway.execute_gateway(
        [
            "--state-dir",
            str(tmp_path / "state"),
            "draft-check",
            draft_id,
            "--task-authority",
            authority,
            "--expected-revision",
            "5",
        ],
        env=_env(tmp_path),
        client_factory=lambda _url: check_client,
    )

    assert check_code == 2
    assert rejected["error_code"] == "OBJECT_HANDLE_STALE"
    assert all(
        uri != "ak.wwise.core.switchContainer.addAssignment"
        for uri, _args, _options in check_client.calls
    )
    record = OperationDraftStore(tmp_path / "state").inspect(
        draft_id,
        task_authority=authority,
    )
    assert record.revision == 5
    assert record.check is None


@pytest.mark.parametrize("version", ("2021.1", "2025.1"))
@pytest.mark.parametrize(
    "operation",
    (
        "switchContainer.addAssignment",
        "switchContainer.removeAssignment",
    ),
)
def test_operation_schema_exposes_only_switch_assignment_business_adapter(
    tmp_path: Path,
    version: str,
    operation: str,
) -> None:
    code, payload = gateway.execute_gateway(
        ["--version", version, "operation-schema", operation],
        env=_env(tmp_path),
        client_factory=lambda url: pytest.fail(f"schema connected to {url}"),
    )

    assert code == 0, payload
    assert payload["operation"]["input_mode"] == "business_declaration"
    assert payload["business_adapter"]["contract"] == (
        "waapi-skill.switch-assignment-business/v1"
    )
    assert payload["business_adapter"]["legacy_inline_typed_public"] is False
    start = payload["business_adapter"]["start"]
    assert "gateway_argv" not in start
    assert "copy_instruction" not in start
    next_command = start["next_command"]
    assert next_command["gateway_argv"] == ["draft-start", operation]
    assert next_command["copy_instruction"]["source_field"] in {
        "shell_command",
        "model_command",
    }
    assert next_command[next_command["copy_instruction"]["source_field"]]
    assert "typed_operation" not in payload
    assert "identity_contract" not in payload["operation"]
    encoded = json.dumps(payload["operation"], sort_keys=True).casefold()
    assert "direct-child" not in encoded
    assert "scoped-name" not in encoded


def test_typed_operation_parser_has_no_legacy_switch_assignment_flags() -> None:
    parser = gateway.build_parser()
    subparsers = next(
        action
        for action in parser._actions
        if hasattr(action, "choices") and isinstance(action.choices, dict)
    )
    typed_operation = subparsers.choices["typed-operation"]
    assert "--switch-container" not in typed_operation._option_string_actions
    assert "--child" not in typed_operation._option_string_actions
    assert "--state-or-switch" not in typed_operation._option_string_actions


def test_switch_assignment_rejects_ambiguous_container_name_before_binding(tmp_path):
    code, started = _offline(tmp_path, "draft-start", "switchContainer.addAssignment")
    assert code == 0, started
    container = {"name": "Footsteps", "type": "SwitchContainer"}
    client = FakeClient({
        "ak.wwise.core.getInfo": [_info()],
        "ak.wwise.core.getProjectInfo": [_project(tmp_path)],
        "ak.wwise.core.object.get": [{"return": [
            {**container, "id": CONTAINER_ID, "path": r"\Containers\Player\Footsteps"},
            {**container, "id": CHILD_ID, "path": r"\Containers\NPC\Footsteps"},
        ]}],
    })
    code, result = gateway.execute_gateway(
        ["--state-dir", str(tmp_path / "state"), "draft-bind-object",
         started["draft"]["draft_id"], "--task-authority", started["task_authority"],
         "--expected-revision", "1", "--role", "switch_container",
         "--exact-type-name", "SwitchContainer", "Footsteps"],
        env=_env(tmp_path), client_factory=lambda _: client,
    )
    assert code == 2 and result["error_code"] == "BUSINESS_OBJECT_NOT_UNIQUE", result
    assert all(uri != "ak.wwise.core.switchContainer.addAssignment" for uri, _, _ in client.calls)


class _SwitchPairTask:
    group_id = "{44444444-4444-4444-4444-444444444444}"
    old_value_id = "{55555555-5555-5555-5555-555555555555}"

    def __init__(self, tmp_path, version, *, operation="switchContainer.addAssignment"):
        self.uri = f"ak.wwise.core.{operation}"
        self.env = _env(tmp_path)
        from tests.support.gateway_config import set_gateway_config
        set_gateway_config(self.env, wwise_version=version)
        self.info = _info()
        self.info["version"]["year"] = int(version[:4])
        self.project = _project(tmp_path)
        container_path = r"\Actor-Mixer Hierarchy\Default Work Unit\Footsteps"
        group_path = r"\Switches\Default Work Unit\Surface"
        self.objects = {
            CONTAINER_ID: {"id": CONTAINER_ID, "name": "Footsteps", "type": "SwitchContainer", "path": container_path,
                           "SwitchGroupOrStateGroup": {"id": self.group_id}},
            CHILD_ID: {"id": CHILD_ID, "name": "Snow_Step", "type": "Sound", "path": container_path + r"\Snow_Step",
                       "parent": {"id": CONTAINER_ID}},
            VALUE_ID: {"id": VALUE_ID, "name": "Snow", "type": "Switch", "path": group_path + r"\Snow",
                       "parent": {"id": self.group_id}},
            self.group_id: {"id": self.group_id, "name": "Surface", "type": "SwitchGroup", "path": group_path},
        }
        self.assignments = [{"child": CHILD_ID, "stateOrSwitch": self.old_value_id}]
        self.calls = []
        self.prefix = ["--state-dir", str(tmp_path / "state")]
        started = self.run("draft-start", operation)
        self.draft = started["draft"]
        self.binding = [self.draft["draft_id"], "--task-authority", started["task_authority"]]
        handles = []
        for role, identity in (("switch_container", CONTAINER_ID), ("child", CHILD_ID), ("state_or_switch", VALUE_ID)):
            bound = self.step("draft-bind-object", "--role", role, "--object-id", identity)
            handles.extend(["--" + role.replace("_", "-") + "-handle", bound["bound_object"]["handle"]])
        self.step("draft-declare-switch-assignment", *handles)

    def call(self, uri, args=None, options=None):
        self.calls.append((uri, args, options))
        if uri == "ak.wwise.core.getInfo":
            result = self.info
        elif uri == "ak.wwise.core.getProjectInfo":
            result = self.project
        elif uri == "ak.wwise.core.object.get":
            if args.get("waql") == "from type Project take 1":
                result = {"return": [{**self.project, "path": "\\", "type": "Project", "filePath": self.project["path"]}]}
            else:
                result = {"return": [self.objects[identity] for identity in args["from"]["id"]]}
        elif uri == "ak.wwise.core.switchContainer.getAssignments":
            result = {"return": self.assignments}
        elif uri == "ak.wwise.core.switchContainer.addAssignment":
            self.assignments.append({"child": args["child"], "stateOrSwitch": args["stateOrSwitch"]})
            result = {}
        elif uri == "ak.wwise.core.switchContainer.removeAssignment":
            self.assignments.remove({"child": args["child"], "stateOrSwitch": args["stateOrSwitch"]})
            result = {}
        else:
            raise AssertionError((uri, args, options))
        return json.loads(json.dumps(result))

    def disconnect(self):
        pass

    def raw(self, *argv):
        return gateway.execute_gateway([*self.prefix, *argv], env=self.env, client_factory=lambda _: self)

    def run(self, *argv):
        code, result = self.raw(*argv)
        assert code == 0, json.dumps(result, ensure_ascii=False)
        return result

    def step(self, command, *argv):
        result = self.run(command, *self.binding, "--expected-revision", str(self.draft["revision"]), *argv)
        self.draft = result.get("draft", self.draft)
        return result

    def preview(self):
        self.step("draft-check")
        preview = self.step("preview-from-draft")
        self.shown = self.run(*preview["next_command"]["gateway_argv"])
        return preview

    def execute(self):
        confirmed = self.run(*self.shown["next_command"]["gateway_argv"])
        return self.raw(*confirmed["next_command"]["gateway_argv"])


@pytest.mark.parametrize("version", ["2021.1", "2022.1", "2023.1", "2024.1", "2025.1"])
def test_switch_child_accepts_an_additional_distinct_value_and_preserves_old_pair(tmp_path, version):
    task = _SwitchPairTask(tmp_path, version)
    task.preview()
    code, executed = task.execute()
    assert code == 0, executed
    verified = task.run(*executed["next_command"]["gateway_argv"])["verification"]
    assert verified["business_state_verified"] is True
    assert task.assignments == [
        {"child": CHILD_ID, "stateOrSwitch": task.old_value_id},
        {"child": CHILD_ID, "stateOrSwitch": VALUE_ID},
    ]
    assert sum(uri == task.uri for uri, _, _ in task.calls) == 1


def test_remove_switch_pair_preserves_other_value_for_the_same_child(tmp_path):
    task = _SwitchPairTask(tmp_path, "2025.1", operation="switchContainer.removeAssignment")
    task.assignments.append({"child": CHILD_ID, "stateOrSwitch": VALUE_ID})
    task.preview()
    code, executed = task.execute()
    assert code == 0, executed
    verified = task.run(*executed["next_command"]["gateway_argv"])
    assert verified["verification"]["business_state_verified"] is True
    assert task.assignments == [{"child": CHILD_ID, "stateOrSwitch": task.old_value_id}]
    assert sum(uri == task.uri for uri, _, _ in task.calls) == 1


@pytest.mark.parametrize("damage", ["duplicate", "wrong-group", "prewrite-pair-drift", "moved-child", "lost-original-pair"])
def test_additional_switch_pair_keeps_relationship_and_preservation_guards(tmp_path, damage):
    task = _SwitchPairTask(tmp_path, "2025.1")
    if damage in {"duplicate", "wrong-group"}:
        if damage == "duplicate":
            task.assignments.append({"child": CHILD_ID, "stateOrSwitch": VALUE_ID})
        else:
            task.objects[VALUE_ID]["parent"] = {"id": PROJECT_ID}
        code, result = task.raw("draft-check", *task.binding, "--expected-revision", str(task.draft["revision"]))
        assert code == 2, result
    else:
        task.preview()
        if damage in {"prewrite-pair-drift", "moved-child"}:
            if damage == "moved-child":
                task.objects[CHILD_ID]["path"] = r"\Containers\Elsewhere\Snow_Step"
            else:
                task.assignments.clear()
            code, result = task.execute()
            assert code == 2 and result["status"] == "repreview_required", result
        else:
            code, executed = task.execute()
            assert code == 0, executed
            task.assignments.pop(0)
            code, result = task.raw(*executed["next_command"]["gateway_argv"])
            assert code == 2 and result["verified"] is False, result
            assert result["verification"]["business_state_verified"] is False
            assert sum(uri == task.uri for uri, _, _ in task.calls) == 1
    if damage != "lost-original-pair":
        assert all(uri != task.uri for uri, _, _ in task.calls)
