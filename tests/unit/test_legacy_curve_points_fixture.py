"""The retained 2021.1 Curve packet records a failed, single read."""
import hashlib
import json
from pathlib import Path


def test_legacy_curve_points_original_failure_matches_the_retained_packet():
    fixtures = Path(__file__).parents[1] / "fixtures"
    boundary = fixtures / "resource-evidence/native-boundaries/query-curve-points-native-boundary.original.json"
    observation = json.loads(boundary.read_bytes())["observation"]
    raw = (fixtures / "query-legacy-curve-points/native-rejection-2021.original.json").read_bytes()
    packet = json.loads(raw)

    assert observation["root"] == ".waapi-skill-state/full-coverage/query181-2021-points-r1"
    assert observation["build"] == "2021.1.14.8108"
    assert observation["original_verdict"] == "FAIL"
    assert observation["packet_sha256"] == hashlib.sha256(raw).hexdigest()
    assert observation["packet_bytes"] == len(raw)
    assert observation["value_dispatches"] == 1 and observation["project_mutation_count"] == 0
    assert observation["sandbox"] == "quarantined" and observation["process_cleanup"] == "cleaned"
    assert observation["return"] == ["id", "name", "type", "path", "classId", "owner", "points"]
    assert packet["api"] == "ak.wwise.core.object.get" and packet["version"] == "2021.1"
    assert packet["ok"] is False and packet["result"] is None
    assert observation["native_error_details"] == packet["waapi_error_details"]
    assert packet["waapi_error_details"]["message"] == "Unknown accessor points"
