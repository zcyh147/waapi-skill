"""Public lossless delivery of native-valid large object query values."""
from __future__ import annotations
import json
from pathlib import Path
import pytest
from wwise_waapi import gateway_copy
from tests.unit.test_waapi_gateway import FakeClient, gateway_env, live_info, PROJECT_GUID, waapi_gateway as gateway

VERSIONS = ('2021.1', '2022.1', '2023.1', '2024.1', '2025.1')

@pytest.mark.parametrize('version', VERSIONS)
def test_large_native_notes_remain_readable_through_public_continuation(tmp_path: Path, version: str):
    env = gateway_env(tmp_path)
    env['WAAPI_SKILL_STATE_DIR'] = str(tmp_path / 'state')
    config = Path(env['WAAPI_SKILL_CONFIG_PATH'])
    config.write_text(json.dumps({'wwise_version': version, 'waapi_host': '127.0.0.1', 'waapi_port': 31337,
                                 'project_modification_policy': 'ask_before_changes'}))
    info = live_info(year=int(version[:4]))
    info.update(sessionId='{22222222-2222-2222-2222-222222222222}', processId=123)
    text = '声\\"\n' * 80000
    native = {'return': [{'id': PROJECT_GUID, 'name': 'Sound', 'type': 'Sound', 'path': r'\Actor-Mixer Hierarchy\Sound', 'notes': text}]}
    assert len(json.dumps(native, ensure_ascii=False).encode()) < 1024 * 1024
    class Client(FakeClient):
        def call(self, uri, args=None, options=None):
            if uri == 'ak.wwise.core.object.get' and args == {'waql': 'from type Project take 1'}:
                return {'return': [{'id': PROJECT_GUID, 'name': 'Project', 'type': 'Project', 'path': str(tmp_path / 'project' / 'Fixture.wproj')}]}
            return super().call(uri, args, options)
    client = Client({'ak.wwise.core.getInfo': info, 'ak.wwise.core.object.get': native, 'ak.wwise.core.getProjectInfo': {'id': PROJECT_GUID, 'name': 'Project', 'path': str(tmp_path / 'project' / 'Fixture.wproj')}})
    code, result = gateway.execute_gateway(['query-object', '--exact-id', PROJECT_GUID, '--include', 'notes'],
                                           env=env, client_factory=lambda _: client)
    assert code == 0, json.dumps(result, ensure_ascii=False)
    assert result['status'] == 'partial'
    pages = [result['agent_result']]
    while not pages[-1]['projection_complete']:
        code, result = gateway.execute_gateway(pages[-1]['next_command']['gateway_argv'], env=env, client_factory=lambda _: client)
        assert code == 0, json.dumps(result, ensure_ascii=False)
        assert list(result)[-1] == 'agent_result'
        assert len(json.dumps(result, ensure_ascii=False, indent=2).encode()) <= 32 * 1024
        pages.append(result['agent_result'])
    fragments = [entry for page in pages for entry in page['entries'] if entry['pointer'] == '/objects/0/notes']
    assert ''.join(entry['value'] for entry in fragments) == text
    assert pages[0]['objects'] == [{**{key: value for key, value in native['return'][0].items() if key != 'notes'}, 'projection_omitted_fields': ['notes']}]
    reads = [call for call in client.calls if call[0] == 'ak.wwise.core.object.get']
    assert len(reads) == 1


