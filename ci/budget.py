"""One rolling allowance for a targeted work item, shared by linked worktrees."""
from __future__ import annotations

import json
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from ci.test_batch import checked_result, read_json


CASE_LIMIT = 10
ITEM_SECONDS = 300
REVIEW_SECONDS = 1800


@contextmanager
def allowance(driver):
    if driver.work is None:
        print("Ad hoc test budget only. Set WAAPI_TEST_WORK=initiative/work-name "
              "to accumulate across launches.", flush=True)
        item = driver.batch_allowance or {"seconds": 0, "nodes": []}
        yield item, item["seconds"]
        return
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}/[a-z0-9][a-z0-9-]{0,63}", driver.work):
        raise ValueError("Expected WAAPI_TEST_WORK=initiative/work-name")
    initiative, key = driver.work.split("/")
    common = subprocess.check_output(
        ["git", "rev-parse", "--git-common-dir"], cwd=driver.repo_root, text=True
    ).strip()
    path = driver.repo_root / common / f"waapi-budget-{initiative}.json"
    # The pending file is also an exclusive reservation. A crash or failed
    # write leaves it in place for review instead of restoring spent time.
    pending = path.with_suffix(".pending")
    with pending.open("x", encoding="utf-8") as stream:
        items = read_json(path) if path.exists() else {}
        if not isinstance(items, dict):
            raise ValueError("Invalid test budget checkpoint")
        item = items.setdefault(key, {"seconds": 0, "nodes": []})
        for row in items.values():
            if (not math.isfinite(row["seconds"]) or row["seconds"] < 0
                    or not isinstance(row["nodes"], list) or len(row["nodes"]) > CASE_LIMIT
                    or not all(isinstance(n, str) for n in row["nodes"])):
                raise ValueError("Invalid test budget checkpoint")
        yield item, sum(row["seconds"] for row in items.values())
        json.dump(items, stream, sort_keys=True)
    pending.replace(path)


def bounded_child(command, *, cwd, env, timeout):
    """Allow pytest to finalize fixtures and phase reports before a hard stop."""
    with subprocess.Popen(command, cwd=cwd, env=env, start_new_session=os.name != "nt",
                          creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0) as child:
        try:
            return child.wait(timeout=timeout)
        except (KeyboardInterrupt, subprocess.TimeoutExpired):
            try:
                if os.name == "nt":
                    child.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    os.killpg(child.pid, signal.SIGINT)
                child.wait(timeout=5)
            except (OSError, KeyboardInterrupt, subprocess.TimeoutExpired):
                child.kill()
                print("Forced stop. Verify child cleanup before retrying.", file=sys.stderr)
            finally:
                if os.name != "nt":
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    else:
                        print("Forced process group stop. Verify cleanup before retrying.", file=sys.stderr)
                child.wait()
            raise


def record_scope(item, env, code):
    """Reuse the finalizer's expanded selection and its partial phase results."""
    if code == 4:
        # UsageError in collection_finish can follow a provisional BatchResult.
        return code
    if path := env.get("WAAPI_TEST_BATCH_COLLECT"):
        nodes = read_json(path) if code == 0 else []
    elif path := env.get("WAAPI_TEST_BATCH_RESULT"):
        if code in (0, 1):
            result = checked_result(path, code)
        elif Path(path).exists():
            result = read_json(path)
        else:
            return code
        rows = result["node_outcomes"]
        nodes = [row["nodeid"] for row in rows]
        if code or any(row["outcome"] != "PASS" for row in rows):
            for row in rows[:CASE_LIMIT]:
                print(f"{row['outcome']} {row['nodeid']}")
            if not env.get("WAAPI_TEST_BATCH_CONTEXT"):
                code = code or 2
    else:
        return code
    union = set(item["nodes"]).union(nodes)
    if len(union) <= CASE_LIMIT:
        item["nodes"] = sorted(union)
    elif code in (0, 1):
        raise ValueError("Expanded result exceeded work item budget")
    return code


def run_targeted(driver, command, env):
    driver.budget_blocked = True
    try:
        with allowance(driver) as (item, total), tempfile.TemporaryDirectory() as directory:
            remaining = min(ITEM_SECONDS - item["seconds"], REVIEW_SECONDS - total)
            if remaining <= 0:
                print("Test budget: " + ("initiative review required" if total >= REVIEW_SECONDS
                                         else "item exhausted"), file=sys.stderr)
                return 2
            if driver.work and "--collect-only" not in command and "--co" not in command:
                env.setdefault("WAAPI_TEST_BATCH_RESULT", str(Path(directory) / "result.json"))
            env["WAAPI_TEST_BUDGET_PRIOR"] = json.dumps(item["nodes"])
            start = driver.clock()
            env["WAAPI_TEST_BUDGET_DEADLINE"] = str(start + remaining)
            driver.budget_blocked = False
            try:
                if driver.command_runner is subprocess.run:
                    code = bounded_child(command, cwd=driver.repo_root, env=env, timeout=remaining)
                else:
                    code = driver._run_child(command, env, timeout=remaining)
            except KeyboardInterrupt:
                code = 130
            except subprocess.TimeoutExpired:
                code = 124
            except OSError as exc:
                print(f"Test environment failure: {exc}", file=sys.stderr)
                code = 2
            elapsed = driver.clock() - start
            item["seconds"] += elapsed
            if elapsed > remaining and not code:
                code = 124
            if code not in (0, 1):
                reason = {124: "timeout", 130: "interrupted"}.get(code, "incomplete")
                print(f"{reason}: unfinished selection unverified", file=sys.stderr)
            code = record_scope(item, env, code)
            scope = f"cases={len(item['nodes'])}/{CASE_LIMIT} " if driver.work or driver.batch_allowance else ""
            initiative = f" initiative={total + elapsed:.3f}/{REVIEW_SECONDS}s" if driver.work else ""
            print(f"Test budget {driver.work or 'ad hoc'}: {scope}elapsed={elapsed:.3f}s "
                  f"item={item['seconds']:.3f}/{ITEM_SECONDS}s{initiative}", flush=True)
            return code
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
        print(f"Test budget blocked, review required: {exc}", file=sys.stderr)
        return 2
