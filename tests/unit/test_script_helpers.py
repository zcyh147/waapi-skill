from __future__ import annotations

import importlib
import os
import signal
import subprocess
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

import pytest  # pyright: ignore[reportMissingImports]

from tests.support.platform_filesystem import create_symlink_or_skip

script_config = importlib.import_module("scripts.config")
run_script = importlib.import_module("scripts.run")
setup_script = importlib.import_module("scripts.setup_environment")


REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_ROOT = REPO_ROOT / "skills" / "waapi-skill"


def _test_venv_python(venv_root: Path) -> Path:
    return venv_root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _write_executable_test_python(venv_root: Path) -> Path:
    python = _test_venv_python(venv_root)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text("fake interpreter", encoding="utf-8")
    python.chmod(0o755)
    (venv_root / "pyvenv.cfg").write_text(f"home = {Path(sys.executable).parent}\n", encoding="utf-8")
    return python


class CompletedPopen:
    def __init__(self, returncode: int = 0) -> None:
        self.returncode = returncode

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        return self.returncode

    def poll(self) -> int:
        return self.returncode


def test_script_config_exports_expected_paths_and_targets() -> None:
    assert script_config.SKILL_DIR == SKILL_ROOT
    assert script_config.VENV_DIR == script_config.SKILL_DIR / ".venv"
    assert script_config.PACKAGED_SCRIPT_ALLOWLIST == frozenset(
        {"gateway.py", "setup_environment.py"}
    )
    assert script_config.COVERAGE_MINIMUM == 85
    assert script_config.CORE_COVERAGE_TARGETS["manifest"] == 95


def test_environment_ready_marker_binds_requirements_and_rejects_symlink(
    tmp_path: Path,
) -> None:
    skill_root = tmp_path / "skill"
    venv_root = skill_root / ".venv"
    skill_root.mkdir()
    requirements = skill_root / "requirements.txt"
    requirements.write_text("waapi-client==0.8.1\n", encoding="utf-8")

    _write_executable_test_python(venv_root)
    marker = script_config.write_environment_ready_marker(venv_root, skill_root)

    assert script_config.environment_is_ready(venv_root, skill_root) is True
    requirements.write_text("waapi-client==0.8.2\n", encoding="utf-8")
    assert script_config.environment_is_ready(venv_root, skill_root) is False
    marker.unlink()
    outside = tmp_path / "outside-ready-marker"
    outside.write_text(
        script_config.environment_ready_marker_contents(skill_root),
        encoding="utf-8",
    )
    create_symlink_or_skip(marker, outside)
    assert script_config.environment_is_ready(venv_root, skill_root) is False


