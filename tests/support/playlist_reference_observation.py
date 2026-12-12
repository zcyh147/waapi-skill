"""Read the exact 2025 PlaylistSlot field identified in installed WObjects.xml."""
from __future__ import annotations

import hashlib
import json


def collect_playlist_slot_reference_metadata(runtime) -> None:
    assert runtime.version == "2025.1", "PlaylistSlot field observation is pinned to 2025.1"
    output = runtime.state_dir / "playlist-reference-metadata.json"
    observation = {
        "candidate": runtime.candidate,
        "version": runtime.version,
        "class_name": "PlaylistSlot",
        "class_id": 5636096,
        "field": "PlaylistObject",
        "project_mutation_count": 0,
        "business_effect_verified": False,
        "hierarchy_semantics_proven": False,
        "calls": [],
    }
    category = {
        "category": "playlist-reference-native-metadata",
        "status": "FAIL",
        "verifier_strength": "native_class_metadata_only",
        "business_effect_verified": False,
        "observation_path": str(output),
    }
    runtime.category_results.append(category)

    def read(argv):
        assert len(observation["calls"]) < 9, "Playlist metadata call bound exceeded"
        code, payload = runtime.raw_gateway(argv)
        observation["calls"].append({"argv": argv, "exit_code": code, "payload": payload})
        assert code == 0 and payload.get("ok") is True, payload
        assert payload.get("detected_version") == "2025.1", payload
        return payload["agent_result"]

    try:
        cursor = None
        selection = None
        scope = None
        snapshot = None
        seen = set()
        for _ in range(8):
            argv = ["metadata", "list", "--custom-kind", "PlaylistSlot", "--page-size", "64"]
            if cursor is not None:
                argv += ["--page", cursor]
            page = read(argv)
            assert page.get("mutation_authority") is False, page
            if scope is None:
                scope, snapshot = page["scope"], page["snapshot"]
                assert scope["resolved"]["classId"] == 5636096, page
                assert scope["resolved"]["name"] == "PlaylistSlot", page
            assert (page["scope"], page["snapshot"]) == (scope, snapshot), page
            matches = [row for row in page["fields"] if row["name"] == "PlaylistObject"]
            assert len(matches) <= 1, page
            if matches:
                selection = matches[0]["selection"]
                break
            cursor = page.get("next_page")
            if cursor is None:
                break
            assert isinstance(cursor, str) and cursor not in seen, page
            seen.add(cursor)
        assert selection is not None, "Native PlaylistObject field not observed within the bounded inventory"
        detail = read(["metadata", "detail", "--custom-kind", "PlaylistSlot", "--selection", selection])
        assert detail.get("mutation_authority") is False and detail.get("complete") is True, detail
        assert detail["scope"] == scope and detail["selection"] == selection, detail
        metadata = detail["metadata"]
        assert metadata["name"] == "PlaylistObject", detail
        restriction = metadata["restriction"]
        assert restriction["type"] == "reference", detail
        assert "mustChildOf" in restriction["restrictions"], detail
        assert "notNull" in restriction["restrictions"], detail
        observation["metadata"] = metadata
        category.update(status="PASS", reason="Exact PlaylistSlot metadata observed; no hierarchy effect or mutation acceptance")
    except BaseException as exc:
        observation["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        body = json.dumps(observation, ensure_ascii=False, indent=2).encode("utf-8")
        assert len(body) <= 8 * 1024 * 1024, "Playlist metadata observation exceeded byte bound"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(body)
        category["observation_sha256"] = hashlib.sha256(body).hexdigest()


def collect_playlist_instance_identities(runtime) -> None:
    """Read source-selected instances, without treating XML tags as live types."""
    assert runtime.version == "2025.1"
    identities = {
        "slot": "{7571D6B0-D614-40B5-B02D-0012FE3743A7}",
        "peer": "{6298C41E-F7C6-40B6-BFFE-E0B02EE7DC72}",
        "owner": "{8C0FD1AD-E45D-408D-9BF3-874970CCC123}",
        "target": "{DB017C8E-EC99-415B-93CF-F7A6136D1AC2}",
    }
    output = runtime.state_dir / "playlist-instance-identities.json"
    observation = {"candidate": runtime.candidate, "version": runtime.version,
        "project_mutation_count": 0, "business_effect_verified": False, "calls": [], "objects": {}}
    category = {"category": "playlist-instance-native-identities", "status": "FAIL",
        "verifier_strength": "read_only_identity_and_membership_observation",
        "business_effect_verified": False, "observation_path": str(output)}
    runtime.category_results.append(category)

    def read(label, selector):
        assert len(observation["calls"]) < 5
        argv = ["query-object", *selector, "--max-results", "4", "--include", "class-id",
                "--include", "owner", "--include", "parent"]
        code, payload = runtime.raw_gateway(argv)
        observation["calls"].append({"label": label, "argv": argv, "exit_code": code, "payload": payload})
        assert code == 0 and payload.get("ok") is True, payload
        rows = payload.get("objects", payload.get("agent_result"))
        assert isinstance(rows, list), payload
        observation["objects"][label] = rows
        return rows

    try:
        for label, identity in identities.items():
            rows = read(label, ["--exact-id", identity])
            assert len(rows) == 1 and rows[0]["id"].casefold() == identity.casefold(), rows
        members = read("playlist", ["--advanced-waql", f'from object "{identities["owner"]}" select @Playlist'])
        assert [row["id"].casefold() for row in members] == [
            identities["slot"].casefold(), identities["peer"].casefold()], members
        category.update(status="PASS", reason="Existing identities and ordered Playlist members observed; no write acceptance")
    except BaseException as exc:
        observation["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        body = json.dumps(observation, ensure_ascii=False, indent=2).encode("utf-8")
        assert len(body) <= 8 * 1024 * 1024
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(body)
        category["observation_sha256"] = hashlib.sha256(body).hexdigest()


def collect_playlist_slot_rename(runtime):
    """Record the existing slot and the 2025.1 draft-check rejection for the offline finalizer."""
    from tests.destructive.test_gateway_workflow_transaction_matrix import (
        _bind_business_object,
        _complete_business_draft,
        _start_business_draft,
        _update_business_draft,
    )

    version = runtime.sandbox.metadata.get_info_version
    assert isinstance(version, dict) and tuple(version.get(key) for key in ('year', 'major', 'minor', 'build')) == (2025, 1, 7, 9143), version
    identities = {'slot': '{7571D6B0-D614-40B5-B02D-0012FE3743A7}',
        'peer': '{6298C41E-F7C6-40B6-BFFE-E0B02EE7DC72}', 'owner': '{8C0FD1AD-E45D-408D-9BF3-874970CCC123}',
        'old_target': '{0DD1BBE3-BB1E-424A-9648-BEBFBB212426}', 'target': '{DB017C8E-EC99-415B-93CF-F7A6136D1AC2}'}
    output = runtime.state_dir / 'playlist-rename-effect.json'
    observation = {'candidate': runtime.candidate, 'version': runtime.version, 'operation': 'object.setName',
        'requested_name': 'RenamedSlot', 'calls': [], 'reads': [], 'transactions': [], 'business_effect_verified': False}
    category = {'category': 'existing-playlist-slot-rename', 'status': 'FAIL',
        'verifier_strength': 'independent_name_class_owner_order_peer_reference_readback',
        'observation_path': str(output), 'business_effect_verified': False}
    runtime.category_results.append(category)
    status = 'FAIL'

    class ReceiptGateway:
        def raw_gateway(self, argv):
            assert len(observation['calls']) < 48, 'Inner rename public command bound exceeded'
            record = {'argv': list(argv)}
            observation['calls'].append(record)
            try:
                code, payload = runtime.raw_gateway(argv)
                record.update(exit_code=code, payload=payload)
                return code, payload
            except BaseException as exc:
                record['error'] = f'{type(exc).__name__}: {exc}'
                raise

        def gateway(self, argv, *, live):
            code, payload = self.raw_gateway(argv)
            assert code == 0 and payload.get('ok') is True, payload
            return payload

    gateway = ReceiptGateway()

    def read(label, selector):
        assert len(observation['reads']) < 16
        observation['reads'].append({'label': label, 'call_index': len(observation['calls'])})
        payload = gateway.gateway(['query-object', *selector, '--max-results', '4', '--include', 'class-id',
            '--include', 'owner', '--include', 'parent', '--include', 'notes'], live=True)
        rows = payload.get('objects', payload.get('agent_result'))
        assert payload.get('projection_complete') is not False and payload.get('status') != 'partial', payload
        assert isinstance(rows, list) and len(rows) < 4, payload
        return rows

    def observe(phase):
        result = {}
        for role, identity in identities.items():
            rows = read(phase + '-' + role, ['--exact-id', identity])
            assert len(rows) == 1 and rows[0]['id'] == identity, rows
            result[role] = rows[0]
        result['members'] = read(phase + '-playlist', ['--advanced-waql', f'from object "{identities["owner"]}" select @Playlist'])
        result['references'] = {}
        for role in ('slot', 'peer'):
            rows = read(phase + '-' + role + '-target', ['--advanced-waql', f'from object "{identities[role]}" select @PlaylistObject'])
            assert len(rows) == 1, rows
            result['references'][role] = rows[0]
        return result

    try:
        before = observe('before')
        observation['before'] = before
        for role in ('slot', 'peer'):
            assert before[role]['name'] == '' and before[role]['type'] == 'PluginInnerObject', before[role]
            assert before[role]['class_id'] == 5636096 and before[role]['owner']['id'] == identities['owner'], before[role]
        assert before['owner']['type'] == 'RandomSequenceContainer' and before['owner']['class_id'] == 589840
        for role in ('target', 'old_target'):
            assert before[role]['type'] == 'Sound' and before[role]['class_id'] == 65552, before[role]
            assert before[role]['parent']['id'] == identities['owner'], before[role]
        assert [row['id'] for row in before['members']] == [identities['slot'], identities['peer']]
        assert before['references']['slot'] == before['old_target'] and before['references']['peer'] == before['target']
        draft = _start_business_draft(gateway, 'object.setName')
        _bind_business_object(gateway, draft, object_id=identities['slot'])
        _update_business_draft(gateway, draft, 'draft-declare-object-change', ['--new-name', 'RenamedSlot'], live=False)
        observation['transactions'].append(_complete_business_draft(gateway, draft))
        after = observe('after')
        observation['after'] = after
        assert after['slot'] == {**before['slot'], 'name': 'RenamedSlot'}, after['slot']
        assert after['members'] == [{**before['members'][0], 'name': 'RenamedSlot'}, before['members'][1]], after['members']
        assert after['references'] == before['references']
        assert all(after[role] == before[role] for role in ('peer', 'owner', 'target', 'old_target'))
        observation['business_effect_verified'] = True
        status = 'PASS'
    except BaseException as exc:
        observation['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        body = json.dumps(observation, ensure_ascii=False, indent=2).encode('utf-8')
        assert len(body) <= 8 * 1024 * 1024
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(body)
        category.update(status=status, business_effect_verified=observation['business_effect_verified'],
            observation_sha256=hashlib.sha256(body).hexdigest())
