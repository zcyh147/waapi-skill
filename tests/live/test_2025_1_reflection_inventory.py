from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

import pytest  # pyright: ignore[reportMissingImports]

from tests.live.read_only import audit_reflection_round_trip, read_only_sandbox

from tests.live.test_2025_1_live_prerequisites import (  # pyright: ignore[reportMissingImports]
    EXPECTED_WWISE_VERSION,
    require_2025_live_environment,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
SANDBOX_ROOT = REPO_ROOT / ".waapi-skill-state" / "runtime" / "wwise-2025-live-read-only-sandboxes"
WWISE_BUILD = "2025.1.7.9143"


@pytest.mark.parametrize("display_name", ["2025.1", "2025.1.7", "v2025.1.7"])
def test_2025_version_display_name_accepts_expected_2025_1_shapes(display_name: str) -> None:
    _assert_2025_version_display_name(display_name)


@pytest.mark.parametrize("display_name", ["2022.1.14", "v2023.1.19", "2024.1.13", "v2025.2.0"])
def test_2025_version_display_name_rejects_wrong_major_minor(display_name: str) -> None:
    with pytest.raises(AssertionError):
        _assert_2025_version_display_name(display_name)


@pytest.mark.live
def test_2025_live_reflection_inventory_runs_against_sandbox(tmp_path: Path) -> None:
    contract = require_2025_live_environment()
    with read_only_sandbox(contract, SANDBOX_ROOT) as (client, _):
        info = _metadata(client.call("ak.wwise.core.getInfo"))
        _assert_2025_version_display_name(info["version"]["displayName"])
        assert info["isCommandLine"] is True

        audit = audit_reflection_round_trip(
            client,
            tmp_path,
            version=EXPECTED_WWISE_VERSION,
            inventory_source="live-reflection-2025.1-sandbox-read-only",
            wwise_build=WWISE_BUILD,
        )
        assert audit.manifest_function_count == 154
        assert audit.manifest_topic_count == 31


def _metadata(result: Any) -> Mapping[str, Any]:
    assert isinstance(result, Mapping), f"getInfo result must be a mapping, got {type(result).__name__}"
    version = result.get("version")
    assert isinstance(version, Mapping), f"getInfo result must include version mapping, got {result!r}"
    return result


def _assert_2025_version_display_name(display_name: Any) -> None:
    assert isinstance(display_name, str), f"version displayName must be a string, got {type(display_name).__name__}"
    normalized = display_name.removeprefix("v")
    assert normalized == EXPECTED_WWISE_VERSION or normalized.startswith(f"{EXPECTED_WWISE_VERSION}."), (
        f"version displayName {display_name!r} must target {EXPECTED_WWISE_VERSION}"
    )
