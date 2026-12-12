from __future__ import annotations

from pathlib import Path

import pytest  # pyright: ignore[reportMissingImports]

from tests.live.read_only import require_read_only_environment
from tests.destructive.support.live_environment import (  # pyright: ignore[reportMissingImports]
    LiveEnvironmentContract,
    WWISE_2022_1_CONSOLE_PATH,
)


EXPECTED_WWISE_VERSION = "2022.1"
EXPECTED_WWISE_CONSOLE = WWISE_2022_1_CONSOLE_PATH
EXPECTED_SAMPLE_PROJECT = Path(__file__).resolve().parents[2] / "tests" / "_org" / EXPECTED_WWISE_VERSION / "SampleProject.wproj"


@pytest.mark.live
def test_2022_live_environment_prerequisites_fail_fast() -> None:
    require_2022_live_environment()


def require_2022_live_environment() -> LiveEnvironmentContract:
    return require_read_only_environment(
        EXPECTED_WWISE_VERSION, EXPECTED_WWISE_CONSOLE, EXPECTED_SAMPLE_PROJECT,
        gate="focused live gates",
    )