class QueryTask:
    def __init__(self, tmp_path, version='2025.1'):
        self.env = gateway_env(tmp_path)
        self.env['WAAPI_SKILL_STATE_DIR'] = str(tmp_path / 'state')
        config = Path(self.env['WAAPI_SKILL_CONFIG_PATH'])
        data = json.loads(config.read_text()); data['wwise_version'] = version
        config.write_text(json.dumps(data))
        self.info = live_info(year=int(version[:4]))
        self.info.update(sessionId='{22222222-2222-2222-2222-222222222222}', processId=123)
        self.project = {'id': PROJECT_GUID, 'name': 'Project', 'type': 'Project', 'path': chr(92), 'filePath': str(tmp_path / 'project' / 'Fixture.wproj')}
        self.row = {'id': PROJECT_GUID, 'name': 'Sound', 'type': 'Sound', 'path': r'\Actor-Mixer Hierarchy\Sound', 'notes': '声' * 24000}
        self.calls = []
        self.field = 'Volume'

    def call(self, uri, args=None, options=None):
        self.calls.append((uri, args, options))
        if uri.endswith('getInfo'):
            return self.info
        if uri.endswith('getProjectInfo'):
            return self.project
        if uri.endswith('object.get'):
            if args == {'waql': 'from type Project take 1'}:
                return {'return': [self.project]}
            return {'return': getattr(self, 'rows', [self.row])}
        if uri.endswith('getPropertyAndReferenceNames'):
            return {'return': [self.field]}
        if uri.endswith('getPropertyInfo'):
            return {'name': self.field, 'type': getattr(self, 'field_type', 'Real32')}
        raise AssertionError(uri)

    def disconnect(self):
        pass

    def run(self, *argv):
        return gateway.execute_gateway(list(argv), env=self.env, client_factory=lambda _: self)

    def first(self, *extra):
        code, payload = self.run('query-object', '--exact-id', PROJECT_GUID, '--include', 'notes', *extra)
        assert code == 0, json.dumps(payload)
        return payload


def test_short_inventory_delivers_complete_objects_from_one_observation(tmp_path):
    task = QueryTask(tmp_path)
    task.rows = [
        {'id': f'{{11111111-1111-1111-1111-{index:012d}}}', 'name': f'Sound{index}',
         'type': 'Sound', 'path': rf'\Sounds\Sound{index}', 'notes': '声'}
        for index in range(1000)
    ]
    task.rows[-2]['notes'] = None
    del task.rows[-1]['notes']
    expected = [dict(row) for row in task.rows]
    expected[-1]['unavailable_fields'] = ['notes']
    argv = ['query-object', '--kind', 'all-sounds', '--max-results', '1000', '--include', 'notes']
    sizes, objects = [], []
    while len(sizes) < 20:
        code, result = task.run(*argv)
        assert code == 0, result
        task.rows[-1]['name'] = 'Changed after observation'
        document = gateway.gateway_stdout_json_encoder(result).encode(result) + '\n'
        sizes.append(len(document.encode('utf-8')))
        assert sizes[-1] <= 32 * 1024
        decoded = json.loads(document)
        assert list(decoded)[-1] == 'agent_result'
        page = decoded['agent_result']
        assert page == result['agent_result']
        assert page['entries_encoding'] == 'complete-objects'
        assert page['page']['offset'] == len(objects)
        assert page['page']['total_positions'] == 1000
        assert page['page']['mutation_authority'] is False
        assert page['objects']
        objects.extend(page['objects'])
        assert page['page']['next_offset'] == len(objects)
        if page['projection_complete']:
            assert page['query_exhaustion'] == 'not_certified_by_projection_completion'
            assert 'next_command' not in page
            break
        argv = page['next_command']['gateway_argv']
    else:
        pytest.fail(f'Incomplete after 20 pages ({len(objects)} objects, {sizes} bytes)')
    assert [list(row.items()) for row in objects] == [list(row.items()) for row in expected]
    assert sum(uri.endswith('object.get') for uri, _, _ in task.calls) == 1
    print(f'1,000 objects in {len(sizes)} pages, UTF-8 bytes {sizes}')


def test_object_page_reserves_the_actual_session_context(tmp_path):
    task = QueryTask(tmp_path)
    config = Path(task.env['WAAPI_SKILL_CONFIG_PATH'])
    config.write_text(json.dumps({**json.loads(config.read_text()), 'waapi_host': 'h' * 2000}))
    task.rows = [{**task.row, 'id': f'{{11111111-1111-1111-1111-{index:012d}}}', 'notes': '声' * 100}
                 for index in range(200)]
    code, result = task.run('query-object', '--kind', 'all-sounds', '--max-results', '200', '--include', 'notes')
    assert code == 0, result
    assert result['agent_result']['next_command']['gateway_argv']
    assert gateway.gateway_json_document_size(result) <= 32 * 1024


