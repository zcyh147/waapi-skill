from __future__ import annotations

import pytest  # pyright: ignore[reportMissingImports]

from tests.live.read_only import require_read_only_environment
from tests.destructive.support.live_environment import (  # pyright: ignore[reportMissingImports]
    LiveEnvironmentContract,
    WWISE_2023_1_CONSOLE_PATH,
    WWISE_2023_1_SAMPLE_PROJECT_PATH,
)


EXPECTED_WWISE_VERSION = "2023.1"
EXPECTED_WWISE_CONSOLE = WWISE_2023_1_CONSOLE_PATH
EXPECTED_SAMPLE_PROJECT = WWISE_2023_1_SAMPLE_PROJECT_PATH


@pytest.mark.live
def test_2023_live_environment_prerequisites_fail_fast() -> None:
    require_2023_live_environment()


def require_2023_live_environment() -> LiveEnvironmentContract:
    return require_read_only_environment(
        EXPECTED_WWISE_VERSION, EXPECTED_WWISE_CONSOLE, EXPECTED_SAMPLE_PROJECT,
        gate="live smoke gates",
    )
