from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest  # pyright: ignore[reportMissingImports]

from tests.support.active_gate_failures import skip_or_fail_strict_real  # pyright: ignore[reportMissingImports]
from tests.live.read_only import require_read_only_environment
from tests.destructive.support.live_environment import (  # pyright: ignore[reportMissingImports]
    ENV_WWISE_CONSOLE,
    ENV_WWISE_LIVE,
    ENV_WWISE_SAMPLE_PROJECT_PATH,
    ENV_WWISE_VERSION,
    LiveEnvironmentContract,
    WWISE_2024_1_CONSOLE_PATH,
    WWISE_2024_1_SAMPLE_PROJECT_PATH,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_WWISE_VERSION = "2024.1"
EXPECTED_WWISE_CONSOLE = WWISE_2024_1_CONSOLE_PATH
EXPECTED_SAMPLE_PROJECT = WWISE_2024_1_SAMPLE_PROJECT_PATH
PREREQUISITE_EVIDENCE = (
    REPO_ROOT
    / ".waapi-skill-state"
    / "evidence"
    / "wwise-2024-waapi-integration-coverage"
    / "live-read-only"
    / "prerequisites-unavailable.json"
)


@pytest.mark.live
def test_2024_live_environment_prerequisites_fail_fast() -> None:
    require_2024_live_environment()


def require_2024_live_environment() -> LiveEnvironmentContract:
    return require_read_only_environment(
        EXPECTED_WWISE_VERSION, EXPECTED_WWISE_CONSOLE, EXPECTED_SAMPLE_PROJECT,
        gate="live smoke gates", on_blocked=_skip_with_prerequisite_evidence,
    )


def _skip_with_prerequisite_evidence(reason: str) -> None:
    PREREQUISITE_EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "status": "skipped-before-sandbox-copy",
        "reason": reason,
        "expected": {
            ENV_WWISE_VERSION: EXPECTED_WWISE_VERSION,
            ENV_WWISE_CONSOLE: str(EXPECTED_WWISE_CONSOLE),
            ENV_WWISE_SAMPLE_PROJECT_PATH: str(EXPECTED_SAMPLE_PROJECT),
            ENV_WWISE_LIVE: "1",
        },
        "actual": {
            ENV_WWISE_VERSION: os.getenv(ENV_WWISE_VERSION),
            ENV_WWISE_CONSOLE: os.getenv(ENV_WWISE_CONSOLE),
            ENV_WWISE_SAMPLE_PROJECT_PATH: os.getenv(ENV_WWISE_SAMPLE_PROJECT_PATH),
            ENV_WWISE_LIVE: os.getenv(ENV_WWISE_LIVE),
        },
        "mutation_attempted": False,
        "sandbox_copy_attempted": False,
        "recorded_at_unix": int(time.time()),
    }
    PREREQUISITE_EVIDENCE.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    skip_or_fail_strict_real(reason)