def test_only_oversized_objects_require_lossless_fragments(tmp_path):
    task = QueryTask(tmp_path)
    task.rows = [
        {**task.row, 'id': f'{{11111111-1111-1111-1111-{index:012d}}}', 'notes': notes}
        for index, notes in enumerate(['before', '声\\"\n' * 10000, 'after'])
    ]
    argv = ['query-object', '--kind', 'all-sounds', '--max-results', '3', '--include', 'notes']
    objects, fragments = [], []
    for _ in range(24):
        code, result = task.run(*argv)
        assert code == 0, result
        assert gateway.gateway_json_document_size(result) <= 32 * 1024
        page = result['agent_result']
        assert page['page']['offset'] == len(objects)
        if page['entries_encoding'] == 'complete-objects':
            assert not fragments
            objects.extend(page['objects'])
        else:
            assert page['entries_encoding'] == 'object-json-fragment'
            assert len(objects) == 1
            assert page['fragment']['offset'] == sum(map(len, fragments))
            fragments.append(page['fragment']['value'])
            if page['fragment']['complete']:
                objects.append(json.loads(''.join(fragments)))
                fragments.clear()
        assert page['page']['next_offset'] == len(objects)
        if page['projection_complete']:
            break
        argv = page['next_command']['gateway_argv']
    assert objects == task.rows
    assert sum(uri.endswith('object.get') for uri, _, _ in task.calls) == 1


def test_legacy_entry_cursor_cannot_advance_a_whole_object_page(tmp_path):
    task = QueryTask(tmp_path)
    legacy = task.first()['agent_result']['next_command']['gateway_argv']
    task.rows = [{**task.row, 'id': f'{{11111111-1111-1111-1111-{index:012d}}}', 'notes': '声' * 3000}
                 for index in range(8)]
    code, result = task.run('query-object', '--kind', 'all-sounds', '--max-results', '8', '--include', 'notes')
    assert code == 0 and result['agent_result']['entries_encoding'] == 'complete-objects'
    argv = result['agent_result']['next_command']['gateway_argv']
    task.calls.clear()
    code, rejected = task.run(*argv[:-1], legacy[-1])
    assert code == 2 and rejected['error_code'] == 'QUERY_RESULT_CONTINUATION_CHANGED'
    assert rejected['details']['restart_original_read'] is True
    assert rejected.get('agent_result') is None
    assert task.calls == []


@pytest.mark.parametrize('version', ['2025.1'])
@pytest.mark.parametrize('change', ['result', 'session', 'project', 'configuration', 'extra-query', 'cross-query', 'field-inventory', 'field-metadata'])
def test_query_result_pages_keep_origin_and_reject_changed_context_or_locator(tmp_path, version, change):
    task = QueryTask(tmp_path, version)
    extra = ('--include-field', 'Volume') if change in {'field-inventory', 'field-metadata'} else ()
    if extra:
        task.row['@Volume'] = 0.25
    first = task.first(*extra)
    argv = first['agent_result']['next_command']['gateway_argv']
    before = len(task.calls)
    if change == 'result':
        task.row['notes'] += '!'
    elif change == 'session':
        task.info['sessionId'] = '{33333333-3333-3333-3333-333333333333}'
    elif change == 'project':
        task.project['path'] = '/changed-project'
    elif change == 'configuration':
        config = Path(task.env['WAAPI_SKILL_CONFIG_PATH'])
        data = json.loads(config.read_text()); data['waapi_port'] = 31338
        config.write_text(json.dumps(data))
    elif change == 'field-metadata':
        task.field_type = 'Real64'
    elif change == 'extra-query':
        argv = [*argv, '--include', 'parent']
    elif change == 'cross-query':
        second = task.first('--platform', 'Other Platform')
        argv = list(second['agent_result']['next_command']['gateway_argv'])
        argv[-1] = first['agent_result']['next_command']['gateway_argv'][-1]
    else:
        task.field = 'Unrelated'
    code, rejected = task.run(*argv)
    if change in {'result', 'field-inventory', 'field-metadata'}:
        assert code == 0, rejected
        assert rejected['native_query_dispatched'] is False
        assert rejected['agent_result']['page']['native_read'] == 'retained_historical_observation'
        assert [uri for uri, _, _ in task.calls[before:]] == ['ak.wwise.core.getInfo', 'ak.wwise.core.getProjectInfo']
        return
    assert code == 2, rejected
    if change != 'extra-query':
        assert rejected['error_code'] == 'QUERY_RESULT_CONTINUATION_CHANGED', rejected
    assert rejected['error_code'] not in {'TypeError', 'KeyError'}
    assert 'agent_result' not in rejected or rejected['agent_result'] is None
    if change in {'session', 'project', 'configuration', 'extra-query'}:
        assert not any(uri.endswith('object.get') and args != {'waql': 'from type Project take 1'}
                       for uri, args, _ in task.calls[before:])
    assert not any(uri.endswith(('setProperty', 'setReference')) for uri, _, _ in task.calls)


