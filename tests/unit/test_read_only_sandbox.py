"""Exercise the selected Live entry points with a fake Console and WAAPI endpoint."""

import json
from types import SimpleNamespace

import pytest

from tests.destructive.support import sandbox_fixture
from tests.live import (
    read_only,
    test_2021_1_reflection_prerequisites as reflection_21,
    test_2022_live_prerequisites as prerequisites_22,
    test_2022_reflection_inventory as reflection_22,
    test_2022_waql_live_matrix as waql_22,
    test_2025_1_waql_live_matrix as waql_25,
)
from tests.unit.test_2021_1_live_environment_contract import configure_2021_contract, make_console, make_project
from tests.unit.test_manifest_determinism import FakeReflectionCaller
from wwise_waapi.headless import CleanupReport, ReadinessTimeout


def _console(tmp_path, monkeypatch, year, *, timeout=False):
    source = make_project(tmp_path / "source" / "SampleProject.wproj")
    console = make_console(tmp_path / "WwiseConsole.sh")
    monkeypatch.setenv("WWISE_VERSION", f"{year}.1")
    monkeypatch.setenv("WWISE_CONSOLE", str(console))
    monkeypatch.setenv("WWISE_SAMPLE_PROJECT_PATH", str(source))
    monkeypatch.setenv("WWISE_LIVE", "1")
    monkeypatch.delenv("WWISE_TEST_CONFIG", raising=False)
    monkeypatch.delenv("WWISE_SANDBOX_KEEP_ON_FAILURE", raising=False)
    if year == 2021:
        configure_2021_contract(monkeypatch, console_path=console, sample_project_path=source)
        modules = [reflection_21]
        for name in ("TASK_PREREQUISITE_EVIDENCE", "TASK_REFLECTION_EVIDENCE", "REFLECTION_EVIDENCE_ROOT",
                     "PREREQUISITE_EVIDENCE", "READ_ONLY_PREREQUISITE_EVIDENCE"):
            monkeypatch.setattr(reflection_21, name, tmp_path / name)
    else:
        modules = [prerequisites_22, reflection_22, waql_22]
        monkeypatch.setattr(waql_22, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(waql_22, "EVIDENCE_ROOT", tmp_path / "waql")
    monkeypatch.setattr(modules[0], "EXPECTED_WWISE_CONSOLE", console)
    monkeypatch.setattr(modules[0], "EXPECTED_SAMPLE_PROJECT", source)
    for module in modules:
        if hasattr(module, "SANDBOX_ROOT"):
            monkeypatch.setattr(module, "SANDBOX_ROOT", tmp_path / "copies")

    launches = []

    class Console:
        waapi_url = "fake"
        port = 30001
        process = SimpleNamespace(pid=123)
        ready_result = {"version": {"year": year, "major": 1, "displayName": f"v{year}.1"}}

        def __init__(self, *, project_path, launch_cwd_path, **kwargs):
            self.launch_cwd = launch_cwd_path
            self.project = project_path
            self.command = [str(console), "waapi-server", str(project_path)]
            self.cleanup_report = None

        def run_until_ready(self):
            assert self.project.is_relative_to(tmp_path / "copies")
            assert self.project.read_bytes() == source.read_bytes()
            launches.append(self)
            if timeout:
                raise ReadinessTimeout("fixture timeout", {})

        def shutdown(self, **kwargs):
            self.cleanup_report = CleanupReport(123, None, True)
            self.process = None

    monkeypatch.setattr(sandbox_fixture, "HeadlessLifecycle", Console)
    return launches


def test_2022_optional_placeholder_is_recorded_without_dispatch(tmp_path, monkeypatch):
    launches = _console(tmp_path, monkeypatch, 2022)
    queries = []

    def call(uri, args, *, options):
        assert uri == "ak.wwise.core.object.get"
        query = args["waql"]
        queries.append(query)
        if query in ('"\\Actor-Mixer Hierarchy"', 'from object "root"', '"\\Actor-Mixer Hierarchy" where childrenCount >= 0'):
            root = {"id": "root", "name": "Actor-Mixer Hierarchy", "path": "\\Actor-Mixer Hierarchy", "childrenCount": 0}
            return {"return": [{key: value for key, value in root.items() if key in options["return"]}]}
        return {"return": []}

    client = SimpleNamespace(call=call, disconnect=lambda: None)
    monkeypatch.setattr(read_only, "default_waapi_client_factory", lambda url: client)
    waql_22.test_2022_live_waql_object_get_matrix_runs_read_only_against_sandbox()

    assert queries[1] == 'from object "root"'
    assert len(queries) == 8 and not any("select ancestors" in query for query in queries)
    assert len(launches) == 1 and not launches[0].project.exists()
    evidence = waql_22.EVIDENCE_ROOT / "ancestor_traversal_from_discovered_descendant.json"
    skipped = json.loads(evidence.read_text(encoding="utf-8"))
    assert skipped["status"] == "skipped" and "placeholder" in skipped["reason"]


def test_2022_waql_timeout_fails_after_cleanup_and_records_blocker(tmp_path, monkeypatch):
    launches = _console(tmp_path, monkeypatch, 2022, timeout=True)
    with pytest.raises(ReadinessTimeout, match="fixture timeout"):
        waql_22.test_2022_live_waql_object_get_matrix_runs_read_only_against_sandbox()

    launch, = launches
    assert launch.cleanup_report.is_clean
    assert not launch.project.exists()
    path = waql_22.EVIDENCE_ROOT / "task-5-waql-live-blocker.json"
    blocked = json.loads(path.read_text(encoding="utf-8"))
    assert blocked["status"] == "blocked" and blocked["error_type"] == "ReadinessTimeout"
    assert blocked["test"] in blocked["command"]
    assert "tests/live/test_2022_waql_live_matrix.py::" in blocked["test"]


def test_unclean_shutdown_retains_live_copy_and_checks_source(tmp_path, monkeypatch):
    launches = _console(tmp_path, monkeypatch, 2022)
    contract = prerequisites_22.require_2022_live_environment()
    monkeypatch.setattr(read_only, "default_waapi_client_factory", lambda url: SimpleNamespace(disconnect=lambda: None))
    with pytest.raises(sandbox_fixture.SandboxFixtureError, match="residual processes") as caught:
        with read_only.read_only_sandbox(contract, tmp_path / "copies") as (_, project):
            launch, = launches

            def shutdown(**kwargs):
                launch.cleanup_report = CleanupReport(123, None, False)

            launch.shutdown = shutdown
            (tmp_path / "source" / "drift.wproj").write_text("changed")

    assert project.is_file()
    metadata = json.loads((project.parent / "sandbox-metadata.json").read_text())
    assert metadata["process_cleanup_result"] == "residual-processes"
    assert any(str(project) in note for note in caught.value.__notes__)
    assert any("source hash" in note for note in caught.value.__notes__)


def _reflection_client(monkeypatch, display="v2021.1.14", branch="wwise_v2021.1"):
    reflection = FakeReflectionCaller(
        [{"uri": "ak.wwise.core.object.get"}], [{"uri": "ak.wwise.core.object.created"}],
    )

    version = (2022, 19, 8584) if display == "v2022.1.19" else (2021, 14, 8108)

    def call(uri, args=None):
        if uri == "ak.wwise.core.getInfo":
            return {
                "branch": branch, "isCommandLine": True,
                "version": {"displayName": display, "year": version[0], "major": 1, "minor": version[1], "build": version[2]},
            }
        return reflection.call(uri, args)

    client = SimpleNamespace(call=call, disconnect=lambda: None)
    monkeypatch.setattr(read_only, "default_waapi_client_factory", lambda url: client)
    return reflection


def test_2021_prerequisites_and_reflection_use_one_copy(tmp_path, monkeypatch):
    launches = _console(tmp_path, monkeypatch, 2021)
    _reflection_client(monkeypatch)
    reflection_21.test_2021_1_live_reflection_prerequisites_and_resource_generation(tmp_path)
    launch, = launches
    assert launch.cleanup_report.is_clean and not launch.project.exists()
    prereq = json.loads(reflection_21.TASK_PREREQUISITE_EVIDENCE.read_text(encoding="utf-8"))
    reflected = json.loads(reflection_21.TASK_REFLECTION_EVIDENCE.read_text(encoding="utf-8"))
    assert prereq["sandbox_project"] == str(launch.project)
    assert prereq["get_info"] == reflected["get_info"]
    assert prereq["get_info"]["version"]["build"] == 8108
    assert "test_2021_1_reflection_prerequisites.py::" in prereq["exact_command"]
    assert reflected["status"] == "reflected"
    assert (tmp_path / "reflected-manifest/2021.1/schemas.json").is_file()


@pytest.mark.parametrize("override", ["displayName", "branch"])
def test_2021_wrong_session_stops_before_reflection(tmp_path, monkeypatch, override):
    launches = _console(tmp_path, monkeypatch, 2021)
    reflection = _reflection_client(monkeypatch, **(
        {"display": "2021.1.14"} if override == "displayName" else {"branch": "wwise_v2021.1.14"}
    ))
    with pytest.raises(AssertionError, match=override):
        reflection_21.test_2021_1_live_reflection_prerequisites_and_resource_generation(tmp_path)
    launch, = launches
    assert launch.cleanup_report.is_clean and not launch.project.exists()
    assert not reflection.calls
    assert not reflection_21.TASK_PREREQUISITE_EVIDENCE.exists()
    assert not reflection_21.TASK_REFLECTION_EVIDENCE.exists()


def test_2021_wrong_path_stops_before_copy(tmp_path, monkeypatch):
    launches = _console(tmp_path, monkeypatch, 2021)
    wrong = make_project(tmp_path / "wrong" / "SampleProject.wproj")
    monkeypatch.setenv("WWISE_SAMPLE_PROJECT_PATH", str(wrong))
    monkeypatch.setenv("WWISE_STRICT_REAL", "1")
    with pytest.raises(pytest.fail.Exception, match="exact 2021.1 SampleProject path"):
        reflection_21.test_2021_1_live_reflection_prerequisites_and_resource_generation(tmp_path)
    assert not launches and not (tmp_path / "copies").exists()
    for path in (reflection_21.PREREQUISITE_EVIDENCE, reflection_21.READ_ONLY_PREREQUISITE_EVIDENCE):
        assert json.loads(path.read_text(encoding="utf-8"))["sandbox_copy_attempted"] is False


def test_2022_reflection_persists_a_sandbox_inventory(tmp_path, monkeypatch):
    launches = _console(tmp_path, monkeypatch, 2022)
    _reflection_client(monkeypatch, display="v2022.1.19", branch="wwise_v2022.1")
    reflection_22.test_2022_live_reflection_inventory_runs_against_sandbox(tmp_path)
    launch, = launches
    assert launch.cleanup_report.is_clean and not launch.project.exists()
    assert (tmp_path / "2022.1/schemas.json").is_file()


def test_2025_placeholder_stays_required_even_with_legacy_skip_flag():
    case = next(row for row in waql_25._load_matrix()["live_cases"] if row.get("placeholders"))
    with pytest.raises(AssertionError, match="placeholder containers_root_id"):
        waql_25._render_case({**case, "skip_if_placeholder_missing": True}, {})
