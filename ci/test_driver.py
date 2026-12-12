from __future__ import annotations

import os
import subprocess
import sys
import time
import tomllib
from importlib import metadata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / "skills" / "waapi-skill"
# The standalone launcher also uses the existing developer-only test helpers.
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SKILL_DIR) not in sys.path:
    sys.path.insert(0, str(SKILL_DIR))

if __package__:
    from .test_readiness import (NODE_HINT, ReadinessBlocked, pytest_token_roles,
                                 report_readiness, targeted_nodes, validate_nonlive_readiness)
    from .resolve_live_test_config import LiveTestConfigError
    from .run_live_test_command import main as run_live_test_command
else:  # Executed directly by ci/test.sh or ci/test.bat.
    from test_readiness import (NODE_HINT, ReadinessBlocked, pytest_token_roles,
                               report_readiness, targeted_nodes, validate_nonlive_readiness)
    from resolve_live_test_config import LiveTestConfigError
    from run_live_test_command import main as run_live_test_command


SUPPORTED_VERSIONS = ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1")
SUPPORTED_VERSION_ARGUMENTS = frozenset((*SUPPORTED_VERSIONS, "all", "none"))
SUPPORTED_MODES = frozenset(
    {
        "program",
        "nonlive",
        "notice-fast",
        "default",
        "all",
        "smoke",
        "live",
        "destructive",
        "matrix",
    }
)
DEFAULT_VERSION_BY_MODE = {
    "program": "none",
    "nonlive": "none",
    "notice-fast": "none",
    "default": "none",
    "all": "all",
    "matrix": "all",
}
RETIRED_FOCUSED_MODE = (
    "focused mode has been retired. For a targeted run use "
    "--mode nonlive -- <node-id>, for example "
    "--mode nonlive -- tests/unit/test_ci_test_script.py::test_ci_test_help_mentions_all_mode"
)
WWISE_BUILDS = {
    "2021.1": "2021.1.14.8108",
    "2022.1": "2022.1.19.8584",
    "2023.1": "2023.1.19.8928",
    "2024.1": "2024.1.13.9056",
    "2025.1": "2025.1.7.9143",
}

LIVE_TEST_NODES = {
    "2021.1": (
        "tests/live/test_2021_1_live_prerequisites.py::test_2021_1_live_read_only_prerequisites_validate_exact_get_info_before_matrix",
        "tests/live/test_2021_1_reflection_prerequisites.py::test_2021_1_live_reflection_prerequisites_and_resource_generation",
        "tests/live/test_2021_1_object_get_matrix.py::test_2021_1_live_waql_object_get_matrix_runs_read_only_against_sandbox",
        "tests/live/test_2021_1_object_topics_sandbox.py::test_2021_1_live_safe_object_topics_against_sandbox",
        "tests/live/test_gateway_live_matrix.py::test_gateway_read_only_matrix_runs_once_against_copied_sandbox",
    ),
    "2022.1": (
        "tests/live/test_2022_live_prerequisites.py::test_2022_live_environment_prerequisites_fail_fast",
        "tests/live/test_2022_reflection_inventory.py::test_2022_live_reflection_inventory_runs_against_sandbox",
        "tests/live/test_2022_waql_live_matrix.py::test_2022_live_waql_object_get_matrix_runs_read_only_against_sandbox",
        "tests/live/test_2022_1_topic_business_sandbox.py::test_2022_1_topic_business_inputs_against_sandbox",
        "tests/live/test_gateway_live_matrix.py::test_gateway_read_only_matrix_runs_once_against_copied_sandbox",
    ),
    "2023.1": (
        "tests/live/test_2023_reflection_inventory.py::test_2023_live_reflection_inventory_runs_against_sandbox",
        "tests/live/test_2023_waql_live_matrix.py::test_2023_live_waql_object_get_matrix_runs_read_only_against_sandbox",
        "tests/live/test_gateway_live_matrix.py::test_gateway_read_only_matrix_runs_once_against_copied_sandbox",
    ),
    "2024.1": (
        "tests/live/test_2024_reflection_inventory.py::test_2024_live_reflection_inventory_runs_against_sandbox",
        "tests/live/test_2024_waql_live_matrix.py::test_2024_live_waql_object_get_matrix_runs_read_only_against_sandbox",
        "tests/live/test_2024_object_topics_sandbox.py::test_2024_1_live_safe_object_topics_against_sandbox",
        "tests/live/test_gateway_live_matrix.py::test_gateway_read_only_matrix_runs_once_against_copied_sandbox",
    ),
    "2025.1": (
        "tests/live/test_2025_1_reflection_inventory.py::test_2025_live_reflection_inventory_runs_against_sandbox",
        "tests/live/test_2025_1_waql_live_matrix.py::test_2025_live_waql_object_get_matrix_runs_read_only_against_sandbox",
        "tests/live/test_2025_1_object_topics_sandbox.py::test_2025_1_live_safe_object_topics_against_sandbox",
        "tests/live/test_gateway_live_matrix.py::test_gateway_read_only_matrix_runs_once_against_copied_sandbox",
    ),
}