@pytest.mark.parametrize('version', ['2025.1'])
def test_compact_query_avoids_large_duplicate_and_selected_read_consumes_exact_agent_result(tmp_path, version):
    task = QueryTask(tmp_path, version)
    task.row['notes'] = '声' * 7000
    result = task.first()
    assert result['agent_result'] == [task.row]
    assert 'objects' not in result and result['objects_source'] == 'agent_result'
    assert list(result)[-1] == 'agent_result'
    assert sum(uri.endswith('object.get') for uri, _, _ in task.calls) == 1
    # The ordinary next exact-ID read consumes the canonical result, with no
    # dependency on the intentionally omitted duplicate projection.
    selected = result['agent_result'][0]
    code, readback = task.run('query-object', '--exact-id', selected['id'])
    assert code == 0, readback
    assert {key: readback['agent_result'][0][key] for key in ('id', 'name', 'type', 'path')} == {
        key: selected[key] for key in ('id', 'name', 'type', 'path')}
    assert 'projection_complete' not in readback
    code, schema = task.run('query-schema')
    assert code == 0
    assert 'objects_source=agent_result' in json.dumps(schema)
    delivery = schema['result_presence']['delivery']
    assert delivery['page_stdout_utf8_bytes'] == 32768
    assert 'complete-objects' in delivery['entries_encoding']
    assert 'object-json-fragment' in delivery['entries_encoding']


@pytest.mark.parametrize('version', ['2025.1'])
def test_large_identity_is_explicitly_omitted_from_headers_and_never_mutation_candidate(tmp_path, version):
    task = QueryTask(tmp_path, version)
    task.row['name'] = '名前' * 10000
    first = task.first()
    header = first['agent_result']['objects'][0]
    assert 'name' not in header and 'name' in header['projection_omitted_fields']
    assert first['agent_result']['identity_headers_complete'] is False
    assert 'mutation_selection' not in first
    assert first['agent_result']['page']['mutation_authority'] is False
    assert first['agent_result']['projection_complete'] is False


@pytest.mark.parametrize('version', ['2025.1'])
def test_windows_query_page_command_is_short_exact_and_context_bound(tmp_path, version, monkeypatch):
    import types
    original = gateway_copy.transaction_next_command
    def windows_command(*args, **kwargs):
        actual = gateway.os
        gateway.os = types.SimpleNamespace(**{**vars(actual), 'name': 'nt'})
        try:
            return original(*args, **kwargs)
        finally:
            gateway.os = actual
    monkeypatch.setattr(gateway_copy, 'transaction_next_command', windows_command)
    task = QueryTask(tmp_path, version)
    first = task.first('--platform', '平台声' * 50, '--language', '語言' * 50)
    command = first['agent_result']['next_command']
    assert len(command['shell_command'].encode('utf-8')) < 8192
    assert '-EncodedCommand' in command['shell_command']
    assert len(json.dumps(first, ensure_ascii=False, indent=2).encode()) <= 32 * 1024
    code, result = task.run(*command['gateway_argv'])
    assert code == 0, result
    reads = [(args, options) for uri, args, options in task.calls if uri.endswith('object.get') and args != {'waql': 'from type Project take 1'}]
    assert len(reads) == 1


