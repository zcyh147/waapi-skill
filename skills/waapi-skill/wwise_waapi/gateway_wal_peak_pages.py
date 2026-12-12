"""Bind WAL and peak pages to their retained observations and live project."""

from __future__ import annotations

from . import gateway_copy
from .canonical import canonical_sha256
from .gateway_config import (
    require_runtime_directory_outside_project,
    resolve_transaction_state_directory,
)


def _wal_peak_observation_store(args, *, env, project):
    from wwise_waapi.wal_peak_observations import WalPeakObservationStore

    state_dir = resolve_transaction_state_directory(args, env=env)
    if project is not None:
        require_runtime_directory_outside_project(state_dir, project=project)
    return WalPeakObservationStore(state_dir)


def _wal_peak_next_command(args, *, kind, observed_at, page_argv,
                           record=None, seal=None, retain=None):
    from wwise_waapi.wal_peak_observations import native_page_token

    prefix = ["--state-dir", args.state_dir] if args.state_dir is not None else []

    def next_command(offset):
        nonlocal record, seal
        if record is None:
            store, plan, context = retain()
            handle = store.issue(plan=plan, context=context, issued=observed_at)
            record = {"contract": store.CONTRACT, "handle": handle, "plan": plan,
                "context": context, "expires_at": observed_at + 900}
            seal = canonical_sha256(record)
        return gateway_copy.transaction_next_command(args.command, [*prefix, *page_argv(
            native_page_token(kind, observed_at, offset, record["handle"], seal))])

    return next_command
