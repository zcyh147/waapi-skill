"""Shared prerequisites and isolated Console sessions for reflection and native WAQL."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from tests.destructive.support.live_environment import (
    ENV_WWISE_CONSOLE,
    ENV_WWISE_LIVE,
    ENV_WWISE_SAMPLE_PROJECT_PATH,
    ENV_WWISE_VERSION,
    LiveEnvironmentContract,
    LiveEnvironmentError,
    require_live_environment,
)
from tests.destructive.support.sandbox_fixture import (
    LiveSandboxLock,
    cleanup_sandbox,
    hash_project,
    launch_sandboxed_wwise,
    prepare_sample_project_sandbox,
    resolve_safe_sandbox_root,
    shutdown_sandboxed_wwise,
)
from tests.support.active_gate_failures import skip_or_fail_strict_real
from wwise_waapi.headless import LifecycleTimeouts, default_waapi_client_factory


def require_read_only_environment(
    version: str,
    console: Path,
    project: Path,
    *,
    gate: str,
    on_blocked: Callable[[str], None] = skip_or_fail_strict_real,
) -> LiveEnvironmentContract:
    try:
        if os.getenv(ENV_WWISE_LIVE) != "1":
            raise LiveEnvironmentError(f"{ENV_WWISE_LIVE}=1 is required for {version} {gate}")
        if os.getenv(ENV_WWISE_VERSION) != version:
            raise LiveEnvironmentError(f"{ENV_WWISE_VERSION}={version} is required for {version} {gate}")
        contract = require_live_environment()
        if contract.console_path != console:
            raise LiveEnvironmentError(
                f"{ENV_WWISE_CONSOLE} must be the exact {version} WwiseConsole path "
                f"{console}; got {contract.console_path}"
            )
        if contract.sample_project_source != project:
            raise LiveEnvironmentError(
                f"{ENV_WWISE_SAMPLE_PROJECT_PATH} must be the exact {version} SampleProject path "
                f"{project}; got {contract.sample_project_source}"
            )
    except LiveEnvironmentError as exc:
        on_blocked(str(exc))
        raise

    assert contract.version == version
    assert console.exists()
    assert project.exists()
    assert project.suffix == ".wproj"
    return contract


@contextmanager
def read_only_sandbox(
    contract: LiveEnvironmentContract, root: Path, *, timeouts: LifecycleTimeouts | None = None,
) -> Iterator[tuple[Any, Path]]:
    """One copy and one launch per entry. Never share the client with another test."""
    env = dict(os.environ)
    root = resolve_safe_sandbox_root(env, sandbox_root=root)
    with LiveSandboxLock(root):
        sandbox = prepare_sample_project_sandbox(env, sandbox_root=root, hash_strategy="bounded")
        failed = True
        try:
            assert sandbox.source_project == contract.sample_project_source
            lifecycle = launch_sandboxed_wwise(sandbox, env, timeouts=timeouts)
            try:
                assert str(sandbox.sandbox_project) in lifecycle.command
                assert str(sandbox.source_project) not in lifecycle.command
                client = default_waapi_client_factory(lifecycle.waapi_url)
                try:
                    yield client, sandbox.sandbox_project
                finally:
                    client.disconnect()
            finally:
                shutdown_sandboxed_wwise(lifecycle, sandbox)
                assert lifecycle.process is None or lifecycle.process.poll() is not None
            failed = False
        finally:
            cleanup_sandbox(sandbox, failed=failed)
            assert sandbox.source_project.stat().st_mtime == sandbox.metadata.source_mtime_before
            assert hash_project(sandbox.source_root, preferred_strategy="bounded").digest == sandbox.metadata.source_hash.digest
        assert not sandbox.sandbox_path.exists()