@pytest.mark.parametrize('version', VERSIONS)
def test_detail_query_preserves_diagnostics_and_missing_native_identity_without_fabrication(tmp_path, version):
    task = QueryTask(tmp_path, version)
    task.row.pop('type')
    first = task.first('--detail')
    assert 'semantic_preview' in first and 'call' in first
    assert 'native_observation' not in first
    assert 'type' not in first['agent_result']['objects'][0]
    assert first['agent_result']['identity_headers_complete'] is False
    assert 'mutation_selection' not in first
    seen = []
    while True:
        seen.extend(first['agent_result']['entries'])
        if first['agent_result']['projection_complete']:
            break
        code, first = task.run(*first['agent_result']['next_command']['gateway_argv'])
        assert code == 0, first
    assert any(entry['pointer'] == '/objects/0/identity_completeness/complete' and entry.get('value') is False for entry in seen)
    assert not any(entry['pointer'] == '/native_observation/return/0/type' for entry in seen)
    assert ''.join(entry['value'] for entry in seen if entry['pointer'] == '/native_observation/return/0/notes') == task.row['notes']


@pytest.mark.parametrize('version', ['2025.1'])
def test_missing_host_session_discloses_partial_read_without_unbound_continuation(tmp_path, version):
    task = QueryTask(tmp_path, version)
    task.info.pop('sessionId')
    first = task.first()
    assert first['status'] == 'partial'
    page = first['agent_result']
    assert 'next_command' not in page
    assert page['page']['continuation_unavailable_reason'] == 'host_session_identity_unavailable'
    assert page['projection_complete'] is False


def test_large_detail_semantic_preview_survives_as_lossless_entries_in_short_windows_pages(tmp_path, monkeypatch):
    import types
    original = gateway_copy.transaction_next_command
    def windows_command(*args, **kwargs):
        actual = gateway.os
        gateway.os = types.SimpleNamespace(**{**vars(actual), 'name': 'nt'})
        try:
            return original(*args, **kwargs)
        finally:
            gateway.os = actual
    monkeypatch.setattr(gateway_copy, 'transaction_next_command', windows_command)
    task = QueryTask(tmp_path)
    term = '声' * 1500
    # Legal bounded closed declaration, not a raw native payload or expression.
    first = task.first('--predicate', 'notes-contain', term, '--detail')
    assert 'semantic_preview' not in first
    assert first['projection_boundary']['semantic_preview_source'] == 'agent_result.entries/semantic_preview'
    entries = []
    while True:
        assert len(json.dumps(first, ensure_ascii=False, indent=2).encode()) <= 32 * 1024
        entries.extend(first['agent_result']['entries'])
        if first['agent_result']['projection_complete']:
            break
        command = first['agent_result']['next_command']
        assert len(command['shell_command'].encode()) < 8192
        code, first = task.run(*command['gateway_argv'])
        assert code == 0, first
    assert any(entry['pointer'].startswith('/semantic_preview') for entry in entries)
    reads = [args for uri, args, _ in task.calls if uri.endswith('object.get')]
    assert all(args == reads[0] for args in reads)
    assert term.replace('"', '\\"') in reads[0]['waql']


@pytest.mark.parametrize('version', ['2025.1'])
@pytest.mark.parametrize('detail', [False, True])
def test_near_native_transport_limit_keeps_first_query_page_bounded_without_extra_result_reread(tmp_path, version, detail):
    task = QueryTask(tmp_path, version)
    task.row['notes'] = '声' * 330000
    first = task.first(*(['--detail'] if detail else []))
    assert first['status'] == 'partial'
    assert len(json.dumps(first, ensure_ascii=False, indent=2).encode()) <= 32 * 1024
    assert sum(uri.endswith('object.get') and args != {'waql': 'from type Project take 1'} for uri, args, _ in task.calls) == 1
    assert first['agent_result']['projection_complete'] is False