def test_launcher_redacts_invalid_version_before_bootstrap(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        run_script.main(["--version", "private-version", "gateway.py", "query-schema"])
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert "private-version" not in error
    assert "2021.1" in error and "2025.1" in error


def test_run_main_without_script_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_script.main([]) == 0
    captured = capsys.readouterr()
    assert "Run Wwise WAAPI skill scripts" in captured.out


def test_run_process_rejects_direct_execution_when_codex_gateway_is_required() -> None:
    environment = dict(os.environ)
    environment[run_script.CODEX_GATEWAY_REQUIRED_ENV] = "1"

    result = subprocess.run(
        [sys.executable, str(SKILL_ROOT / "scripts" / "run.py"), "gateway.py", "status"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == run_script.CODEX_GATEWAY_REQUIRED_EXIT_CODE
    assert result.stdout == ""
    assert "Direct run.py execution is disabled" in result.stderr
    assert "authorized WAAPI gateway broker" in result.stderr


def test_run_main_executes_existing_script_when_bootstrap_is_stubbed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv")
    run_script.VENV_DIR.mkdir(parents=True)
    monkeypatch.setattr(run_script, "bootstrap_if_needed", lambda: None)

    calls: list[list[str]] = []

    def fake_popen(cmd, **kwargs):
        del kwargs
        calls.append([str(part) for part in cmd])
        return CompletedPopen()

    monkeypatch.setattr(run_script.subprocess, "Popen", fake_popen)
    assert run_script.main(["setup_environment.py", "--check"]) == 0
    assert calls and calls[0][0].endswith(("python", "python.exe"))


@pytest.mark.skipif(os.name == "nt", reason="POSIX SIGINT cleanup integration")
def test_run_main_returns_standard_interrupt_code_without_wrapper_traceback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    skill_root = tmp_path / "skill"
    scripts_root = skill_root / "scripts"
    scripts_root.mkdir(parents=True)
    marker = tmp_path / "cleanup-marker.txt"
    ready = tmp_path / "ready.txt"
    (scripts_root / "gateway.py").write_text(
        "\n".join(
            (
                "import signal",
                "import sys",
                "import time",
                "from pathlib import Path",
                "marker = Path(sys.argv[1])",
                "ready = Path(sys.argv[2])",
                "def cancel(signum, frame):",
                "    del signum, frame",
                "    time.sleep(0.35)",
                "    marker.write_text('cleaned', encoding='utf-8')",
                "    print('{\"status\":\"cancelled\"}', flush=True)",
                "    raise SystemExit(130)",
                "signal.signal(signal.SIGINT, cancel)",
                "ready.write_text('ready', encoding='utf-8')",
                "while True:",
                "    time.sleep(0.05)",
                "",
            )
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(run_script, "SKILL_DIR", skill_root)
    monkeypatch.setattr(run_script, "venv_python", lambda: Path(sys.executable))
    monkeypatch.setattr(run_script, "bootstrap_if_needed", lambda: None)
    real_popen = subprocess.Popen
    launched: list[InterruptingPopen] = []

    class InterruptingPopen:
        def __init__(self, command: list[str]) -> None:
            self.process = real_popen(command)
            self.initial_wait = True
            self.forwarded_signals: list[int] = []
            self.terminated = False
            self.killed = False

        def wait(self, timeout: float | None = None) -> int:
            if self.initial_wait:
                self.initial_wait = False
                deadline = time.monotonic() + 2.0
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert ready.exists(), "temporary gateway did not install its handler"
                self.process.send_signal(signal.SIGINT)
                raise KeyboardInterrupt
            return self.process.wait(timeout=timeout)

        def poll(self) -> int | None:
            return self.process.poll()

        def send_signal(self, requested_signal: int) -> None:
            self.forwarded_signals.append(requested_signal)
            self.process.send_signal(requested_signal)

        def terminate(self) -> None:
            self.terminated = True
            self.process.terminate()

        def kill(self) -> None:
            self.killed = True
            self.process.kill()

    def launch(command: list[str], **kwargs) -> InterruptingPopen:
        assert kwargs == {}
        process = InterruptingPopen(command)
        launched.append(process)
        return process

    monkeypatch.setattr(run_script.subprocess, "Popen", launch)

    assert run_script.main(["gateway.py", str(marker), str(ready)]) == 130
    assert marker.read_text(encoding="utf-8") == "cleaned"
    assert launched[0].forwarded_signals == []
    assert launched[0].terminated is False
    assert launched[0].killed is False


def test_run_main_escalates_and_reaps_child_that_ignores_interrupt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv")
    run_script.VENV_DIR.mkdir(parents=True)
    monkeypatch.setattr(run_script, "bootstrap_if_needed", lambda: None)
    events: list[tuple[str, float | int | None]] = []
    synthetic_killed_exit_code = -1

    class StuckPopen:
        def __init__(self) -> None:
            self.initial_wait = True
            self.killed = False

        def wait(self, timeout: float | None = None) -> int:
            if self.initial_wait:
                self.initial_wait = False
                raise KeyboardInterrupt
            events.append(("wait", timeout))
            if self.killed:
                return synthetic_killed_exit_code
            raise subprocess.TimeoutExpired(cmd=["gateway.py"], timeout=timeout)

        def poll(self) -> int | None:
            return synthetic_killed_exit_code if self.killed else None

        def send_signal(self, requested_signal: int) -> None:
            events.append(("signal", requested_signal))
            raise OSError("synthetic platform SIGINT rejection")

        def terminate(self) -> None:
            events.append(("terminate", None))

        def kill(self) -> None:
            events.append(("kill", None))
            self.killed = True

    process = StuckPopen()
    monkeypatch.setattr(run_script.subprocess, "Popen", lambda *args, **kwargs: process)

    assert run_script.main(["gateway.py", "wait-topic", "ak.test", "--no-timeout"]) == 130
    assert [event[0] for event in events] == [
        "wait",
        "signal",
        "wait",
        "terminate",
        "wait",
        "kill",
    ]
    assert events[0][1] == pytest.approx(
        run_script.INTERRUPTED_CHILD_CLEANUP_GRACE_SECONDS,
        abs=0.01,
    )
    assert events[1] == ("signal", signal.SIGINT)
    assert events[2][1] == pytest.approx(
        run_script.INTERRUPTED_CHILD_SIGNAL_GRACE_SECONDS,
        abs=0.01,
    )
    assert events[3] == ("terminate", None)
    assert events[4][1] == pytest.approx(
        run_script.INTERRUPTED_CHILD_TERMINATE_GRACE_SECONDS,
        abs=0.01,
    )
    assert events[5] == ("kill", None)


@pytest.mark.parametrize(
    "runner_selector",
    (
        ("--version", "2022.1"),
        ("--version=2022.1",),
        ("--wwise-version", "2022.1"),
        ("--wwise-version=2022.1",),
    ),
)
def test_run_main_normalizes_closed_version_selector_before_gateway_target(
    runner_selector: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv")
    run_script.VENV_DIR.mkdir(parents=True)
    monkeypatch.setattr(run_script, "bootstrap_if_needed", lambda: None)
    calls: list[list[str]] = []

    def fake_popen(cmd, **kwargs):
        del kwargs
        calls.append([str(part) for part in cmd])
        return CompletedPopen()

    monkeypatch.setattr(run_script.subprocess, "Popen", fake_popen)

    assert run_script.main(
        [*runner_selector, "gateway.py", "operation-schema", "object.copy"]
    ) == 0
    assert calls == [
        [
            str(run_script.venv_python()),
            str(SKILL_ROOT / "scripts" / "gateway.py"),
            "--version",
            "2022.1",
            "operation-schema",
            "object.copy",
        ]
    ]


@pytest.mark.parametrize(
    "arguments",
    (
        ("--version", "2022.1", "setup_environment.py", "--check"),
        ("--version", "2022.1", "scripts/gateway.py", "status"),
        ("--version", "2022.1", "../gateway.py", "status"),
        ("--version", "2022.1", "gateway.py", "--version", "2022.1", "status"),
        ("--version", "2022.1", "gateway.py", "--wwise-version=2022.1", "status"),
        ("--version", "2022.1", "--wwise-version", "2022.1", "gateway.py", "status"),
        ("--version", "2030.1", "gateway.py", "status"),
        ("--ver", "2022.1", "gateway.py", "status"),
        ("--version",),
    ),
)
def test_run_main_rejects_unclosed_runner_version_selector_forms(
    arguments: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        run_script.subprocess,
        "Popen",
        lambda *args, **kwargs: pytest.fail("rejected runner form must not execute"),
    )

    with pytest.raises(SystemExit):
        run_script.main(list(arguments))


def test_run_main_does_not_confuse_config_set_field_with_global_selector(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv")
    run_script.VENV_DIR.mkdir(parents=True)
    monkeypatch.setattr(run_script, "bootstrap_if_needed", lambda: None)
    calls: list[list[str]] = []

    def fake_popen(cmd, **kwargs):
        del kwargs
        calls.append([str(part) for part in cmd])
        return CompletedPopen()

    monkeypatch.setattr(run_script.subprocess, "Popen", fake_popen)

    assert run_script.main(
        [
            "--version",
            "2022.1",
            "gateway.py",
            "config-set",
            "--wwise-version",
            "2023.1",
        ]
    ) == 0
    assert calls[0][2:] == [
        "--version",
        "2022.1",
        "config-set",
        "--wwise-version",
        "2023.1",
    ]


def test_run_bootstrap_if_needed_invokes_setup_when_venv_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv")
    invoked: list[list[str]] = []
    observed_options: dict[str, object] = {}

    def fake_run(cmd, **options):
        invoked.append([str(part) for part in cmd])
        observed_options.update(options)
        _write_executable_test_python(run_script.VENV_DIR)
        script_config.write_environment_ready_marker(
            run_script.VENV_DIR,
            run_script.SKILL_DIR,
        )

        class Result:
            returncode = 0

        return Result()

    monkeypatch.setattr(run_script.subprocess, "run", fake_run)
    run_script.bootstrap_if_needed()
    assert invoked and invoked[0][0] == str(run_script.sys.executable)
    assert observed_options == {
        "check": True,
        "stdout": run_script.sys.stderr,
    }


def test_run_bootstrap_repairs_existing_venv_without_ready_marker(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv")
    run_script.VENV_DIR.mkdir()
    invoked: list[list[str]] = []

    def fake_run(command, **options):
        del options
        invoked.append([str(part) for part in command])
        _write_executable_test_python(run_script.VENV_DIR)
        script_config.write_environment_ready_marker(
            run_script.VENV_DIR,
            run_script.SKILL_DIR,
        )

        class Result:
            returncode = 0

        return Result()

    monkeypatch.setattr(run_script.subprocess, "run", fake_run)

    run_script.bootstrap_if_needed()

    assert invoked and invoked[0][0] == str(run_script.sys.executable)


@pytest.mark.parametrize("setup_state", ("missing", "symlink"))
def test_run_bootstrap_rejects_untrusted_setup_target_without_execution(
    setup_state: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    skill_root = tmp_path / "skill"
    scripts_root = skill_root / "scripts"
    scripts_root.mkdir(parents=True)
    (scripts_root / "gateway.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    if setup_state == "symlink":
        outside = tmp_path / "outside_setup.py"
        outside.write_text("raise SystemExit(0)\n", encoding="utf-8")
        create_symlink_or_skip(scripts_root / "setup_environment.py", outside)
    monkeypatch.setattr(run_script, "SKILL_DIR", skill_root)
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv-missing")
    monkeypatch.setattr(
        run_script.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("untrusted bootstrap target must not execute"),
    )

    with pytest.raises(run_script.PackagedScriptError):
        run_script.bootstrap_if_needed()
    with pytest.raises(SystemExit):
        run_script.main(["gateway.py"])


def test_run_main_unknown_script_exits(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv")
    run_script.VENV_DIR.mkdir(parents=True)
    with pytest.raises(SystemExit):
        run_script.main(["does-not-exist.py"])


def test_run_main_rejects_existing_script_outside_packaged_allowlist(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    skill_root = tmp_path / "skill"
    scripts_root = skill_root / "scripts"
    scripts_root.mkdir(parents=True)
    (scripts_root / "temporary_helper.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    monkeypatch.setattr(run_script, "SKILL_DIR", skill_root)
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv")
    run_script.VENV_DIR.mkdir(parents=True)

    with pytest.raises(SystemExit):
        run_script.main(["temporary_helper.py"])


@pytest.mark.parametrize(
    "script_name",
    (
        "../outside.py",
        "scripts/../outside.py",
        "scripts/nested/tool.py",
        r"..\outside.py",
        "/tmp/outside.py",
        "/tmp/gateway.py",
    ),
)
def test_run_main_rejects_script_path_traversal(
    script_name: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv")
    run_script.VENV_DIR.mkdir(parents=True)

    with pytest.raises(SystemExit):
        run_script.main([script_name])


def test_run_main_rejects_symlinked_packaged_script(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    skill_root = tmp_path / "skill"
    scripts_root = skill_root / "scripts"
    scripts_root.mkdir(parents=True)
    outside = tmp_path / "outside.py"
    outside.write_text("raise SystemExit(0)\n", encoding="utf-8")
    create_symlink_or_skip(scripts_root / "gateway.py", outside)
    monkeypatch.setattr(run_script, "SKILL_DIR", skill_root)
    monkeypatch.setattr(run_script, "VENV_DIR", tmp_path / ".venv")
    run_script.VENV_DIR.mkdir(parents=True)

    with pytest.raises(SystemExit):
        run_script.main(["gateway.py"])


def test_packaged_script_resolver_rejects_symlinked_scripts_directory(tmp_path: Path) -> None:
    skill_root = tmp_path / "skill"
    skill_root.mkdir()
    outside_scripts = tmp_path / "outside-scripts"
    outside_scripts.mkdir()
    (outside_scripts / "gateway.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    create_symlink_or_skip(
        skill_root / "scripts",
        outside_scripts,
        target_is_directory=True,
    )

    with pytest.raises(script_config.PackagedScriptError, match="outside the Skill root"):
        script_config.resolve_packaged_script(skill_root, "gateway.py")


def test_setup_environment_ensure_creates_venv_and_installs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(setup_script, "VENV_DIR", tmp_path / ".venv")
    monkeypatch.setattr(setup_script, "SKILL_DIR", SKILL_ROOT)

    created: list[Path] = []

    def fake_venv_create(path, with_pip=True):
        created.append(Path(path))
        _write_executable_test_python(Path(path))

    installs: list[list[str]] = []

    def fake_run(cmd, check=True, capture_output=False, text=False):
        installs.append([str(part) for part in cmd])

        class Result:
            returncode = 0

        return Result()

    monkeypatch.setattr(setup_script.venv, "create", fake_venv_create)
    monkeypatch.setattr(setup_script.subprocess, "run", fake_run)

    env = setup_script.SkillEnvironment()
    assert env.ensure() is True
    assert created and created[0] == tmp_path / ".venv"
    assert installs and "install" in installs[0]
    assert (tmp_path / ".venv" / ".waapi-skill-ready-v1").is_file()


def test_setup_environment_ensure_without_requirements_skips_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    skill_root = tmp_path / "skill"
    skill_root.mkdir()
    monkeypatch.setattr(setup_script, "SKILL_DIR", skill_root)
    monkeypatch.setattr(setup_script, "VENV_DIR", skill_root / ".venv")

    def fake_venv_create(path, with_pip=True):
        _write_executable_test_python(Path(path))

    monkeypatch.setattr(setup_script.venv, "create", fake_venv_create)
    monkeypatch.setattr(setup_script.subprocess, "run", lambda *args, **kwargs: pytest.fail("install should be skipped"))

    env = setup_script.SkillEnvironment(skill_dir=skill_root)
    assert env.ensure() is True


def test_setup_environment_run_executes_allowlisted_script(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(setup_script, "VENV_DIR", tmp_path / ".venv")
    env = setup_script.SkillEnvironment()
    monkeypatch.setattr(setup_script.SkillEnvironment, "ensure", lambda self: True)

    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append([str(part) for part in cmd])

        class Result:
            returncode = 0

        return Result()

    monkeypatch.setattr(setup_script.subprocess, "run", fake_run)
    assert env.run("setup_environment.py", ["--check"]) == 0
    assert calls and calls[0][1].endswith("setup_environment.py")


def test_setup_environment_run_missing_script_returns_one(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(setup_script, "VENV_DIR", tmp_path / ".venv")
    env = setup_script.SkillEnvironment()
    assert env.run("missing.py", []) == 1


def test_setup_environment_run_rejects_absolute_and_existing_temporary_scripts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    skill_root = tmp_path / "skill"
    scripts_root = skill_root / "scripts"
    scripts_root.mkdir(parents=True)
    helper = scripts_root / "temporary_helper.py"
    helper.write_text("raise SystemExit(0)\n", encoding="utf-8")
    outside = tmp_path / "gateway.py"
    outside.write_text("raise SystemExit(0)\n", encoding="utf-8")
    monkeypatch.setattr(setup_script, "VENV_DIR", tmp_path / ".venv")
    monkeypatch.setattr(
        setup_script.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("rejected setup --run target must not execute"),
    )
    env = setup_script.SkillEnvironment(skill_dir=skill_root)

    assert env.run("temporary_helper.py", []) == 1
    assert env.run(str(outside), []) == 1


def test_setup_environment_run_rejects_symlinked_allowlisted_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    skill_root = tmp_path / "skill"
    scripts_root = skill_root / "scripts"
    scripts_root.mkdir(parents=True)
    outside = tmp_path / "outside.py"
    outside.write_text("raise SystemExit(0)\n", encoding="utf-8")
    create_symlink_or_skip(scripts_root / "gateway.py", outside)
    monkeypatch.setattr(setup_script, "VENV_DIR", tmp_path / ".venv")
    env = setup_script.SkillEnvironment(skill_dir=skill_root)

    assert env.run("gateway.py", []) == 1


def test_setup_environment_main_check_branch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(setup_script, "VENV_DIR", tmp_path / ".venv")
    python = _write_executable_test_python(setup_script.VENV_DIR)
    script_config.write_environment_ready_marker(
        setup_script.VENV_DIR,
        setup_script.SKILL_DIR,
    )
    assert setup_script.main(["--check"]) == 0
    python.write_bytes(b"")
    assert setup_script.main(["--check"]) == 1
    python.write_bytes(b"python")
    cfg = setup_script.VENV_DIR / "pyvenv.cfg"
    cfg.write_text("home = relative\n", encoding="utf-8")
    assert setup_script.main(["--check"]) == 1
    outside = tmp_path / "outside.cfg"
    outside.write_text(f"home = {tmp_path}\n", encoding="utf-8")
    cfg.unlink()
    create_symlink_or_skip(cfg, outside)
    assert setup_script.main(["--check"]) == 1
    assert setup_script.main([]) == 1
    assert outside.read_text(encoding="utf-8") == f"home = {tmp_path}\n"


def test_setup_environment_check_rejects_partial_existing_venv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(setup_script, "VENV_DIR", tmp_path / ".venv")
    setup_script.VENV_DIR.mkdir(parents=True)

    assert setup_script.main(["--check"]) == 1


def test_setup_environment_check_rejects_dangling_interpreter_with_current_marker(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    venv_root = tmp_path / ".venv"
    python = _test_venv_python(venv_root)
    python.parent.mkdir(parents=True)
    create_symlink_or_skip(python, tmp_path / "missing-python")
    monkeypatch.setattr(setup_script, "VENV_DIR", venv_root)
    script_config.write_environment_ready_marker(venv_root, SKILL_ROOT)

    assert setup_script.main(["--check"]) == 1
    assert python.is_symlink()
    python.unlink()
    assert setup_script.main(["--check"]) == 1


@pytest.mark.parametrize(
    "scenario",
    (
        "healthy",
        "recovered",
        pytest.param(
            "failed",
            marks=pytest.mark.skipif(os.name == "nt", reason="POSIX execute bits"),
        ),
    ),
)
def test_launcher_checks_and_repairs_skill_interpreter(
    scenario: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    skill_root = tmp_path / "skill"
    scripts_root = skill_root / "scripts"
    scripts_root.mkdir(parents=True)
    gateway = scripts_root / "gateway.py"
    setup = scripts_root / "setup_environment.py"
    gateway.touch()
    setup.touch()
    requirements = skill_root / "requirements.txt"
    requirements.write_text("waapi-client==0.8.1\n", encoding="utf-8")
    config_path = tmp_path / "config.json"
    config_path.write_text("saved config", encoding="utf-8")
    monkeypatch.setenv("WAAPI_SKILL_CONFIG_PATH", str(config_path))
    venv_root = skill_root / ".venv"
    for script in (run_script, setup_script):
        monkeypatch.setattr(script, "SKILL_DIR", skill_root)
        monkeypatch.setattr(script, "VENV_DIR", venv_root)

    python = _test_venv_python(venv_root)
    python.parent.mkdir(parents=True)
    external_python = tmp_path / "external-python"
    cfg = venv_root / "pyvenv.cfg"
    cfg.write_text(f"home = {Path(sys.executable).parent}\n", encoding="utf-8")
    if scenario == "healthy":
        if os.name == "nt":
            _write_executable_test_python(venv_root)
        else:
            create_symlink_or_skip(python, Path(sys.executable))
    elif scenario == "recovered":
        create_symlink_or_skip(python, tmp_path / "missing-python")
    else:
        external_python.write_text("non-executable interpreter", encoding="utf-8")
        external_python.chmod(0o644)
        create_symlink_or_skip(python, external_python)
    marker = script_config.write_environment_ready_marker(venv_root, skill_root)
    evidence = venv_root / "existing-evidence"
    evidence.write_text("retained evidence", encoding="utf-8")

    def fake_create(path, *, with_pip, **options):
        assert scenario != "healthy"
        assert path == venv_root
        assert with_pip and not options.get("clear")
        assert not python.is_symlink()
        assert not marker.exists()
        _write_executable_test_python(path)

    children: list[list[str]] = []

    def fake_run(command, *, check, stdout=None):
        assert check
        children.append(command)
        if command[0] == sys.executable:
            assert command == [sys.executable, str(setup)]
            assert stdout is sys.stderr
            with redirect_stdout(stdout):
                exit_code = setup_script.main([])
            if exit_code:
                raise subprocess.CalledProcessError(exit_code, command)
        else:
            assert command == [str(python), "-m", "pip", "--require-virtualenv", "install", "-r", str(requirements)]
            assert cfg.is_file()
            assert not marker.exists()
            if scenario == "failed":
                raise subprocess.CalledProcessError(7, command)
        return subprocess.CompletedProcess(command, 0)

    def fake_launch(command):
        children.append(command)
        assert scenario != "failed"
        assert command == [str(python), str(gateway), "config-show"]
        assert marker.exists()
        return CompletedPopen()

    monkeypatch.setattr(setup_script.venv, "create", fake_create)
    monkeypatch.setattr(run_script.subprocess, "run", fake_run)
    monkeypatch.setattr(run_script.subprocess, "Popen", fake_launch)

    assert setup_script.main(["--check"]) == (0 if scenario == "healthy" else 1)
    capsys.readouterr()
    if scenario == "failed":
        with pytest.raises(SystemExit) as error:
            run_script.main(["gateway.py", "config-show"])
        assert error.value.code != 0
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "setup_environment.py" in captured.err
        assert "7" in captured.err
        assert "Traceback" not in captured.err
        assert not marker.exists()
        assert external_python.read_text(encoding="utf-8") == "non-executable interpreter"
        assert external_python.stat().st_mode & 0o111 == 0
        assert len(children) == 2
    else:
        assert run_script.main(["gateway.py", "config-show"]) == 0
        assert capsys.readouterr().out == ""
        assert setup_script.main(["--check"]) == 0
        assert len(children) == (1 if scenario == "healthy" else 3)
        if scenario == "recovered":
            cfg.unlink()
            assert setup_script.main(["--check"]) == 1
            assert run_script.main(["gateway.py", "config-show"]) == 0
            assert setup_script.main(["--check"]) == 0
            assert len(children) == 6
    assert config_path.read_text(encoding="utf-8") == "saved config"
    assert evidence.read_text(encoding="utf-8") == "retained evidence"


def test_setup_environment_parser_exists() -> None:
    parser = setup_script.build_parser()
    assert parser.description == "Prepare the Wwise WAAPI skill environment"


def test_setup_environment_main_run_branch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(setup_script, "VENV_DIR", tmp_path / ".venv")
    setup_script.VENV_DIR.mkdir(parents=True)
    env = setup_script.SkillEnvironment()
    original_class = setup_script.SkillEnvironment
    monkeypatch.setattr(original_class, "run", lambda self, script_name, args: 0)
    monkeypatch.setattr(setup_script, "SkillEnvironment", lambda: env)
    assert setup_script.main(["--run", "setup_environment.py", "argument"]) == 0
