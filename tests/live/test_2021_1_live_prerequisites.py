from __future__ import annotations

import json
from pathlib import Path

import pytest  # pyright: ignore[reportMissingImports]

from tests.live import test_2021_1_reflection_prerequisites as reflection
from tests.live.test_2021_1_reflection_prerequisites import (
    ENV_WWISE_CONSOLE,
    ENV_WWISE_LIVE,
    ENV_WWISE_SAMPLE_PROJECT_PATH,
    ENV_WWISE_VERSION,
    EXPECTED_BRANCH,
    EXPECTED_DISPLAY_NAME,
    EXPECTED_SAMPLE_PROJECT,
    EXPECTED_WWISE_CONSOLE,
    EXPECTED_WWISE_VERSION,
    _assert_2021_1_exact_live_get_info,
    require_2021_1_live_environment,
)


def test_2021_1_missing_live_opt_in_skips_without_promoted_behavior_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    prerequisite_evidence = tmp_path / "prerequisites-unavailable.json"
    promoted_evidence = tmp_path / "task-8-live-prerequisites.json"
    _redirect_evidence(monkeypatch, prerequisite_evidence=prerequisite_evidence, promoted_evidence=promoted_evidence)
    monkeypatch.delenv(ENV_WWISE_LIVE, raising=False)
    monkeypatch.setenv(ENV_WWISE_VERSION, EXPECTED_WWISE_VERSION)
    monkeypatch.setenv(ENV_WWISE_CONSOLE, str(EXPECTED_WWISE_CONSOLE))
    monkeypatch.setenv(ENV_WWISE_SAMPLE_PROJECT_PATH, str(EXPECTED_SAMPLE_PROJECT))

    with pytest.raises(pytest.skip.Exception):
        require_2021_1_live_environment()

    payload = json.loads(prerequisite_evidence.read_text(encoding="utf-8"))
    assert payload["status"] == "skipped-before-live-launch"
    assert payload["reason"] == f"{ENV_WWISE_LIVE}=1 is required for 2021.1 live read-only prerequisite gates"
    assert payload["mutation_attempted"] is False
    assert payload["sandbox_copy_attempted"] is False
    assert payload["waapi_calls_attempted"] == []
    assert not promoted_evidence.exists()


@pytest.mark.parametrize(
    ("env_name", "bad_value", "expected_fragment"),
    [
        (ENV_WWISE_VERSION, "2024.1", f"{ENV_WWISE_VERSION}=2021.1 is required"),
        (ENV_WWISE_CONSOLE, "/tmp/wrong-2021/WwiseConsole.sh", f"{ENV_WWISE_CONSOLE} must be the exact 2021.1"),
        (
            ENV_WWISE_SAMPLE_PROJECT_PATH,
            "/tmp/wrong-2021/SampleProject.wproj",
            f"{ENV_WWISE_SAMPLE_PROJECT_PATH} must be the exact 2021.1",
        ),
    ],
)
def test_2021_1_version_and_path_mismatches_abort_before_live_launch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, env_name: str, bad_value: str, expected_fragment: str
) -> None:
    prerequisite_evidence = tmp_path / f"{env_name}-prerequisites-unavailable.json"
    promoted_evidence = tmp_path / f"{env_name}-task-8-live-prerequisites.json"
    _redirect_evidence(monkeypatch, prerequisite_evidence=prerequisite_evidence, promoted_evidence=promoted_evidence)
    monkeypatch.setenv(ENV_WWISE_LIVE, "1")
    monkeypatch.setenv(ENV_WWISE_VERSION, EXPECTED_WWISE_VERSION)
    monkeypatch.setenv(ENV_WWISE_CONSOLE, str(EXPECTED_WWISE_CONSOLE))
    monkeypatch.setenv(ENV_WWISE_SAMPLE_PROJECT_PATH, str(EXPECTED_SAMPLE_PROJECT))
    monkeypatch.setenv(env_name, bad_value)

    with pytest.raises(pytest.skip.Exception) as skipped:
        require_2021_1_live_environment()

    assert expected_fragment in str(skipped.value)
    payload = json.loads(prerequisite_evidence.read_text(encoding="utf-8"))
    assert payload["status"] == "skipped-before-live-launch"
    assert payload["waapi_calls_attempted"] == []
    assert payload["wwise_launch_attempted"] is False
    assert payload["mutation_attempted"] is False
    assert payload["sandbox_copy_attempted"] is False
    assert not promoted_evidence.exists()


@pytest.mark.parametrize("display_name", ["2021.1.14", "2021.1.14.8108"])
def test_2021_1_live_get_info_rejects_non_exact_display_name(display_name: str) -> None:
    with pytest.raises(AssertionError):
        _assert_2021_1_exact_live_get_info(
            {
                "branch": EXPECTED_BRANCH,
                "isCommandLine": True,
                "version": {"build": 8108, "displayName": display_name, "major": 1, "minor": 14, "year": 2021},
            }
        )


def test_2021_1_live_get_info_requires_exact_branch_and_command_line() -> None:
    valid = {
        "branch": EXPECTED_BRANCH,
        "isCommandLine": True,
        "version": {"build": 8108, "displayName": EXPECTED_DISPLAY_NAME, "major": 1, "minor": 14, "year": 2021},
    }
    _assert_2021_1_exact_live_get_info(valid)

    for override in ({"branch": "wwise_v2021.1.14"}, {"isCommandLine": False}):
        candidate = dict(valid)
        candidate.update(override)
        with pytest.raises(AssertionError):
            _assert_2021_1_exact_live_get_info(candidate)


def _redirect_evidence(
    monkeypatch: pytest.MonkeyPatch, *, prerequisite_evidence: Path, promoted_evidence: Path
) -> None:
    monkeypatch.setattr(reflection, "PREREQUISITE_EVIDENCE", prerequisite_evidence.with_name("reflection.json"))
    monkeypatch.setattr(reflection, "READ_ONLY_PREREQUISITE_EVIDENCE", prerequisite_evidence)
    monkeypatch.setattr(reflection, "TASK_PREREQUISITE_EVIDENCE", promoted_evidence)