def test_query_plan_capacity_reclaims_expired_records_and_rejects_expired_pages_before_dispatch(tmp_path, monkeypatch):
    import time
    from wwise_waapi.object_query_result_pages import ObjectQueryPlanStore
    task = QueryTask(tmp_path)
    monkeypatch.setattr(ObjectQueryPlanStore, 'MAX_RECORDS', 1)
    first = task.first()
    code, blocked = task.run('query-object', '--exact-id', PROJECT_GUID, '--include', 'notes')
    assert code == 2 and 'capacity' in blocked['message'], blocked
    now = time.time()
    monkeypatch.setattr(time, 'time', lambda: now + 901)
    task.calls.clear()
    code, expired = task.run(*first['agent_result']['next_command']['gateway_argv'])
    assert code == 2 and 'expired' in expired['message'], expired
    assert task.calls == []
    successor = task.first()
    assert successor['status'] == 'partial'
    assert successor['agent_result']['next_command']['gateway_argv'] != first['agent_result']['next_command']['gateway_argv']


def test_wrong_handle_namespace_cannot_read_another_plan(tmp_path):
    task = QueryTask(tmp_path)
    first = task.first()
    argv = first['agent_result']['next_command']['gateway_argv']
    task.calls.clear()
    code, rejected = task.run('query-object', '--result-query', 'mpq1-' + 'a' * 32, '--result-page', argv[-1])
    assert code == 2, rejected
    assert task.calls == []


@pytest.mark.parametrize('version', ['2025.1'])
def test_advanced_query_pages_revalidate_original_long_read_and_retain_business_projection(tmp_path, version):
    task = QueryTask(tmp_path, version)
    code, _ = task.run('query-schema', '--advanced')
    assert code == 0
    waql = 'from type Sound where notes : "' + '声' * 9000 + '"'
    code, page = task.run('query-object', '--advanced-waql', waql, '--max-results', '1', '--include', 'notes', '--detail')
    assert code == 0, page
    assert page['status'] == 'partial'
    entries = []
    while True:
        assert len(json.dumps(page, ensure_ascii=False, indent=2).encode()) <= 32 * 1024
        entries.extend(page['agent_result']['entries'])
        if page['agent_result']['projection_complete']:
            break
        argv = page['agent_result']['next_command']['gateway_argv']
        assert len(json.dumps(argv).encode()) < 512
        code, page = task.run(*argv)
        assert code == 0, page
    assert ''.join(entry['value'] for entry in entries if entry['pointer'] == '/objects/0/notes') == task.row['notes']
    assert any(entry['pointer'].startswith('/semantic_preview') for entry in entries)
    reads = [args for uri, args, _ in task.calls if uri.endswith('object.get') and args != {'waql': 'from type Project take 1'}]
    assert all(args == {'waql': waql + ' take 1'} for args in reads)


def test_large_advanced_compilation_keeps_small_ordinary_reply_direct_without_paging_duplicate_diagnostics(tmp_path):
    task = QueryTask(tmp_path)
    task.row['notes'] = 'small'
    code, _ = task.run('query-schema', '--advanced')
    assert code == 0
    waql = 'from type Sound where notes : "' + '声' * 10000 + '"'
    code, result = task.run('query-object', '--advanced-waql', waql, '--max-results', '1', '--include', 'notes')
    assert code == 0, result
    assert result['agent_result'] == [task.row]
    assert 'projection_complete' not in result
    assert [uri for uri, _, _ in task.calls] == [
        'ak.wwise.core.getInfo', 'ak.wwise.core.getProjectInfo', 'ak.wwise.core.object.get']


@pytest.mark.parametrize('version', ['2025.1'])
def test_paged_query_identity_headers_are_complete_only_when_every_exact_identity_atom_is_retained(tmp_path, version):
    task = QueryTask(tmp_path, version)
    result = task.first()
    page = result['agent_result']
    assert page['identity_header_row_count'] == 1
    assert page['identity_headers_complete'] is True
    assert {key: page['objects'][0][key] for key in ('id', 'name', 'type', 'path')} == {
        key: task.row[key] for key in ('id', 'name', 'type', 'path')}


