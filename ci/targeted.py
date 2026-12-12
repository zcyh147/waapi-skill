"""Final scope check for the developer launcher's explicit Non-live nodes."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from ci.budget import CASE_LIMIT as LIMIT
from ci.test_readiness import NODE_HINT


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_protocol(item):
    if time.monotonic() >= item.config.waapi_deadline:
        pytest.exit("Test budget reached before " + item.nodeid, returncode=124)


def pytest_sessionfinish(session, exitstatus):
    # A one-off targeted run has no persistent batch result. Also reject skips
    # and incomplete phases here so a zero child exit cannot imply verification.
    if not exitstatus and not session.config.option.collectonly and session.config.waapi_one_off:
        expected = dict.fromkeys(("setup", "call", "teardown"), "passed")
        for item in session.items:
            if getattr(item, "_waapi_phase_reports", {}) != expected:
                print(f"Unverified: {item.nodeid}")
                session.exitstatus = pytest.ExitCode.INTERRUPTED


def pytest_collection_finish(session):
    session.config.waapi_deadline = float(os.environ.pop("WAAPI_TEST_BUDGET_DEADLINE", "inf"))
    session.config.waapi_one_off = not os.environ.get("WAAPI_TEST_BATCH_RESULT")
    if not os.environ.get("WAAPI_TEST_BATCH_CONTEXT"):
        # Standalone reports have been bound in pytest_configure.
        os.environ.pop("WAAPI_TEST_BATCH_RESULT", None)
    # Check pytest's final collection after marker and keyword deselection.
    if session.testsfailed:
        return
    try:
        _validate_selection(session)
    except pytest.UsageError:
        # Only our own pre-setup refusal can certify a batch as unstarted.
        session.config.waapi_selection_refused = True
        raise


def _validate_selection(session):
    if not session.items:
        raise pytest.UsageError(f"No Non-live tests matched. {NODE_HINT}")
    selectors = set()
    for argument in session.config.args:
        path, _, locator = argument.partition("::")
        selectors.add(Path(path).resolve().relative_to(session.config.rootpath).as_posix() + "::" + locator)
    for item in session.items:
        if not isinstance(item, pytest.Function) or (
            item.nodeid not in selectors and item.nodeid.partition("[")[0] not in selectors
        ):
            raise pytest.UsageError(f"Unexpected test outside the targeted selection. {NODE_HINT}")
    destination = os.getenv("WAAPI_TEST_BATCH_COLLECT")
    collecting = session.config.option.collectonly
    if collecting and not destination:
        return
    selected = {item.nodeid for item in session.items}
    count = len(selected) if collecting else len(session.items)
    if count > LIMIT:
        raise pytest.UsageError(
            f"Selected {count} cases, targeted limit is {LIMIT}. {NODE_HINT}"
        )
    total = len(selected.union(json.loads(os.environ.pop("WAAPI_TEST_BUDGET_PRIOR", "[]"))))
    if total > LIMIT:
        raise pytest.UsageError(f"Work item would select {total} cases, targeted limit is {LIMIT}.")
    if session.config.waapi_one_off and not collecting:
        print(f"Ad hoc selection: cases={count}/{LIMIT}")
    if collecting or os.getenv("WAAPI_TEST_BATCH_CONTEXT"):
        def matches(node):
            return node in selectors or node.partition("[")[0] in selectors

        if not selectors <= selected.union(n.partition("[")[0] for n in selected):
            raise pytest.UsageError(f"Batch selector matched no Non-live tests. {NODE_HINT}")
        if collecting:
            Path(destination).write_text(json.dumps(sorted(selected)), encoding="utf-8")
        elif (scope := os.getenv("WAAPI_TEST_BATCH_SCOPE")) and selected != {
            node for node in json.loads(scope) if matches(node)
        }:
            raise pytest.UsageError("Batch selection changed since collection")
