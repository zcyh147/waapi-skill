from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from wwise_waapi.capabilities import CapabilityCatalog
from wwise_waapi.schema_inventory import (
    DEFINITION_GRAPH_CONTRACT,
    TYPED_REQUEST_SURFACE_CONTRACT,
    SchemaInventoryError,
    build_typed_request_surface,
    load_definition_graph,
    validate_schema_envelope,
    validate_packaged_typed_request_surface,
)
from wwise_waapi.manifest import DeterministicJsonWriter
from wwise_waapi.versions import SUPPORTED_WWISE_VERSION_KEYS
from wwise_waapi.typed_requests import TypedRequestError, request_contract


RESOURCE_ROOT = Path("skills/waapi-skill/resources/manifest")


def test_public_change_schemas_offer_design_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Check offline continuations only, independently of live preparation and effect projection."""
    from argparse import Namespace
    from functools import cache

    from wwise_waapi.gateway_operation_schema import describe_operation_schema
    from wwise_waapi.gateway_request_schema import describe_request_schema
    from wwise_waapi.operation_registry import list_operation_specs

    # Each schema constructs fresh catalogs over the same immutable packaged profiles.
    entries = cache(CapabilityCatalog()._entries_for_profile)
    monkeypatch.setattr(CapabilityCatalog, "_entries_for_profile", staticmethod(entries))
    env = {"WAAPI_SKILL_CONFIG_PATH": str(tmp_path / "config.json")}
    surface = json.loads((RESOURCE_ROOT / "typed-request-surface.json").read_text(encoding="utf-8"))
    named = [(spec.name, v) for spec in list_operation_specs() if spec.name != "waapi.call"
             for v in spec.supported_versions]
    reflected = [
        (row["uri"], row["version"]) for row in surface["lanes"]
        if row["item_type"] == "function" and (policy := row["execution_policy"])["executable"]
        and policy["effect"] != "read" and "request-schema" in policy["gateway_commands"]
    ]
    for command, lanes in (("operation-schema", named), ("request-schema", reflected)):
        assert lanes and len(lanes) == len(set(lanes))
        for name, version in lanes:
            args = Namespace(command=command, version=version, design=True, state_dir=None)
            if command == "operation-schema":
                args.operation = name
                schema = describe_operation_schema(args, env=env)
                continuation = schema["business_adapter"]["start"]["next_command"]
            else:
                args.api = name
                schema = describe_request_schema(args, env=env)
                continuation = schema["continuation"]
            argv = continuation.get("gateway_argv") or continuation["gateway_argv_prefix"]
            assert schema["ok"] and schema["version"] == version
            assert argv[0] in {"draft-start", "typed-call", "typed-zero-call"} and argv[1] == name
            assert "--design" in argv and "--apply" not in argv, (name, version)
        print(f"{command} design entries: {len({name for name, _ in lanes})} names, {len(lanes)} lanes")


def test_packaged_definition_graphs_are_exact_version_resources() -> None:
    expected_builds = {
        "2021.1": "2021.1.14.8108",
        "2022.1": "2022.1.19.8584",
        "2023.1": "2023.1.19.8928",
        "2024.1": "2024.1.13.9056",
        "2025.1": "2025.1.7.9143",
    }

    for version in SUPPORTED_WWISE_VERSION_KEYS:
        graph = load_definition_graph(version, root=RESOURCE_ROOT)

        assert graph.contract == DEFINITION_GRAPH_CONTRACT
        assert graph.version == version
        assert graph.wwise_build == expected_builds[version]
        assert graph.documents
        assert graph.inventory_sha256
        assert "objectArg" in graph.definition_names
        assert "propertyValue" in graph.definition_names


def test_schema_inventory_resources_have_deterministic_bytes() -> None:
    writer = DeterministicJsonWriter()
    paths = [
        RESOURCE_ROOT / version / "definitions.json"
        for version in SUPPORTED_WWISE_VERSION_KEYS
    ]
    paths.append(RESOURCE_ROOT / "typed-request-surface.json")

    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert path.read_text(encoding="utf-8") == writer.dumps(payload)


def test_packaged_surface_includes_all_exact_lanes_and_closed_layout_reads() -> None:
    result = validate_packaged_typed_request_surface(root=RESOURCE_ROOT)

    assert result["contract"] == TYPED_REQUEST_SURFACE_CONTRACT
    assert result["versions"] == list(SUPPORTED_WWISE_VERSION_KEYS)
    assert result["totals"] == {
        "function_lanes": 737,
        "topic_lanes": 160,
        "total_lanes": 897,
        "unique_function_uris": 193,
        "unique_topic_uris": 35,
    }
    assert result["unresolved_references"] == []
    assert result["unknown_schema_keywords"] == []
    assert result["intentionally_blocked_field_occurrences"] == 79
    function_shapes = {
        row["construction_shape"]
        for row in result["lanes"]
        if row["item_type"] == "function"
    }
    assert function_shapes == {"zero", "inline", "draft", "closed_read", "closed_business"}
    assert sum(
        row["construction_shape"] == "zero"
        for row in result["lanes"]
        if row["item_type"] == "function"
    ) == 102
    assert sum(
        row["construction_shape"] == "inline"
        for row in result["lanes"]
        if row["item_type"] == "function"
    ) == 471
    assert sum(
        row["construction_shape"] == "draft"
        for row in result["lanes"]
        if row["item_type"] == "function"
    ) == 116
    assert sum(
        row["execution_policy"]["route"] == "compound_transaction_member"
        for row in result["lanes"]
        if row["item_type"] == "function"
        and row["construction_shape"] == "draft"
    ) == 15
    assert all(
        row["construction_shape"] == "topic"
        for row in result["lanes"]
        if row["item_type"] == "topic"
    )
    blocked = [
        (row["version"], row["uri"], item["pointer"], item["field"])
        for row in result["lanes"]
        for item in row["intentionally_blocked_fields"]
    ]
    assert len(blocked) == 79
    assert (
        "2025.1",
        "ak.wwise.cli.generateSoundbank",
        "/argsSchema",
        "custom-pre-gen-cmd",
    ) in blocked
    assert (
        "2025.1",
        "ak.wwise.core.object.set",
        "/argsSchema/properties/objects/items",
        "pattern:^@[:_a-zA-Z0-9]+$",
    ) in blocked
    assert (
        "2025.1",
        "ak.wwise.core.executeLuaScript",
        "/argsSchema",
        "requires",
    ) in blocked
    soundbank_topic = next(
        row
        for row in result["lanes"]
        if row["version"] == "2025.1"
        and row["uri"] == "ak.wwise.core.soundbank.generated"
        and row["item_type"] == "topic"
    )
    assert soundbank_topic["execution_policy"]["timeout_seconds"] == 120.0
    assert soundbank_topic["execution_policy"]["result_limit_bytes"] == 262144
    assert soundbank_topic["execution_policy"]["gateway_commands"] == [
        "wait-topic",
        "stream-topic",
    ]
    assert soundbank_topic["execution_policy_sha256"]


def test_every_generated_zero_function_lane_has_no_typed_facts() -> None:
    result = validate_packaged_typed_request_surface(root=RESOURCE_ROOT)
    zero_rows = [
        row
        for row in result["lanes"]
        if row["item_type"] == "function"
        and row["construction_shape"] == "zero"
    ]
    assert len(zero_rows) == 102
    for row in zero_rows:
        try:
            catalog = CapabilityCatalog(manifest_root=RESOURCE_ROOT)
            capability = (
                catalog.authoring_ui_describe(row["version"], row["uri"])
                if row["correct_host"] == "wwise-authoring"
                else catalog.describe(row["version"], row["uri"])
            )
            contract = request_contract(row["version"], row["uri"])
        except Exception as exc:  # pragma: no cover - diagnostic carries exact lane
            pytest.fail(f"zero lane did not compile: {row}: {exc}")
        assert contract.fields == ()
        assert contract.effect == capability.execution_contract["effect"]
        assert contract.as_gateway_payload()["input_shape"] == "zero"


def test_every_generated_inline_lane_is_either_generic_or_exactly_isolated() -> None:
    result = validate_packaged_typed_request_surface(root=RESOURCE_ROOT)
    inline_rows = [
        row
        for row in result["lanes"]
        if row["item_type"] == "function"
        and row["construction_shape"] == "inline"
    ]
    generic: list[tuple[str, str]] = []
    isolated: list[tuple[str, str]] = []
    for row in inline_rows:
        try:
            contract = request_contract(row["version"], row["uri"])
        except TypedRequestError as exc:
            assert "has not migrated to an executable typed adapter" in str(exc)
            isolated.append((row["version"], row["uri"]))
        else:
            assert contract.fields
            assert contract.as_gateway_payload()["input_shape"] == "inline"
            generic.append((row["version"], row["uri"]))

    assert len(inline_rows) == 471
    # Isolated typed routes joined the same schema compiler in #44; only
    # dedicated exact-operation lanes remain intentionally unavailable through
    # generic request-schema.
    assert len(generic) == 370
    assert len(isolated) == 101
    assert ("2025.1", "ak.wwise.core.object.setName") in isolated
    assert ("2025.1", "ak.wwise.core.log.get") in generic


def test_external_definition_local_refs_remain_bound_to_their_document() -> None:
    result = validate_packaged_typed_request_surface(root=RESOURCE_ROOT)
    row = next(
        row
        for row in result["lanes"]
        if row["version"] == "2024.1"
        and row["uri"] == "ak.wwise.cli.createNewProject"
        and row["item_type"] == "function"
    )

    assert row["construction_shape"] == "inline"
    assert row["reference_count"] > 0


def test_definition_graph_never_falls_back_to_another_version(tmp_path: Path) -> None:
    source = RESOURCE_ROOT / "2025.1" / "definitions.json"
    target = tmp_path / "2024.1"
    target.mkdir(parents=True)
    (target / "definitions.json").write_bytes(source.read_bytes())

    with pytest.raises(SchemaInventoryError, match="expected 2024.1"):
        load_definition_graph("2024.1", root=tmp_path)


def test_definition_graph_digest_detects_tampering(tmp_path: Path) -> None:
    source = RESOURCE_ROOT / "2025.1" / "definitions.json"
    target = tmp_path / "2025.1"
    target.mkdir(parents=True)
    payload = json.loads(source.read_text(encoding="utf-8"))
    payload["documents"]["waapi_definitions.json"]["definitions"]["objectArg"] = {
        "type": "boolean"
    }
    (target / "definitions.json").write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )

    with pytest.raises(SchemaInventoryError, match="inventory digest"):
        load_definition_graph("2025.1", root=tmp_path)


def test_2021_soundbank_legacy_implicit_properties_are_a_closed_known_shape() -> None:
    result = build_typed_request_surface(root=RESOURCE_ROOT)
    row = next(
        row
        for row in result["lanes"]
        if row["version"] == "2021.1"
        and row["uri"] == "ak.wwise.core.soundbank.generated"
        and row["item_type"] == "topic"
    )

    assert row["reference_count"] == 19
    assert result["unknown_schema_keywords"] == []


def test_surface_rejects_an_unresolved_same_version_reference(tmp_path: Path) -> None:
    shutil.copytree(RESOURCE_ROOT, tmp_path / "manifest")
    path = tmp_path / "manifest" / "2025.1" / "definitions.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["documents"]["waapi_definitions.json"]["definitions"]["objectArg"]
    unsigned = dict(payload)
    unsigned.pop("inventory_sha256")
    payload["inventory_sha256"] = _canonical_sha256(unsigned)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    result = build_typed_request_surface(root=tmp_path / "manifest")

    assert any(
        row["version"] == "2025.1" and "objectArg" in row["reference"]
        for row in result["unresolved_references"]
    )
    with pytest.raises(SchemaInventoryError, match="unresolved same-version"):
        validate_packaged_typed_request_surface(root=tmp_path / "manifest")


def test_surface_rejects_an_unknown_schema_keyword(tmp_path: Path) -> None:
    shutil.copytree(RESOURCE_ROOT, tmp_path / "manifest")
    path = tmp_path / "manifest" / "2025.1" / "definitions.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["documents"]["waapi_definitions.json"]["definitions"]["objectArg"][
        "mysteryKeyword"
    ] = True
    unsigned = dict(payload)
    unsigned.pop("inventory_sha256")
    payload["inventory_sha256"] = _canonical_sha256(unsigned)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    result = build_typed_request_surface(root=tmp_path / "manifest")

    assert any(
        row["version"] == "2025.1" and row["keyword"] == "mysteryKeyword"
        for row in result["unknown_schema_keywords"]
    )
    with pytest.raises(SchemaInventoryError, match="unknown schema keywords"):
        validate_packaged_typed_request_surface(root=tmp_path / "manifest")


def test_arbitrary_uppercase_schema_keyword_is_not_legacy_compatible(
    tmp_path: Path,
) -> None:
    shutil.copytree(RESOURCE_ROOT, tmp_path / "manifest")
    path = tmp_path / "manifest" / "2021.1" / "definitions.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["documents"]["waapi_definitions.json"]["definitions"]["objectArg"][
        "InventedField"
    ] = {"type": "boolean"}
    unsigned = dict(payload)
    unsigned.pop("inventory_sha256")
    payload["inventory_sha256"] = _canonical_sha256(unsigned)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(SchemaInventoryError, match="unknown schema keywords"):
        validate_packaged_typed_request_surface(root=tmp_path / "manifest")


def test_legacy_2021_soundbank_name_is_not_a_global_keyword_escape(
    tmp_path: Path,
) -> None:
    shutil.copytree(RESOURCE_ROOT, tmp_path / "manifest")
    path = tmp_path / "manifest" / "2025.1" / "definitions.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["documents"]["waapi_definitions.json"]["definitions"]["objectArg"][
        "GameParameters"
    ] = {"type": "boolean"}
    unsigned = dict(payload)
    unsigned.pop("inventory_sha256")
    payload["inventory_sha256"] = _canonical_sha256(unsigned)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(SchemaInventoryError, match="unknown schema keywords"):
        validate_packaged_typed_request_surface(root=tmp_path / "manifest")


@pytest.mark.parametrize(
    ("keyword", "bad_value", "message"),
    (
        ("properties", [{"$ref": "#/definitions/DOES_NOT_EXIST"}], "object"),
        ("oneOf", {"$ref": "#/definitions/DOES_NOT_EXIST"}, "array"),
        ("items", "not-a-schema", "object"),
    ),
)
def test_malformed_schema_container_never_hides_a_reference(
    tmp_path: Path,
    keyword: str,
    bad_value: object,
    message: str,
) -> None:
    shutil.copytree(RESOURCE_ROOT, tmp_path / "manifest")
    path = tmp_path / "manifest" / "2025.1" / "definitions.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["documents"]["waapi_definitions.json"]["definitions"]["objectArg"][
        keyword
    ] = bad_value
    unsigned = dict(payload)
    unsigned.pop("inventory_sha256")
    payload["inventory_sha256"] = _canonical_sha256(unsigned)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(SchemaInventoryError, match=message):
        validate_packaged_typed_request_surface(root=tmp_path / "manifest")


def test_unknown_schema_envelope_section_blocks_the_inventory() -> None:
    unknown = validate_schema_envelope(
        {
            "argsSchema": {"type": "object"},
            "optionsSchema": {"type": "object"},
            "resultSchema": {"type": "object"},
            "requestSchema": {"type": "object"},
        },
        version="2025.1",
        uri="ak.example.future",
    )

    assert unknown == [
        {
            "version": "2025.1",
            "uri": "ak.example.future",
            "section": "<envelope>",
            "pointer": "/",
            "keyword": "requestSchema",
        }
    ]


def test_malformed_known_schema_envelope_section_fails_closed() -> None:
    with pytest.raises(SchemaInventoryError, match="argsSchema.*must be an object"):
        validate_schema_envelope(
            {"argsSchema": []},
            version="2025.1",
            uri="ak.example.future",
        )


def test_execution_policy_drift_changes_the_lane_contract() -> None:
    result = build_typed_request_surface(root=RESOURCE_ROOT)
    row = next(
        row
        for row in result["lanes"]
        if row["version"] == "2025.1"
        and row["uri"] == "ak.wwise.core.soundbank.generated"
        and row["item_type"] == "topic"
    )
    original_digest = row["execution_policy_sha256"]
    changed = dict(row["execution_policy"])
    changed["timeout_seconds"] = 121.0

    assert _canonical_sha256(changed) != original_digest


def test_surface_digest_detects_lane_or_policy_drift(tmp_path: Path) -> None:
    shutil.copytree(RESOURCE_ROOT, tmp_path / "manifest")
    surface = tmp_path / "manifest" / "typed-request-surface.json"
    payload = json.loads(surface.read_text(encoding="utf-8"))
    payload["lanes"][0]["correct_host"] = "invented-host"
    unsigned = dict(payload)
    unsigned.pop("inventory_sha256")
    payload["inventory_sha256"] = _canonical_sha256(unsigned)
    surface.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(SchemaInventoryError, match="does not match"):
        validate_packaged_typed_request_surface(root=tmp_path / "manifest")


def _canonical_sha256(value: object) -> str:
    import hashlib

    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def test_closed_layout_reads_retain_native_definition_graph_and_unresolved_result_semantics():
    from wwise_waapi.authoring_layout import LAYOUT_READ_URIS
    result = build_typed_request_surface(root=RESOURCE_ROOT)
    rows = [row for row in result['lanes'] if row['uri'] in LAYOUT_READ_URIS]
    assert len(rows) == 14
    assert {row['construction_shape'] for row in rows} == {'closed_read'}
    assert result['unresolved_references'] == []
    assert result['unknown_schema_keywords'] == []
    for version in ('2024.1', '2025.1'):
        graph = result['native_result_definition_graphs'][version]
        element = graph['documents']['waapi_ui_definitions.json']['definitions']['Element']
        assert 'OneOf' in element and 'oneOf' not in element
        layout = next(row for row in rows if row['version'] == version and row['uri'].endswith('.getLayout'))
        assert layout['business_read_contract']['continuation']['gateway_argv'] == ['layout-read', 'contents']
        assert layout['result_semantics']['status'] == 'definition_semantics_unresolved'
        assert layout['native_result_definition_graph_sha256'] == graph['sha256']
        assert layout['result_semantics']['business_arrangement_verified'] is False


def test_closed_layout_business_lanes_retain_exact_native_request_definition_obligations():
    result = build_typed_request_surface(root=RESOURCE_ROOT)
    rows = [row for row in result['lanes'] if row['construction_shape'] == 'closed_business'
            and row['uri'].startswith('ak.wwise.ui.layout.')]
    assert len(rows) == 16
    assert {row['uri'].rsplit('.', 1)[-1] for row in rows} == {'setLayout', 'switchLayout', 'removeLayout', 'getOrCreateView', 'closeView', 'undockView', 'dockView', 'moveSplitter', 'resetLayouts'}
    assert {row['version'] for row in rows if row['uri'].endswith('.closeView')} == {'2025.1'}
    assert result['unresolved_references'] == []
    for row in rows:
        assert row['business_contract']['input_mode'] == 'business_declaration'
        assert row['native_request_schema_is_not_public_construction'] is True
        if row['uri'].endswith('.setLayout'):
            assert row['request_semantics']['status'] == 'definition_semantics_unresolved'
            graph = result['native_result_definition_graphs'][row['version']]
            assert row['native_ui_definition_graph_sha256'] == graph['sha256']
            assert graph['documents']['waapi_ui_definitions.json']['definitions']['Element']['OneOf']


def test_owned_models_use_exact_authoring_definitions_and_closed_business_constructors():
    from wwise_waapi.authoring_model_business import MODEL_OPERATIONS
    from wwise_waapi.schema_inventory import load_authoring_definition_graph
    result = build_typed_request_surface(root=RESOURCE_ROOT)
    rows = [row for row in result['lanes'] if row['uri'] in MODEL_OPERATIONS]
    assert {(row['version'], row['uri']) for row in rows} == {
        (version, uri) for version in ('2024.1', '2025.1') for uri in MODEL_OPERATIONS}
    for row in rows:
        graph = load_authoring_definition_graph(row['version'])
        assert 'wafm_definitions.json' in graph.documents
        assert row['definition_graph_sha256'] == graph.inventory_sha256
        assert row['native_authoring_definition_graph_sha256'] == graph.inventory_sha256
        assert row['construction_shape'] == 'closed_business'
        assert row['business_contract']['declaration']['subcommand'] == 'draft-declare-model-plan'
        assert row['request_semantics']['native_write_acceptance'] == 'pending_owned_native_observation'
    assert result['unresolved_references'] == []


def test_design_review_accounts_for_expected_fields_read_by_verifiers() -> None:
    """Flag new literal plan expectations for review. Never auto-publish an extra key."""
    import ast
    from wwise_waapi import design_preview

    readers = {}
    files = sorted(Path(design_preview.__file__).parent.glob("operation_*.py"))
    for path in files:
        source = path.read_text(encoding="utf-8")
        if "expected_" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
                owner, key = node.value, node.slice
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and node.func.attr == "get" and node.args):
                owner, key = node.func.value, node.args[0]
            else:
                continue
            if (isinstance(owner, ast.Name) and owner.id == "plan" and isinstance(key, ast.Constant)
                    and isinstance(key.value, str) and key.value.startswith("expected_")):
                readers.setdefault(key.value, path.name)
    assert {"expected_minimum", "expected_maximum", "expected_linked"} <= readers.keys()
    allowed = design_preview._EXPECTED.union(*design_preview._PLAN_FIELDS.values())
    # Native runtime identifiers, remote target details, full layout documents and
    # the complete Switch roster are not suitable for inclusion as scalar effects.
    withheld = {"expected_game_object_id", "expected_target", "expected_layout", "expected_assignments"}
    assert allowed.isdisjoint(withheld)
    unreviewed = {key: file for key, file in readers.items() if key not in allowed | withheld}
    print(f"Design review: {len(files)} operation modules, {len(readers)} literal expected_* keys, "
          f"{len(readers.keys() & allowed)} projected, {len(readers.keys() & withheld)} withheld")
    assert not unreviewed, unreviewed