class LongFieldTask(QueryTask):
    def call(self, uri, args=None, options=None):
        if uri.endswith('getPropertyInfo'):
            self.calls.append((uri, args, options))
            return {'name': self.field, 'type': 'Real32', 'display': {'name': 'Owned value'}}
        return super().call(uri, args, options)


@pytest.mark.parametrize('version', ['2025.1'])
@pytest.mark.parametrize('key_style', ['ascii', 'escaped-unicode', 'astral'])
def test_query_pages_recover_exact_native_map_key_larger_than_one_fragment_page(tmp_path, version, key_style, monkeypatch):
    if key_style == 'astral':
        import types
        original = gateway_copy.transaction_next_command
        def windows_command(*args, **kwargs):
            actual = gateway.os
            gateway.os = types.SimpleNamespace(**{**vars(actual), 'name': 'nt'})
            try:
                return original(*args, **kwargs)
            finally:
                gateway.os = actual
        monkeypatch.setattr(gateway_copy, 'transaction_next_command', windows_command)
    task = LongFieldTask(tmp_path, version)
    task.field = 'NativeProperty' + {'ascii': 'A' * 25000, 'escaped-unicode': '声~/' * 9000, 'astral': '𝄞🎧/' * 5000}[key_style]
    task.row['notes'] += '\\quoted " /~\n🎧\t'
    task.row['@' + task.field] = 12.5
    page = task.first('--include-field', 'Owned value')
    seen = []
    while True:
        assert len(json.dumps(page, ensure_ascii=False, indent=2).encode()) <= 32 * 1024
        assert page['agent_result']['entries_encoding'] == 'json-document-fragments'
        assert list(page)[-1] == 'agent_result'
        assert page['agent_result']['page']['mutation_authority'] is False
        for entry in page['agent_result']['entries']:
            assert entry['value'].encode('utf-8').decode('utf-8') == entry['value']
        seen.extend(page['agent_result']['entries'])
        if page['agent_result']['projection_complete']:
            break
        command = page['agent_result']['next_command']
        assert len(json.dumps(command['gateway_argv']).encode()) < 512
        assert len(command['shell_command'].encode()) < 8192
        if key_style == 'astral':
            assert '-EncodedCommand' in command['shell_command']
        code, page = task.run(*command['gateway_argv'])
        assert code == 0, json.dumps(page)
    recovered = json.loads(''.join(entry['value'] for entry in seen))
    assert recovered == {'objects': [{
        'id': PROJECT_GUID, 'name': 'Sound', 'type': 'Sound', 'path': task.row['path'],
        'notes': task.row['notes'], 'properties': {task.field: 12.5}}]}
    assert all(options['return'][-1] == '@' + task.field for uri, args, options in task.calls
               if uri.endswith('object.get') and args != {'waql': 'from type Project take 1'})


@pytest.mark.parametrize('version', ['2025.1'])
def test_query_pointer_page_positions_remain_stable_when_native_object_member_order_changes(tmp_path, version):
    class ReorderedTask(QueryTask):
        def call(self, uri, args=None, options=None):
            if uri.endswith('object.get') and args != {'waql': 'from type Project take 1'}:
                self.row['parent'] = dict(reversed(tuple(self.row['parent'].items())))
            return super().call(uri, args, options)
    task = ReorderedTask(tmp_path, version)
    parent_name = 'Parent' + '声' * 16000
    task.row['parent'] = {'id': PROJECT_GUID, 'name': parent_name}
    page = task.first('--include', 'parent')
    entries = []
    while True:
        assert page['agent_result']['entries_encoding'] == 'json-pointer-entries'
        entries.extend(page['agent_result']['entries'])
        if page['agent_result']['projection_complete']:
            break
        code, page = task.run(*page['agent_result']['next_command']['gateway_argv'])
        assert code == 0, page
    assert ''.join(entry['value'] for entry in entries if entry['pointer'] == '/objects/0/parent/name') == parent_name
    assert [entry['value'] for entry in entries if entry['pointer'] == '/objects/0/parent/id'] == [PROJECT_GUID]