_GATEWAY_DESTRUCTIVE_TEST_NODES = (
    "tests/destructive/test_gateway_transaction_matrix.py::test_gateway_transaction_object_lifecycle_across_selected_version",
    "tests/destructive/test_gateway_transaction_matrix.py::test_gateway_wait_topic_matches_runner_owned_object_create_and_unsubscribes",
    "tests/destructive/test_gateway_workflow_transaction_matrix.py::test_closed_gateway_workflows_across_selected_version",
)
_NATIVE_UNDO_TEST_NODE = {
    "2021.1": "tests/destructive/test_2021_1_project_mutation_sandbox.py::test_2021_undo_begin_end_group_records_supported_group_behavior_without_undo_uri",
    "2022.1": "tests/destructive/test_2022_project_mutation_sandbox.py::test_2022_undo_group_rolls_back_created_object_in_per_test_sandbox",
    "2023.1": "tests/destructive/test_2023_project_mutation_sandbox.py::test_2023_undo_group_rolls_back_created_object_in_per_test_sandbox",
    "2024.1": "tests/destructive/test_2024_project_mutation_sandbox.py::test_2024_undo_group_rolls_back_created_object_in_per_test_sandbox",
    "2025.1": "tests/destructive/test_2025_1_project_mutation_sandbox.py::test_2025_undo_group_rolls_back_created_object_in_per_test_sandbox",
}
DESTRUCTIVE_TEST_NODES = {
    version: (*_GATEWAY_DESTRUCTIVE_TEST_NODES, undo_node)
    for version, undo_node in _NATIVE_UNDO_TEST_NODE.items()
}


class TestDriverError(ValueError):
    """Raised when the public test-launcher request is invalid."""


class TestEnvironmentError(ValueError):
    """Raised before collection when the selected developer Python is incomplete."""


@dataclass(frozen=True)
class TestRequest:
    version: str
    mode: str
    pytest_args: tuple[str, ...]
    batch_plan: Path | None = None
    full_suite: bool = False


@dataclass(frozen=True)
class LiveDefaults:
    config: Path
    console: Path
    project: Path
    sandbox: Path


