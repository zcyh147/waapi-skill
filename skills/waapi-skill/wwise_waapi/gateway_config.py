"""Selected configuration and runtime state locations for Gateway commands."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Mapping

from .config import ResolvedSkillConfig, load_effective_skill_config
from .gateway_errors import GatewayInputError
from .host_paths import HostPathError, localize_waapi_host_path
from .transactions import STATE_DIRECTORY_ENV, TransactionStore
from .versions import SUPPORTED_WWISE_VERSION_KEYS


SKILL_ROOT = Path(__file__).resolve().parents[1]


def load_gateway_config(env: Mapping[str, str]) -> ResolvedSkillConfig:
    """Resolve the one public external-first config source used by the gateway."""

    try:
        return load_effective_skill_config(SKILL_ROOT, env=env)
    except (OSError, RecursionError, ValueError) as exc:
        raise GatewayInputError(f"Public WAAPI Skill config is invalid: {exc}") from exc


def resolve_operation_schema_version(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> str | None:
    """Return only an explicitly configured request version for a schema envelope.

    Catalog browsing retains its historical 2022.1 default, but a mutation
    request must never acquire a version merely because no version was
    configured.  A missing value therefore produces a non-ready envelope and
    leaves the caller to select a supported version explicitly.
    """

    config = load_gateway_config(env).config
    version = args.version or config.wwise_version
    if version is None:
        return None
    if version not in SUPPORTED_WWISE_VERSION_KEYS:
        raise GatewayInputError(
            f"Unsupported Wwise version {version!r}; supported versions: "
            f"{', '.join(SUPPORTED_WWISE_VERSION_KEYS)}"
        )
    return str(version)


def resolve_catalog_versions(args: argparse.Namespace, *, env: Mapping[str, str]) -> tuple[str, ...]:
    if bool(getattr(args, "all_versions", False)):
        return tuple(SUPPORTED_WWISE_VERSION_KEYS)
    config = load_gateway_config(env).config
    version = args.version or config.wwise_version or "2022.1"
    if version not in SUPPORTED_WWISE_VERSION_KEYS:
        raise GatewayInputError(
            f"Unsupported Wwise version {version!r}; supported versions: {', '.join(SUPPORTED_WWISE_VERSION_KEYS)}"
        )
    return (str(version),)


def selected_connection_binding(env: Mapping[str, str], *, resolution: ResolvedSkillConfig | None = None) -> dict[str, Any]:
    resolution = resolution if resolution is not None else load_gateway_config(env)
    config = resolution.config
    if config.waapi_port is None or config.wwise_version is None:
        raise GatewayInputError(
            "Configure waapi_port and wwise_version with config-set before starting operations."
        )
    return {
        "config_path": str(resolution.external_path),
        "waapi_host": config.waapi_host,
        "waapi_port": config.waapi_port,
        "wwise_version": config.wwise_version,
    }


def resolve_transaction_store(args: argparse.Namespace, *, env: Mapping[str, str]) -> TransactionStore:
    return TransactionStore(resolve_transaction_state_directory(args, env=env))


def resolve_transaction_state_directory(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> Path:
    if args.state_dir is not None:
        configured = args.state_dir
        label = "--state-dir"
    elif STATE_DIRECTORY_ENV in env:
        configured = env[STATE_DIRECTORY_ENV]
        label = f"${STATE_DIRECTORY_ENV}"
    else:
        xdg_state_home = env.get("XDG_STATE_HOME")
        home = env.get("HOME")
        if xdg_state_home:
            configured = str(Path(xdg_state_home) / "waapi-skill")
            label = "$XDG_STATE_HOME/waapi-skill"
        elif home:
            configured = str(Path(home) / ".local" / "state" / "waapi-skill")
            label = "$HOME/.local/state/waapi-skill"
        else:
            raise GatewayInputError(
                "Transaction state directory could not be resolved because neither "
                f"${STATE_DIRECTORY_ENV}, $XDG_STATE_HOME, nor $HOME is available."
            )
    return resolve_external_runtime_directory(
        str(configured),
        label=label,
    )


def resolve_external_runtime_directory(value: str, *, label: str) -> Path:
    """Resolve one explicit runtime directory without ambient-home expansion."""

    if not isinstance(value, str) or not value.strip():
        raise GatewayInputError(f"{label} must be a non-empty absolute path")
    path = Path(value)
    if not path.is_absolute():
        raise GatewayInputError(f"{label} must be an absolute path")
    resolved = path.resolve(strict=False)
    skill_root = SKILL_ROOT.resolve(strict=False)
    try:
        resolved.relative_to(skill_root)
    except ValueError:
        return resolved
    raise GatewayInputError(f"{label} must be outside the Skill checkout: {resolved}")


def require_runtime_directory_outside_project(
    runtime_dir: Path,
    *,
    project: Mapping[str, Any],
) -> None:
    """Reject runtime state inside the live project across native/Wine paths."""

    project_value: str | None = None
    for key in ("filePath", "projectPath", "path"):
        value = project.get(key)
        if isinstance(value, str) and value:
            project_value = value
            break
    if project_value is None:
        raise GatewayInputError(
            "The live project does not expose an absolute filesystem path; "
            "transaction state containment cannot be proven."
        )
    try:
        localized_project = localize_waapi_host_path(project_value)
    except HostPathError as exc:
        raise GatewayInputError(
            "The live project filesystem path cannot be localized safely: "
            f"{project_value}: {exc}"
        ) from exc
    project_root = Path(localized_project).resolve(strict=False).parent
    resolved_runtime = runtime_dir.resolve(strict=False)
    try:
        resolved_runtime.relative_to(project_root)
    except ValueError:
        return
    raise GatewayInputError(
        "Transaction state directory must be outside the live Wwise project: "
        f"{resolved_runtime}"
    )