@pytest.mark.parametrize('version', ['2025.1'])
@pytest.mark.parametrize('change', ['result', 'session', 'field'])
def test_document_fragment_query_pages_keep_origin_and_reject_host_drift(tmp_path, version, change):
    task = LongFieldTask(tmp_path, version)
    task.field = 'NativeProperty' + 'A' * 25000
    task.row['@' + task.field] = 12.5
    first = task.first('--include-field', 'Owned value')
    assert first['agent_result']['entries_encoding'] == 'json-document-fragments'
    argv = first['agent_result']['next_command']['gateway_argv']
    before = len(task.calls)
    if change == 'result':
        task.row['@' + task.field] = 13.5
    elif change == 'session':
        task.info['sessionId'] = '{33333333-3333-3333-3333-333333333333}'
    else:
        task.row.pop('@' + task.field)
        task.field = 'NativeProperty' + 'B' * 25000
        task.row['@' + task.field] = 12.5
    code, continued = task.run(*argv)
    if change == 'session':
        assert code == 2 and continued['error_code'] == 'QUERY_RESULT_CONTINUATION_CHANGED', continued
        assert continued['details']['native_query_dispatched'] is False
        assert 'agent_result' not in continued
    else:
        assert code == 0, continued
        assert continued['native_query_dispatched'] is False
        assert continued['agent_result']['page']['native_result_sha256'] == first['agent_result']['page']['native_result_sha256']
    assert [uri for uri, _, _ in task.calls[before:]] == ['ak.wwise.core.getInfo', 'ak.wwise.core.getProjectInfo']


@pytest.mark.parametrize('version', ['2025.1'])
def test_non_utf8_native_surrogate_is_rejected_without_lossy_query_projection(tmp_path, version):
    task = QueryTask(tmp_path, version)
    task.row['notes'] = chr(0xD800)
    code, result = task.run('query-object', '--exact-id', PROJECT_GUID, '--include', 'notes')
    assert code == 2, result
    assert result['call']['error_code'] == 'RESULT_NOT_JSON'
    assert result['agent_result'] is None
    json.dumps(result, ensure_ascii=False).encode('utf-8')


def test_first_object_page_does_not_bind_data_to_a_project_loaded_during_read(tmp_path):
    class SwitchingTask(QueryTask):
        def call(self, uri, args=None, options=None):
            result = super().call(uri, args, options)
            if uri.endswith('object.get'):
                self.project = {**self.project, 'id': '{33333333-3333-3333-3333-333333333333}'}
            return result

    task = SwitchingTask(tmp_path)
    code, payload = task.run('query-object', '--exact-id', PROJECT_GUID, '--include', 'notes')
    assert code == 2 and payload['error_code'] == 'QUERY_RESULT_CONTINUATION_CHANGED', payload
    assert payload.get('agent_result') is None
    assert not list(Path(task.env['WAAPI_SKILL_STATE_DIR']).rglob('oq1-*.json'))


def test_small_object_read_survives_prompt_native_timeout_of_opening_project_probe(tmp_path):
    class PromptTimeoutTask(QueryTask):
        def call(self, uri, args=None, options=None):
            if uri.endswith('getProjectInfo'):
                self.calls.append((uri, args, options))
                raise TimeoutError('native project observation timed out promptly')
            return super().call(uri, args, options)

    task = PromptTimeoutTask(tmp_path)
    task.row['notes'] = 'small'
    code, payload = task.run('query-object', '--exact-id', PROJECT_GUID, '--include', 'notes')
    assert code == 0 and payload['agent_result'] == [task.row], payload
    assert [uri for uri, _, _ in task.calls] == [
        'ak.wwise.core.getInfo', 'ak.wwise.core.getProjectInfo', 'ak.wwise.core.object.get']