def usage(*, windows: bool | None = None) -> str:
    on_windows = os.name == "nt" if windows is None else windows
    launcher = r"ci\test.bat" if on_windows else "ci/test.sh"
    default_note = (
        "  - Default Windows Console paths use "
        r"C:\Audiokinetic\Wwise<build>\Authoring\x64\Release\bin\WwiseConsole.exe."
        if on_windows
        else "  - Default macOS paths use the version-matched Audiokinetic installation."
    )
    return f"""Usage:
  {launcher} --mode nonlive -- path/to/test_file.py::test_function
  {launcher} --version <version> --mode <mode> [-- <extra pytest args...>]
  {launcher} --batch-plan /absolute/path/to/plan.json
  {launcher} -v <version> -m <mode> [-- <extra pytest args...>]
  {launcher} <version> <mode> [-- <extra pytest args...>]  # backwards compatible

Versions:
  2021.1 | 2022.1 | 2023.1 | 2024.1 | 2025.1 | all | none

Modes:
  nonlive      Run explicit test functions or parameter IDs (alias: default)
  program      Run the focused pure-program public-route and transaction contract gate
  notice-fast  Run fixed notice/fake runner/archive development regressions
  all          Run non-live suite first, then strict real matrix
  smoke        Run focused WAAPI getInfo smoke via HeadlessLifecycle
  live         Run focused live suite for the selected version
  destructive  Run focused destructive suite for the selected version
  matrix       Run focused live + destructive sequentially (all five versions)

Notes:
  - Use exact pytest node IDs for everyday development.
  - {NODE_HINT}
  - Targeted execution allows at most 10 expanded cases. Use --full-suite
    before -- only for an explicitly authorized broad Non-live run.
  - For an initiative set WAAPI_TEST_WORK=initiative/work-name on every
    targeted run. Keep the original name across tickets and worktrees.
    Limit 300 seconds per item, review after 1800 seconds across items.
  - Run full suites, fixed gates, and real Wwise modes only when explicitly requested.
  - The former focused mode has been retired.
  - Opt-in test-batch/v1 plans select finite groups, sources and dependencies.
    See ci/test_batch.py; an existing evidence root is never reused.
  - Environment overrides are respected if already set:
      WWISE_TEST_CONFIG, WWISE_CONSOLE, WWISE_SAMPLE_PROJECT_PATH,
      WWISE_SANDBOX_ROOT, WWISE_STARTUP_TIMEOUT, WWISE_READINESS_TIMEOUT,
      WWISE_PROBE_TIMEOUT, WWISE_SHUTDOWN_TIMEOUT
      WAAPI_TEST_PYTHON (exact pre-provisioned developer Python)
{default_note}
  - Live/destructive explicit pytest paths or nodes replace the version defaults.
    Flags alone (including -k/-m filters) apply to the version default selection.
  - Default sandbox root if not set:
      .waapi-skill-state/runtime/wwise-waapi-sandboxes/<version>-<mode>

Examples:
  {launcher} --mode nonlive -- tests/unit/test_ci_test_script.py::test_ci_test_help_mentions_all_mode -q

Explicit gates and real Wwise examples:
  {launcher} --mode program -- -q -ra
  {launcher} --mode nonlive --full-suite
  {launcher} --mode notice-fast
  {launcher} --version all --mode all -- -q -ra
  {launcher} --version all --mode matrix
  {launcher} --version 2021.1 --mode live
  {launcher} --version 2024.1 --mode live -- -k object_topics -q
  {launcher} --version 2025.1 --mode live -- tests/live/test_gateway_live_matrix.py -q
  {launcher} 2021.1 live
  {launcher} 2025.1 destructive
  {launcher} all matrix
  {launcher} all smoke
  {launcher} 2022.1 smoke -- -q
"""


def _owned_authoring_requested(pytest_args: Sequence[str]) -> bool:
    return any(value == '--owned-authoring-batch-root' or value.startswith('--owned-authoring-batch-root=')
               for value in pytest_args)


