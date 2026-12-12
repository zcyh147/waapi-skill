from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Mapping

import pytest  # pyright: ignore[reportMissingImports]

from tests.support.active_gate_failures import skip_or_fail_strict_real  # pyright: ignore[reportMissingImports]
from wwise_waapi.headless import LifecycleTimeouts  # pyright: ignore[reportMissingImports]
from tests.destructive.support.live_environment import (  # pyright: ignore[reportMissingImports]
    ENV_WWISE_CONSOLE,
    ENV_WWISE_LIVE,
    ENV_WWISE_SAMPLE_PROJECT_PATH,
    ENV_WWISE_VERSION,
    LiveEnvironmentContract,
    WWISE_2021_1_CONSOLE_PATH,
    WWISE_2021_1_SAMPLE_PROJECT_PATH,
)
from wwise_waapi.manifest import (  # pyright: ignore[reportMissingImports]
    DeterministicJsonWriter,
    ManifestStore,
    audit_manifest,
    build_manifest_from_caller,
)
from tests.live.read_only import read_only_sandbox, require_read_only_environment


REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_WWISE_VERSION = "2021.1"
EXPECTED_WWISE_BUILD = "2021.1.14.8108"
EXPECTED_DISPLAY_PREFIX = "2021.1.14"
EXPECTED_WWISE_CONSOLE = WWISE_2021_1_CONSOLE_PATH
EXPECTED_SAMPLE_PROJECT = WWISE_2021_1_SAMPLE_PROJECT_PATH
SOURCE_URIS = [
    "ak.wwise.waapi.getFunctions",
    "ak.wwise.waapi.getTopics",
    "ak.wwise.waapi.getSchema",
]
REDACTED_LOCAL_PATH = "<local-path-redacted>"
REFLECTION_TIMEOUTS = LifecycleTimeouts(readiness=180.0)
SANDBOX_ROOT = REPO_ROOT / ".waapi-skill-state" / "runtime" / "wwise-2021-live-read-only-sandboxes"
EVIDENCE_ROOT = REPO_ROOT / ".waapi-skill-state" / "evidence" / "wwise-2021-waapi-integration-coverage"
REFLECTION_EVIDENCE_ROOT = EVIDENCE_ROOT / "reflection"
TASK_REFLECTION_EVIDENCE = EVIDENCE_ROOT / "task-4-reflection.json"
PREREQUISITE_EVIDENCE = REFLECTION_EVIDENCE_ROOT / "prerequisites-unavailable.json"
READ_ONLY_PREREQUISITE_EVIDENCE = EVIDENCE_ROOT / "live-read-only" / "prerequisites-unavailable.json"
TASK_PREREQUISITE_EVIDENCE = EVIDENCE_ROOT / "live-read-only" / "task-8-live-prerequisites.json"
EXPECTED_DISPLAY_NAME = "v2021.1.14"
EXPECTED_BRANCH = "wwise_v2021.1"
EXACT_LIVE_COMMAND = (
    f'{ENV_WWISE_VERSION}=2021.1 '
    f'{ENV_WWISE_CONSOLE}="{EXPECTED_WWISE_CONSOLE}" '
    f'{ENV_WWISE_SAMPLE_PROJECT_PATH}="{EXPECTED_SAMPLE_PROJECT}" '
    f'{ENV_WWISE_LIVE}=1 python -m pytest '
    "tests/live/test_2021_1_reflection_prerequisites.py::test_2021_1_live_reflection_prerequisites_and_resource_generation "
    "tests/live/test_2021_1_object_get_matrix.py::test_2021_1_live_waql_object_get_matrix_runs_read_only_against_sandbox -q"
)
READ_ONLY_WAAPI_OPERATIONS = ["ak.wwise.core.getInfo"]
FOLLOW_ON_READ_ONLY_WAAPI_OPERATIONS = ["ak.wwise.core.object.get"]
LOCAL_PATH_PATTERN = re.compile(
    r"(?:/(?:Applications|Users|Volumes|private|tmp)/[^\n\r\t\"'<>]+)|(?:[A-Za-z]:\\[^\n\r\t\"'<>]+)"
)


