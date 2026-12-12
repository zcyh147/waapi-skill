"""Private samples for offline runtime tests. Loader and drift tests read their own files."""

from copy import deepcopy
from functools import cache
from pathlib import Path

from tests.semantic.support.codex_eval_bundle_v3 import (
    EvalBundleV3,
    OnlineScenario,
    load_eval_bundle_v3,
)


@cache
def _templates() -> EvalBundleV3:
    # Only the committed suite is fixed for the lifetime of this test process.
    root = Path(__file__).resolve().parents[2]
    return load_eval_bundle_v3(root / "skills" / "waapi-skill" / "evals" / "suite-v3.json")


def fixed_scenario(scenario_id: str) -> OnlineScenario:
    # OnlineScenario is frozen, but its fixture, trigger and cleanup can be edited.
    return deepcopy(_templates().scenario(scenario_id))


def fixed_soundbank_scenarios() -> list[OnlineScenario]:
    from tests.semantic.support.codex_soundbank_runtime_v3 import SOUNDBANK_APIS

    return [deepcopy(case) for case in _templates().scenarios if case.api in SOUNDBANK_APIS]


def fixed_cli_scenarios() -> tuple[OnlineScenario, ...]:
    from tests.semantic.support.codex_cli_runtime_v3 import all_cli_scenarios

    return deepcopy(all_cli_scenarios(_templates().scenarios))