def parse_request(arguments: Sequence[str]) -> TestRequest | None:
    if arguments and arguments[0] == '--batch-plan':
        if len(arguments) != 2:
            raise TestDriverError('--batch-plan requires exactly one plan path')
        return TestRequest('none', 'batch', (), Path(arguments[1]))
    version = ""
    mode = ""
    full_suite = False
    positional: list[str] = []
    pytest_args: tuple[str, ...] = ()
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument in {"-h", "--help"}:
            return None
        if argument == "--full-suite":
            full_suite = True
            index += 1
            continue
        if argument in {"-v", "--version", "-m", "--mode"}:
            if index + 1 >= len(arguments):
                raise TestDriverError(f"Missing value for {argument}")
            value = arguments[index + 1]
            if argument in {"-v", "--version"}:
                if version or not value:
                    raise TestDriverError(f"Expected one version. {NODE_HINT}")
                version = value
            else:
                if value == "focused":
                    raise TestDriverError(RETIRED_FOCUSED_MODE)
                if mode or not value:
                    raise TestDriverError("Expected one mode")
                mode = value
            index += 2
            continue
        if argument == "--":
            pytest_args = tuple(arguments[index + 1 :])
            break
        if argument.startswith("-"):
            raise TestDriverError(f"Unknown option: {argument}")
        positional.append(argument)
        index += 1

    if "focused" in positional:
        raise TestDriverError(RETIRED_FOCUSED_MODE)
    if positional and version:
        raise TestDriverError(f"Unsupported positional argument: {positional[0]}")
    if positional:
        version = positional.pop(0)
        if not version:
            raise TestDriverError(f"Expected one version. {NODE_HINT}")
    if positional and not mode:
        mode = positional.pop(0)
    if positional:
        raise TestDriverError(f"Unsupported positional argument: {positional[0]}")
    if not mode:
        raise TestDriverError("Mode is required (use --mode or positional form).")
    if mode not in SUPPORTED_MODES:
        raise TestDriverError(f"Unsupported mode: {mode}")
    if full_suite and mode not in {"nonlive", "default"}:
        raise TestDriverError("--full-suite requires nonlive or default mode")
    if not version:
        version = DEFAULT_VERSION_BY_MODE.get(mode, "")
    if not version:
        raise TestDriverError(
            f"Version is required for mode '{mode}' (use --version or positional form)."
        )
    if version not in SUPPORTED_VERSION_ARGUMENTS:
        raise TestDriverError(f"Unsupported version: {version}")
    if mode == "notice-fast" and version != "none":
        raise TestDriverError("notice-fast mode is non-live and requires version 'none'")
    if mode == "program" and version != "none":
        raise TestDriverError("program mode is all-version and requires version 'none'")
    if mode == "all" and version != "all":
        raise TestDriverError("all mode requires version 'all'")
    if mode == "matrix" and version != "all":
        raise TestDriverError("matrix mode requires version 'all'")
    if mode in {"smoke", "live", "destructive"} and version == "none":
        raise TestDriverError(f"mode '{mode}' requires a real Wwise version or 'all'")
    if _owned_authoring_requested(pytest_args) and (mode != 'destructive' or version not in SUPPORTED_VERSIONS):
        raise TestDriverError('owned Authoring requires one exact supported destructive lane')
    return TestRequest(version=version, mode=mode, pytest_args=pytest_args, full_suite=full_suite)


def validate_test_environment(
    *,
    repo_root: Path = REPO_ROOT,
    python_version: tuple[int, int] | None = None,
    distribution_version: Callable[[str], str] = metadata.version,
) -> None:
    """Fail before test context or Wwise startup on an incomplete dev runtime."""

    selected_version = (
        (sys.version_info.major, sys.version_info.minor)
        if python_version is None
        else python_version
    )
    if not (3, 11) <= selected_version < (3, 14):
        raise TestEnvironmentError(
            "the selected interpreter must be Python 3.11 through 3.13; "
            f"observed {selected_version[0]}.{selected_version[1]}"
        )
    try:
        with (repo_root / "pyproject.toml").open("rb") as handle:
            project = tomllib.load(handle)
        locked = {
            "waapi-client": project["tool"]["poetry"]["dependencies"]["waapi-client"],
            "pytest": project["tool"]["poetry"]["group"]["dev"]["dependencies"]["pytest"],
        }
    except (KeyError, OSError, tomllib.TOMLDecodeError) as exc:
        raise TestEnvironmentError(
            "pyproject.toml does not expose the locked test runtime"
        ) from exc
    for distribution, constraint in locked.items():
        if not isinstance(constraint, str) or not constraint.startswith("=="):
            raise TestEnvironmentError(
                f"{distribution} must use one exact pyproject version"
            )
        expected = constraint.removeprefix("==")
        try:
            observed = distribution_version(distribution)
        except Exception as exc:  # noqa: BLE001 - metadata providers vary by host
            raise TestEnvironmentError(
                f"{distribution} is unavailable in {sys.executable}"
            ) from exc
        if observed != expected:
            raise TestEnvironmentError(
                f"{distribution} version {observed} does not match locked {expected}"
            )