@pytest.mark.parametrize("display_name", ["2021.1.14", "v2021.1.14", "2021.1.14.8108"])
def test_2021_1_version_display_name_accepts_exact_2021_1_14_shapes(display_name: str) -> None:
    _assert_2021_1_exact_version(
        {"version": {"build": 8108, "displayName": display_name, "major": 1, "minor": 14, "year": 2021}}
    )


@pytest.mark.parametrize("display_name", ["2021.1", "2021.1.13", "2022.1.14", "v2021.2.0"])
def test_2021_1_version_display_name_rejects_non_exact_2021_1_14_shapes(display_name: str) -> None:
    with pytest.raises(AssertionError):
        _assert_2021_1_exact_version({"version": {"displayName": display_name}})


@pytest.mark.live
def test_2021_1_live_reflection_prerequisites_and_resource_generation(
    tmp_path: Path,
) -> None:
    contract = require_2021_1_live_environment()
    with read_only_sandbox(contract, SANDBOX_ROOT, timeouts=REFLECTION_TIMEOUTS) as (client, sandbox_project):
        info = _metadata(client.call("ak.wwise.core.getInfo"))
        _assert_2021_1_exact_live_get_info(info)

        manifest = build_manifest_from_caller(
            client,
            version=EXPECTED_WWISE_VERSION,
            inventory_source="live-reflection-2021.1-sandbox-manifest",
            wwise_build=EXPECTED_WWISE_BUILD,
        )
        manifest.metadata.update(
            {
                "version_key": EXPECTED_WWISE_VERSION,
                "provenance": {
                    "sample_project": {
                        "name": EXPECTED_SAMPLE_PROJECT.stem,
                    },
                },
            }
        )

        # Real validation must not rewrite the packaged source inventory.
        # Persist the freshly reflected candidate below the disposable
        # test root, then audit its exact round trip there.
        reflected_root = tmp_path / "reflected-manifest"
        store = ManifestStore(root=reflected_root)
        written = store.write_manifest(manifest)
        loaded = store.load(EXPECTED_WWISE_VERSION)
        audit = audit_manifest(loaded)

        assert {path.name for path in written} == {"manifest.json", "functions.json", "topics.json", "schemas.json"}
        assert audit.counts_match is True
        assert audit.manifest_function_count > 0
        assert audit.manifest_topic_count > 0
        assert audit.schema_count == audit.manifest_function_count + audit.manifest_topic_count
        assert audit.schema_failure_count == 0
        assert loaded["metadata"]["source_uris"] == SOURCE_URIS

    _write_reflection_evidence(info=info, manifest=loaded, sandbox_project=str(sandbox_project))
    _write_prerequisite_pass_evidence(info=info, sandbox_project=str(sandbox_project))


def require_2021_1_live_environment() -> LiveEnvironmentContract:
    return require_read_only_environment(
        EXPECTED_WWISE_VERSION, EXPECTED_WWISE_CONSOLE, EXPECTED_SAMPLE_PROJECT,
        gate="live read-only prerequisite gates", on_blocked=_skip_with_prerequisite_evidence,
    )


def _metadata(result: Any) -> Mapping[str, Any]:
    assert isinstance(result, Mapping), f"getInfo result must be a mapping, got {type(result).__name__}"
    version = result.get("version")
    assert isinstance(version, Mapping), f"getInfo result must include version mapping, got {result!r}"
    return result


