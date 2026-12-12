"""Final scope check for the developer launcher's explicit Non-live nodes."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ci.test_readiness import NODE_HINT


LIMIT = 10


def pytest_collection_finish(session):
    # Check pytest's final collection after marker and keyword deselection.
    if session.testsfailed:
        return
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
    if collecting:
        if any(not any(n == s or n.startswith(s + "[") for n in selected) for s in selectors):
            raise pytest.UsageError(f"Batch selector matched no Non-live tests. {NODE_HINT}")
        Path(destination).write_text(json.dumps(sorted(selected)), encoding="utf-8")
    elif scope := os.getenv("WAAPI_TEST_BATCH_SCOPE"):
        if not selected <= set(json.loads(scope)):
            raise pytest.UsageError("Batch selection changed since collection")