def default_live_paths(
    version: str,
    mode: str,
    *,
    repo_root: Path = REPO_ROOT,
    windows: bool | None = None,
) -> LiveDefaults:
    if version not in WWISE_BUILDS:
        raise TestDriverError(f"Unsupported version: {version}")
    on_windows = os.name == "nt" if windows is None else windows
    build = WWISE_BUILDS[version]
    if on_windows:
        console = Path(
            rf"C:\Audiokinetic\Wwise{build}\Authoring\x64\Release\bin\WwiseConsole.exe"
        )
        project = repo_root / "tests" / "_org" / version / "SampleProject.wproj"
    else:
        console = Path(
            f"/Applications/Audiokinetic/Wwise{build}/Wwise.app/Contents/Tools/WwiseConsole.sh"
        )
        if version == "2022.1":
            project = repo_root / "tests" / "_org" / version / "SampleProject.wproj"
        else:
            project = Path(
                f"/Applications/Audiokinetic/SampleProject{build}/SampleProject/SampleProject.wproj"
            )
    return LiveDefaults(
        config=repo_root / "tests" / "fixtures" / "local" / "live-environment.json",
        console=console,
        project=project,
        sandbox=(
            repo_root
            / ".waapi-skill-state"
            / "runtime"
            / "wwise-waapi-sandboxes"
            / f"{version}-{mode}"
        ),
    )


def build_base_environment(
    environment: Mapping[str, str], *, repo_root: Path = REPO_ROOT
) -> dict[str, str]:
    result = dict(environment)
    skill_dir = str(repo_root / "skills" / "waapi-skill")
    inherited = result.get("PYTHONPATH")
    result["PYTHONPATH"] = (
        f"{skill_dir}{os.pathsep}{inherited}" if inherited else skill_dir
    )
    return result


