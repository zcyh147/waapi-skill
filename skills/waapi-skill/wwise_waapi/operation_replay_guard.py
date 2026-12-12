"""Replay sealed screen capture, Lua and debug requests without live reads."""

from __future__ import annotations

import hashlib
from typing import Any, Mapping

from .canonical import canonical_json_bytes
from .operation_contracts import OperationContractError


REPLAY_GUARD_OPERATIONS = frozenset(
    {
        "lua.executeCliFile",
        "lua.executeCoreFile",
        "lua.executeCoreInline",
        "debug.setAsserts",
        "debug.setAutomationMode",
        "debug.restartWaapiServers",
        "debug.testAssert",
        "debug.testCrash",
        "ui.captureScreen",
    }
)


def guard(operation, prepared, *, parse_request, prepare, assertions) -> None:
    request_payload = prepared.get("request")
    dispatch_payload = prepared.get("dispatch")
    pre_state = prepared.get("pre_state")
    if (
        not isinstance(request_payload, Mapping)
        or not isinstance(dispatch_payload, Mapping)
        or not isinstance(pre_state, Mapping)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            f"{operation} preview lacks request, dispatch, or pre-state evidence.",
        )
    replay_request = parse_request(request_payload)

    def reject_read(
        uri: str,
        args: Mapping[str, Any],
        options: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        raise OperationContractError(
            "INVALID_PREVIEW",
            f"{operation} unexpectedly requested a live read during immutable replay.",
            details={"uri": uri, "args": dict(args), "options": dict(options)},
        )

    replayed = prepare(replay_request, read_call=reject_read).as_dict()
    expected_dispatch = replayed.get("dispatch")
    expected_pre_state = replayed.get("pre_state")
    dispatch_matches = (
        isinstance(expected_dispatch, Mapping)
        and dict(dispatch_payload) == dict(expected_dispatch)
    )
    pre_state_matches = (
        isinstance(expected_pre_state, Mapping)
        and dict(pre_state) == dict(expected_pre_state)
    )
    assertions.extend(
        [
            {
                "name": f"{operation} dispatch still matches the immutable closed request",
                "passed": dispatch_matches,
                "evidence": {
                    "expected_uri": (
                        expected_dispatch.get("uri")
                        if isinstance(expected_dispatch, Mapping)
                        else None
                    ),
                    "actual_uri": dispatch_payload.get("uri"),
                    "expected_sha256": (
                        hashlib.sha256(canonical_json_bytes(expected_dispatch)).hexdigest()
                        if isinstance(expected_dispatch, Mapping)
                        else None
                    ),
                    "actual_sha256": hashlib.sha256(
                        canonical_json_bytes(dispatch_payload)
                    ).hexdigest(),
                },
            },
            {
                "name": f"{operation} sealed source/mode/host-control evidence is unchanged",
                "passed": pre_state_matches,
                "evidence": {
                    "expected_sha256": (
                        hashlib.sha256(canonical_json_bytes(expected_pre_state)).hexdigest()
                        if isinstance(expected_pre_state, Mapping)
                        else None
                    ),
                    "actual_sha256": hashlib.sha256(
                        canonical_json_bytes(pre_state)
                    ).hexdigest(),
                },
            },
        ]
    )
