#!/usr/bin/env python3
"""Create and prepare the skill-local virtual environment."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import sysconfig
import venv
from dataclasses import dataclass, field
from pathlib import Path

try:  # pragma: no cover - import path differs between CLI and tests
    from config import (
        ENVIRONMENT_READY_MARKER_NAME,
        ENVIRONMENT_SETUP_RETRY,
        PackagedScriptError,
        SKILL_DIR,
        VENV_DIR,
        environment_is_ready,
        environment_python,
        environment_interpreter_is_usable,
        resolve_packaged_script,
        write_environment_ready_marker,
    )
except ImportError:  # pragma: no cover
    from .config import (
        ENVIRONMENT_READY_MARKER_NAME,
        ENVIRONMENT_SETUP_RETRY,
        PackagedScriptError,
        SKILL_DIR,
        VENV_DIR,
        environment_is_ready,
        environment_python,
        environment_interpreter_is_usable,
        resolve_packaged_script,
        write_environment_ready_marker,
    )


@dataclass(slots=True)
class SkillEnvironment:
    """Manage the local venv used by the Wwise WAAPI skill."""

    skill_dir: Path = field(default_factory=lambda: SKILL_DIR)

    @property
    def venv_dir(self) -> Path:
        return VENV_DIR

    @property
    def requirements_file(self) -> Path:
        return self.skill_dir / "requirements.txt"

    @property
    def python_executable(self) -> Path:
        return environment_python(self.venv_dir)

    def _check_write_locations(self) -> None:
        root = self.venv_dir
        config = root / "pyvenv.cfg"
        if config.exists() and (not config.is_file() or config.stat().st_nlink != 1):
            raise ValueError(f"Expected a plain Skill-local configuration file: {config}")
        venv_vars = {"base": str(root), "platbase": str(root)}
        for path in (
            root,
            self.python_executable.parent,
            root / "pyvenv.cfg",
            Path(sysconfig.get_path("purelib", "venv", venv_vars)),
            Path(sysconfig.get_path("platlib", "venv", venv_vars)),
        ):
            if path.resolve() != path:
                raise ValueError(f"Skill-local environment setup path is redirected: {path}")

    def _repair_interpreter(self, python: Path) -> None:
        if not self.venv_dir.exists():
            venv.create(self.venv_dir, with_pip=True)
            return

        # venv may copy over its interpreter paths. Detach those links first
        # so the repair never writes into their targets.
        base_name = Path(sys._base_executable or sys.executable).name
        names = {python.name, base_name}
        if os.name == "nt":
            names.update(("python_d.exe", "pythonw.exe", "pythonw_d.exe"))
        else:
            names.update(("python3", f"python3.{sys.version_info.minor}"))
        for name in names:
            path = python.with_name(name)
            if path.is_symlink() or path.is_file():
                path.unlink(missing_ok=True)
        venv.create(self.venv_dir, with_pip=True, upgrade=True)

    def ensure(self) -> bool:
        """Create or repair the venv and install dependencies when needed."""

        if self.is_ready():
            return True

        self._check_write_locations()
        (self.venv_dir / ENVIRONMENT_READY_MARKER_NAME).unlink(missing_ok=True)
        python = self.python_executable
        if not environment_interpreter_is_usable(self.venv_dir):
            self._repair_interpreter(python)
            if not environment_interpreter_is_usable(self.venv_dir):
                raise ValueError(f"Setup did not create a usable interpreter at {python}")

        if self.requirements_file.exists():
            subprocess.run(
                [str(python), "-m", "pip", "--require-virtualenv", "install", "-r", str(self.requirements_file)],
                check=True,
            )
        write_environment_ready_marker(self.venv_dir, self.skill_dir)
        return True

    def is_ready(self) -> bool:
        return environment_is_ready(self.venv_dir, self.skill_dir)

    def run(self, script_name: str, args: list[str]) -> int:
        try:
            script_path = resolve_packaged_script(self.skill_dir, script_name)
        except PackagedScriptError as exc:
            print(f"Script rejected: {exc}")
            return 1

        self.ensure()
        result = subprocess.run([str(self.python_executable), str(script_path), *args])
        return result.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Prepare the Wwise WAAPI skill environment")
    parser.add_argument("--check", action="store_true", help="Check whether the Skill venv is ready")
    parser.add_argument("--run", help="Run a script through the skill venv")
    parser.add_argument("args", nargs="*", help="Arguments passed through to the script")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    env = SkillEnvironment()

    if args.check:
        print(env.venv_dir)
        return 0 if env.is_ready() else 1

    try:
        if args.run:
            return env.run(args.run, args.args)
        env.ensure()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(
            f"Skill-local environment setup failed ({exc}). {ENVIRONMENT_SETUP_RETRY}",
            file=sys.stderr,
        )
        return 1

    print(env.venv_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