class TestDriver:
    def __init__(
        self,
        *,
        repo_root: Path = REPO_ROOT,
        environment: Mapping[str, str] | None = None,
        python_executable: str | None = None,
        command_runner: Callable[..., subprocess.CompletedProcess[Any]] | None = None,
        windows: bool | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.repo_root = repo_root.expanduser().resolve(strict=False)
        self.environment = build_base_environment(
            os.environ if environment is None else environment,
            repo_root=self.repo_root,
        )
        # Nested launcher invocations cannot inherit another batch's output or scope.
        for name in tuple(self.environment):
            if name.startswith(("WAAPI_TEST_BATCH_", "WAAPI_TEST_BUDGET_")):
                self.environment.pop(name)
        self.work = self.environment.pop("WAAPI_TEST_WORK", None)
        self.batch_allowance = None
        self.budget_blocked = False
        self.clock = clock
        self.python_executable = sys.executable if python_executable is None else python_executable
        self.command_runner = subprocess.run if command_runner is None else command_runner
        self.windows = os.name == "nt" if windows is None else windows

    def run(self, request: TestRequest) -> int:
        if request.mode == "focused":
            raise TestDriverError(RETIRED_FOCUSED_MODE)
        if request.batch_plan is not None:
            if __package__:
                from .test_batch import run_batch
            else:
                from test_batch import run_batch
            self.batch_allowance = {"seconds": 0, "nodes": []}
            try:
                return run_batch(self, request.batch_plan)
            finally:
                self.batch_allowance = None
        if request.mode == "notice-fast":
            return self._run_notice_fast(request.pytest_args)
        if request.mode == "program":
            return self._run_program(request.pytest_args)
        if request.mode in {"nonlive", "default"}:
            if request.version != "none":
                print(f"Invalid Non-live version. {NODE_HINT}", file=sys.stderr)
                return 1
            return self._run_nonlive(request.pytest_args, targeted=not request.full_suite)
        if request.mode == "all":
            result = self._run_nonlive(request.pytest_args, targeted=False)
            if result != 0:
                return result
            return self._run_matrix(request.pytest_args)
        if request.mode == "matrix":
            return self._run_matrix(request.pytest_args)
        versions = SUPPORTED_VERSIONS if request.version == "all" else (request.version,)
        for version in versions:
            result = self._run_real(version, request.mode, request.pytest_args)
            if result != 0:
                return result
        return 0

    def _run_child(self, command: Sequence[str], environment: Mapping[str, str], **options) -> int:
        try:
            completed = self.command_runner(
                tuple(command),
                cwd=self.repo_root,
                env=dict(environment),
                shell=False,
                check=False,
                **options,
            )
        except OSError as exc:
            print(f"test command failed to start: {exc}", file=sys.stderr)
            return 2
        return int(completed.returncode)

    def _nonlive_environment(self) -> dict[str, str]:
        environment = dict(self.environment)
        environment.update(
            {
                "WWISE_LIVE": "0",
                "WWISE_DESTRUCTIVE": "0",
                "WWISE_STRICT_REAL": "0",
                "PYTHONUTF8": "1",
            }
        )
        return environment

    def _print_context(
        self,
        *,
        environment: Mapping[str, str],
        version: str,
        mode: str,
        pytest_args: Sequence[str],
    ) -> None:
        print("== Test Context ==")
        print(f"version:      {version}")
        print(f"mode:         {mode}")
        print(f"console:      {environment.get('WWISE_CONSOLE', '<unset>')}")
        print(f"project:      {environment.get('WWISE_SAMPLE_PROJECT_PATH', '<unset>')}")
        print(f"sandbox_root: {environment.get('WWISE_SANDBOX_ROOT', '<unset>')}")
        print(f"test_config:  {environment.get('WWISE_TEST_CONFIG', '<unset>')}")
        print(f"pytest args:  {' '.join(pytest_args) if pytest_args else '<none>'}")
        print(flush=True)

    def _run_nonlive(self, pytest_args: Sequence[str], *, targeted: bool = True) -> int:
        started = time.perf_counter()
        try:
            if targeted:
                targeted_nodes(self.repo_root, tuple(pytest_args))
            validate_nonlive_readiness(self.repo_root, tuple(pytest_args))
        except (ReadinessBlocked, ValueError, OSError) as exc:
            report_readiness(started, reason=str(exc), blocked=True)
            print(f"TEST_READINESS_BLOCKED: {exc}", file=sys.stderr)
            return 1
        report_readiness(started, reason="selected Non-live prerequisites ready")
        environment = self._nonlive_environment()
        environment.pop("PYTEST_ADDOPTS", None)
        environment.pop("PYTEST_PLUGINS", None)
        environment["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        options: tuple[str, ...] = ()
        if targeted:
            options = ("-p", "ci.targeted", "-o", "addopts=")
            if result := environment.get("WAAPI_TEST_BATCH_RESULT"):
                options += ("--basetemp", str(Path(result).parent / "pytest"))
        elif any(arg.startswith("--cov") for arg in pytest_args):
            options = ("-p", "pytest_cov.plugin")
        self._print_context(
            environment=environment,
            version="none",
            mode="nonlive",
            pytest_args=pytest_args,
        )
        command = (self.python_executable, "-m", "pytest", "-m", "not live and not destructive",
                   *options, *pytest_args)
        if targeted:
            from ci.budget import run_targeted
            return run_targeted(self, command, environment)
        return self._run_child(command, environment)

    def _run_notice_fast(self, pytest_args: Sequence[str]) -> int:
        environment = self._nonlive_environment()
        for name in (
            "WWISE_VERSION", "WWISE_CONSOLE", "WWISE_SAMPLE_PROJECT_PATH",
            "WWISE_SANDBOX_ROOT", "WWISE_TEST_CONFIG", "WWISE_WAAPI_HOST",
            "WWISE_WAAPI_PORT", "PYTEST_ADDOPTS", "PYTEST_PLUGINS",
        ):
            environment.pop(name, None)
        self._print_context(
            environment=environment, version="none", mode="notice-fast",
            pytest_args=pytest_args,
        )
        return self._run_child(
            (self.python_executable,
             str(self.repo_root / "ci" / "run_notice_fast_tests.py"), *pytest_args),
            environment,
        )

    def _run_program(self, pytest_args: Sequence[str]) -> int:
        environment = self._nonlive_environment()
        for name in (
            "WWISE_VERSION",
            "WWISE_CONSOLE",
            "WWISE_SAMPLE_PROJECT_PATH",
            "WWISE_SANDBOX_ROOT",
            "WWISE_TEST_CONFIG",
            "WWISE_WAAPI_HOST",
            "WWISE_WAAPI_PORT",
            "PYTEST_ADDOPTS",
            "PYTEST_PLUGINS",
        ):
            environment.pop(name, None)
        self._print_context(
            environment=environment,
            version="none",
            mode="program",
            pytest_args=pytest_args,
        )
        return self._run_child(
            (
                self.python_executable,
                str(self.repo_root / "ci" / "run_program_tests.py"),
                str(self.repo_root / "ci" / "program-test-nodes.txt"),
                *pytest_args,
            ),
            environment,
        )

    def _run_real(
        self, version: str, mode: str, pytest_args: Sequence[str]
    ) -> int:
        owned_authoring = _owned_authoring_requested(pytest_args)
        if owned_authoring and (mode != 'destructive' or version not in SUPPORTED_VERSIONS or self.windows):
            raise TestDriverError('owned Authoring currently requires one exact Mac supported destructive lane')
        defaults = default_live_paths(
            version,
            mode,
            repo_root=self.repo_root,
            windows=self.windows,
        )
        selectors, _ = pytest_token_roles(tuple(pytest_args))
        if mode == "smoke":
            child = (str(self.repo_root / "ci" / "wwise_smoke.py"),)
        elif mode == "live":
            child = ("-m", "pytest", *(() if selectors else LIVE_TEST_NODES[version]), *pytest_args)
        elif mode == "destructive":
            child = ("-m", "pytest", *(() if owned_authoring or selectors else DESTRUCTIVE_TEST_NODES[version]), *pytest_args)
        else:
            raise TestDriverError(f"Unsupported real-test mode: {mode}")
        # The live helper treats this fixed prefix only as an argv schema and
        # replaces it with this already-active absolute interpreter. No Poetry
        # or shell child is started.
        helper_argv = (
            "--version",
            version,
            "--mode",
            mode,
            "--repo-root",
            str(self.repo_root),
            "--default-config",
            str(defaults.config),
            "--default-console",
            str(defaults.console),
            "--default-project",
            str(defaults.project),
            "--default-sandbox",
            str(defaults.sandbox),
            "--",
            "poetry",
            "run",
            "python",
            *child,
        )
        return run_live_test_command(
            helper_argv,
            command_runner=self.command_runner,
            python_executable=self.python_executable,
            environment={**self.environment, **({'WWISE_AUTHORING_LIVE': '1'} if owned_authoring else {})},
        )

    def _run_matrix(self, pytest_args: Sequence[str]) -> int:
        for version in SUPPORTED_VERSIONS:
            for mode in ("live", "destructive"):
                result = self._run_real(version, mode, pytest_args)
                if result != 0:
                    return result
        return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    environment: Mapping[str, str] | None = None,
    python_executable: str | None = None,
    command_runner: Callable[..., subprocess.CompletedProcess[Any]] | None = None,
    repo_root: Path = REPO_ROOT,
    windows: bool | None = None,
) -> int:
    arguments = tuple(sys.argv[1:] if argv is None else argv)
    try:
        request = parse_request(arguments)
        if request is not None and request.mode in {"matrix", "all"}:
            selectors, _ = pytest_token_roles(request.pytest_args)
            unit_root = (repo_root / "tests" / "unit").resolve(strict=False)
            for selector in selectors:
                path = Path(selector.split("::", 1)[0]).expanduser()
                selected_path = path if path.is_absolute() else repo_root / path
                if selected_path.resolve(strict=False).is_relative_to(unit_root):
                    raise TestDriverError(
                        "Unit selectors cannot run in matrix/all mode; "
                        "use --mode nonlive -- with the same pytest selection."
                    )
    except TestDriverError as exc:
        print(str(exc), file=sys.stderr)
        print(usage(windows=windows), file=sys.stderr, end="")
        return 1
    if request is None:
        print(usage(windows=windows), end="")
        return 0
    started = time.perf_counter()
    try:
        validate_test_environment(repo_root=repo_root)
    except TestEnvironmentError as exc:
        report_readiness(started, reason=str(exc), blocked=True)
        print(f"TEST_ENVIRONMENT_BLOCKED: {exc}", file=sys.stderr)
        print(
            "Select a complete interpreter with WAAPI_TEST_PYTHON or provision "
            "this worktree with Poetry before retrying.",
            file=sys.stderr,
        )
        return 4
    report_readiness(started, reason="locked developer interpreter ready")
    try:
        return TestDriver(
            repo_root=repo_root,
            environment=environment,
            python_executable=python_executable,
            command_runner=command_runner,
            windows=windows,
        ).run(request)
    except (LiveTestConfigError, TestDriverError, OSError) as exc:
        print(f"test driver error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