def _assert_2021_1_exact_version(info: Mapping[str, Any]) -> None:
    version = info["version"]
    assert isinstance(version, Mapping), f"version must be a mapping, got {type(version).__name__}"
    display_name = version.get("displayName")
    assert isinstance(display_name, str), f"version displayName must be a string, got {type(display_name).__name__}"
    normalized = display_name.removeprefix("v")
    assert version.get("build") == 8108, f"version build must be 8108, got {version.get('build')!r}"
    assert version.get("year") == 2021, f"version year must be 2021, got {version.get('year')!r}"
    assert version.get("major") == 1, f"version major must be 1, got {version.get('major')!r}"
    assert version.get("minor") == 14, f"version minor must be 14, got {version.get('minor')!r}"
    assert normalized == EXPECTED_DISPLAY_PREFIX or normalized == EXPECTED_WWISE_BUILD, (
        f"version displayName {display_name!r} must be exact {EXPECTED_DISPLAY_PREFIX}/{EXPECTED_WWISE_BUILD}"
    )
    serialized = json.dumps(info, sort_keys=True)
    if EXPECTED_WWISE_BUILD in serialized:
        return
    assert normalized == EXPECTED_DISPLAY_PREFIX, f"getInfo did not report expected 2021.1.14-compatible version: {info!r}"


def _assert_2021_1_exact_live_get_info(info: Mapping[str, Any]) -> None:
    _assert_2021_1_exact_version(info)
    version = info["version"]
    assert isinstance(version, Mapping)
    assert version.get("displayName") == EXPECTED_DISPLAY_NAME, (
        f"version displayName must be exact {EXPECTED_DISPLAY_NAME}, got {version.get('displayName')!r}"
    )
    assert info.get("branch") == EXPECTED_BRANCH, f"branch must be {EXPECTED_BRANCH}, got {info.get('branch')!r}"
    assert info.get("isCommandLine") is True, f"isCommandLine must be True, got {info.get('isCommandLine')!r}"


def _skip_with_prerequisite_evidence(reason: str) -> None:
    payload = {
        "status": "skipped-before-sandbox-copy",
        "reason": reason,
        "expected": {
            ENV_WWISE_VERSION: EXPECTED_WWISE_VERSION,
            ENV_WWISE_CONSOLE: REDACTED_LOCAL_PATH,
            ENV_WWISE_SAMPLE_PROJECT_PATH: REDACTED_LOCAL_PATH,
            ENV_WWISE_LIVE: "1",
        },
        "actual": {
            ENV_WWISE_VERSION: os.getenv(ENV_WWISE_VERSION),
            ENV_WWISE_CONSOLE: _scrub_local_paths(os.getenv(ENV_WWISE_CONSOLE)),
            ENV_WWISE_SAMPLE_PROJECT_PATH: _scrub_local_paths(os.getenv(ENV_WWISE_SAMPLE_PROJECT_PATH)),
            ENV_WWISE_LIVE: os.getenv(ENV_WWISE_LIVE),
        },
        "mutation_attempted": False,
        "sandbox_copy_attempted": False,
        "recorded_at_unix": int(time.time()),
    }
    PREREQUISITE_EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    PREREQUISITE_EVIDENCE.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    payload = {
        "status": "skipped-before-live-launch",
        "reason": reason,
        "expected": _expected_env(),
        "actual": {
            ENV_WWISE_VERSION: os.getenv(ENV_WWISE_VERSION),
            ENV_WWISE_CONSOLE: os.getenv(ENV_WWISE_CONSOLE),
            ENV_WWISE_SAMPLE_PROJECT_PATH: os.getenv(ENV_WWISE_SAMPLE_PROJECT_PATH),
            ENV_WWISE_LIVE: os.getenv(ENV_WWISE_LIVE),
        },
        "exact_command": EXACT_LIVE_COMMAND,
        "mutation_attempted": False,
        "sandbox_copy_attempted": False,
        "wwise_launch_attempted": False,
        "waapi_calls_attempted": [],
        "promoted_behavior_evidence_written": False,
        "read_only_waapi_operations": READ_ONLY_WAAPI_OPERATIONS,
        "recorded_at_unix": int(time.time()),
    }
    READ_ONLY_PREREQUISITE_EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    READ_ONLY_PREREQUISITE_EVIDENCE.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    skip_or_fail_strict_real(reason)


