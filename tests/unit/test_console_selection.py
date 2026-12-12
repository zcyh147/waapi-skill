"""Exercise the real collection hook with disposable modules and no Wwise."""
from __future__ import annotations

import sys

import pytest

from tests import conftest as root_conftest


WORKFLOW = "tests/destructive/test_gateway_workflow_transaction_matrix.py"
OTHER = "tests/destructive/test_gateway_transaction_matrix.py"
ORDINARY = OTHER + "::test_gateway_transaction_object_lifecycle_across_selected_version"


@pytest.mark.parametrize("nodes,version,required", [
    pytest.param([ORDINARY, WORKFLOW + "::test_console_project_create_close_acceptance"],
                 "2025.1", "2025.1", id="cross-module"),
    pytest.param([WORKFLOW + "::test_console_owned_additional_runtime_read_batch"],
                 "2022.1", "2023.1, 2024.1, 2025.1", id="wrong-version"),
    pytest.param([WORKFLOW + "::test_cli_console_business_soundbank_generate",
                  WORKFLOW + "::test_exact_lua_file_business_drafts_preserve_source_and_loader_boundary"],
                 "2023.1", "2023.1, 2025.1", id="same-module"),
    pytest.param([WORKFLOW + "::test_console_owned_older_transport_profiler_diagnostic"],
                 "2021.1", None, id="single"),
    pytest.param([ORDINARY, WORKFLOW + "::test_closed_gateway_workflows_across_selected_version",
                  WORKFLOW + "::test_exact_inline_lua_is_result_schema_only_or_explicitly_host_blocked"],
                 "2025.1", None, id="compatible"),
])
def test_console_selection_precedes_any_setup(tmp_path, monkeypatch, capsys, nodes, version, required):
    monkeypatch.setenv("WWISE_VERSION", version)
    monkeypatch.setenv("WWISE_LIVE", "1")
    monkeypatch.setenv("WWISE_DESTRUCTIVE", "1")
    monkeypatch.delenv("WAAPI_TEST_BATCH_RESULT", raising=False)
    monkeypatch.setattr(root_conftest, "REPO_ROOT", tmp_path)
    ini = tmp_path / "pytest.ini"
    ini.write_text("[pytest]\n")
    paths = []
    for node in nodes:
        module, name = node.split("::")
        path = tmp_path / module
        if path not in paths:
            paths.append(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as stream:
            stream.write(f"def {name}(): pass\n")
    # The full files also contain a conflicting case outside the effective selection.
    with (tmp_path / WORKFLOW).open("a") as stream:
        stream.write("def test_console_project_cli_create_acceptance(): pass\n")
    setups = []

    class Sandbox:
        def pytest_runtest_setup(self, item):
            # Even the first fixture setup could copy, launch and write evidence.
            setups.append(item.nodeid)

    args = ["-c", str(ini), "-q", "-k", "not test_console_project_cli_create_acceptance", *map(str, paths)]
    monkeypatch.setattr(sys, "path", sys.path.copy())
    for path in paths:
        monkeypatch.delitem(sys.modules, path.stem, raising=False)
    try:
        code = pytest.main(args, plugins=[root_conftest, Sandbox()])
    finally:
        for path in paths:
            sys.modules.pop(path.stem, None)
    if required is None:
        assert code == pytest.ExitCode.OK
        assert setups == nodes
        return
    assert setups == []
    assert code == pytest.ExitCode.USAGE_ERROR
    error = capsys.readouterr().err
    assert all(node in error for node in nodes), error
    assert required in error
    assert all(f"{n} requires " in error for n in nodes if n.startswith(WORKFLOW)), error
