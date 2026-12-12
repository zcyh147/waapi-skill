"""Representative live-plan inputs compile through the existing topic boundary."""
from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from typing import Any, Mapping
from unittest.mock import Mock

import pytest

from tests.unit.test_sandbox_fixture import base_env, make_console, make_sample_project
from tests.live import read_only

REPO_ROOT = Path(__file__).resolve().parents[2]
CAPABILITY_ROOT = REPO_ROOT / "tests" / "destructive" / "support" / "resources" / "capabilities"
TASK_8_PLAN_PATHS = {"2021.1": CAPABILITY_ROOT / "2021.1" / "task-8-object-topic-live-plan.json"}
TASK_91_PLAN_PATH = CAPABILITY_ROOT / "2022.1" / "task-91-topic-business-live-plan.json"


def test_task_6_diagnostic_rejects_another_version_before_sandbox(monkeypatch):
    monkeypatch.setenv("WWISE_LIVE", "1")
    monkeypatch.setenv("WWISE_VERSION", "2023.1")
    module = import_module("tests.live.test_object_topics_sandbox")
    monkeypatch.setattr(module, "read_only_sandbox", Mock(side_effect=AssertionError("wrong version reached sandbox")))
    with pytest.raises(pytest.skip.Exception, match="WWISE_VERSION=2022.1"):
        module.test_live_object_reads_and_deterministic_topics_against_sandbox()


def test_task_6_strict_mode_fails_on_unsafe_sandbox(tmp_path, monkeypatch):
    source = make_sample_project(tmp_path / "source")
    for key, value in base_env(make_console(tmp_path), source, source.parent).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("WWISE_VERSION", "2022.1")
    monkeypatch.setenv("WWISE_STRICT_REAL", "1")
    module = import_module("tests.live.test_object_topics_sandbox")
    monkeypatch.setattr(module, "EVIDENCE_ROOT", tmp_path / "evidence")
    with pytest.raises(pytest.fail.Exception, match="sandbox"):
        module.test_live_object_reads_and_deterministic_topics_against_sandbox()
    blocked = json.loads((module.EVIDENCE_ROOT / "task-6-object-topics-live-blocker.json").read_text())
    assert blocked["status"] == "blocked" and blocked["error_type"] == "SandboxFixtureError"


def _task_6_session(tmp_path, monkeypatch):
    from tests.unit.test_read_only_sandbox import _console

    launches = _console(tmp_path, monkeypatch, 2022)
    monkeypatch.setenv("WWISE_SANDBOX_ROOT", str(tmp_path / "copies"))
    module = import_module("tests.live.test_object_topics_sandbox")
    root = tmp_path / "evidence"
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "EVIDENCE_ROOT", root)
    client = Mock(spec=["call", "disconnect"])
    client.call.side_effect = [
        {"return": [{"id": "p", "type": "Project", "name": "Project", "path": "\\Project"}]},
        {"return": [{"classId": 7, "name": "Project", "type": "WObject"},
                    {"classId": 9, "name": "Sound", "type": "WObject"}]},
        {"return": ["Volume"]},
        {"name": "Volume", "type": "Real64"},
        {"return": [{"id": "a"}]},
        {"curveType": "VolumeDryUsage", "use": "Custom"},
    ]
    monkeypatch.setattr(read_only, "default_waapi_client_factory", lambda url: client)
    return module, launches, client


def test_task_6_disconnect_failure_still_shuts_down_console(tmp_path, monkeypatch):
    module, launches, client = _task_6_session(tmp_path, monkeypatch)
    client.disconnect.side_effect = RuntimeError("disconnect failed")
    with pytest.raises(RuntimeError, match="disconnect failed"):
        module.test_live_object_reads_and_deterministic_topics_against_sandbox()
    launch, = launches
    assert launch.cleanup_report is not None and launch.cleanup_report.is_clean
    assert not launch.project.exists()


def test_task_6_diagnostic_records_five_reads_and_defers_project_saved(tmp_path, monkeypatch):
    module, launches, client = _task_6_session(tmp_path, monkeypatch)
    root = module.EVIDENCE_ROOT

    module.test_live_object_reads_and_deterministic_topics_against_sandbox()

    reads = [json.loads(path.read_text(encoding="utf-8")) for path in (root / "object-read").glob("*.json")]
    assert {row["uri"]: row["args"] for row in reads} == {
        "ak.wwise.core.object.get": {"waql": "$ from type Project"},
        "ak.wwise.core.object.getTypes": {},
        "ak.wwise.core.object.getPropertyAndReferenceNames": {"classId": 9},
        "ak.wwise.core.object.getPropertyInfo": {"classId": 9, "property": "Volume"},
        "ak.wwise.core.object.getAttenuationCurve": {"object": "a", "curveType": "VolumeDryUsage"},
    }
    assert all(row["status"] == "passed" for row in reads)
    saved = json.loads((root / "topics/project-saved-blocker.json").read_text(encoding="utf-8"))
    assert saved["uri"] == "ak.wwise.core.project.saved"
    assert saved["status"] == "still-deferred-with-evidence"
    assert saved["attempted_publisher"]["uri"] == "ak.wwise.core.project.save"
    assert saved["payload_assertions"]["required_fields"] == ["modifiedPaths"]
    assert saved["provenance_evidence_path"].startswith(".sisyphus/evidence/")
    client.disconnect.assert_called_once_with()
    launch, = launches
    assert launch.cleanup_report.is_clean
    assert (tmp_path / "source" / "SampleProject.wproj").exists() and not launch.project.exists()


def test_property_changed_subscription_options_render_disposable_object_id() -> None:
    case = _task8_topic_case(TASK_8_PLAN_PATHS["2021.1"], "ak.wwise.core.object.propertyChanged")
    subscription_options = getattr(import_module("tests.live.versioned_object_topics_sandbox"), "_subscription_options")

    rendered = subscription_options(case, {"object": "{12345678-1234-1234-1234-123456789abc}"})

    assert rendered == {
        "return": ["id", "name", "type", "path", "notes", "Volume"],
        "object": "{12345678-1234-1234-1234-123456789abc}",
        "property": "Volume",
    }
    assert "object" not in case["subscription_options"]


def test_task_91_plan_compiles_public_business_options_and_match() -> None:
    plan = _task8_plan(TASK_91_PLAN_PATH)
    case = next(
        item
        for item in plan["topic_cases"]
        if item["uri"] == "ak.wwise.core.object.propertyChanged"
    )
    module = import_module("tests.live.versioned_object_topics_sandbox")
    render_options = getattr(module, "_subscription_options")
    compile_business = getattr(module, "_business_subscription_inputs")
    object_id = "{12345678-1234-1234-1234-123456789abc}"

    business = compile_business(
        "2022.1",
        case,
        render_options(case, {"object": object_id}),
    )

    assert business.options == {
        "return": ["id", "name", "type", "path", "notes", "Volume"],
        "object": object_id,
        "property": "Volume",
    }
    assert business.match == {"new": -3.0}
    assert business.option_request.schema_digest
    assert business.match_request.schema_digest


def _task8_plan(path: Path) -> Mapping[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _task8_topic_case(path: Path, uri: str) -> Mapping[str, Any]:
    for case in _task8_plan(path)["topic_cases"]:
        if case["uri"] == uri:
            return case
    raise AssertionError(f"missing Task 8 topic case {uri} in {path}")