def _write_reflection_evidence(*, info: Mapping[str, Any], manifest: Mapping[str, Any], sandbox_project: str) -> None:
    writer = DeterministicJsonWriter()
    audit = manifest["audit"]
    metadata = _scrub_local_paths(manifest["metadata"])
    stable_info = _stable_get_info_summary(info)
    summary = {
        "audit": audit,
        "get_info": stable_info,
        "metadata": metadata,
        "read_only_waapi_operations": ["ak.wwise.core.getInfo", *SOURCE_URIS],
        "sandbox_project": _scrub_local_paths(sandbox_project),
        "status": "reflected",
    }
    raw = {
        "functions": manifest["functions"],
        "get_info": stable_info,
        "schemas": manifest["schemas"],
        "topics": manifest["topics"],
    }
    REFLECTION_EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)
    (REFLECTION_EVIDENCE_ROOT / "raw-reflection.json").write_text(writer.dumps(raw), encoding="utf-8")
    TASK_REFLECTION_EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    TASK_REFLECTION_EVIDENCE.write_text(writer.dumps(summary), encoding="utf-8")


def _stable_get_info_summary(info: Mapping[str, Any]) -> dict[str, Any]:
    version = info["version"]
    assert isinstance(version, Mapping)
    return {
        "apiVersion": info.get("apiVersion"),
        "branch": info.get("branch"),
        "configuration": info.get("configuration"),
        "isCommandLine": info.get("isCommandLine"),
        "platform": info.get("platform"),
        "version": {
            "build": version.get("build"),
            "displayName": version.get("displayName"),
            "major": version.get("major"),
            "minor": version.get("minor"),
            "schema": version.get("schema"),
            "year": version.get("year"),
        },
    }


def _scrub_local_paths(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _scrub_local_paths(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_scrub_local_paths(item) for item in value]
    if isinstance(value, tuple):
        return [_scrub_local_paths(item) for item in value]
    if isinstance(value, str):
        return LOCAL_PATH_PATTERN.sub("<local-path-redacted>", value)
    return value


def _write_prerequisite_pass_evidence(*, info: Mapping[str, Any], sandbox_project: str) -> None:
    payload = {
        "status": "passed",
        "task": "8. Add 2021.1 live read-only prerequisites and exact-session evidence",
        "exact_command": EXACT_LIVE_COMMAND,
        "env": _expected_env(),
        "get_info": _stable_get_info_summary(info),
        "assertions": {
            "displayName": EXPECTED_DISPLAY_NAME,
            "build": 8108,
            "year": 2021,
            "branch": EXPECTED_BRANCH,
            "isCommandLine": True,
        },
        "sandbox_project": sandbox_project,
        "sandbox_required": True,
        "source_project_mutation_allowed": False,
        "mutation_attempted": False,
        "destructive_enabled": False,
        "read_only_waapi_operations": READ_ONLY_WAAPI_OPERATIONS,
        "follow_on_read_only_waapi_operations": FOLLOW_ON_READ_ONLY_WAAPI_OPERATIONS,
        "evidence_scope": "prerequisite getInfo exact-session proof before object.get matrix promotion",
        "recorded_at_unix": int(time.time()),
    }
    TASK_PREREQUISITE_EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    TASK_PREREQUISITE_EVIDENCE.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _expected_env() -> dict[str, str]:
    return {
        ENV_WWISE_VERSION: EXPECTED_WWISE_VERSION,
        ENV_WWISE_CONSOLE: str(EXPECTED_WWISE_CONSOLE),
        ENV_WWISE_SAMPLE_PROJECT_PATH: str(EXPECTED_SAMPLE_PROJECT),
        ENV_WWISE_LIVE: "1",
    }
