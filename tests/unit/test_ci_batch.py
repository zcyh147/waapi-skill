"""Batch behavior through the ordinary developer launcher and real pytest."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def native_sandbox_parent():
    # Physical Console assets must not inherit pytest's arbitrary report depth.
    # TemporaryDirectory owns and cleans only this newly allocated directory.
    with tempfile.TemporaryDirectory(prefix='wb-', dir='/tmp' if os.name == 'posix' else None) as directory:
        parent = Path(directory).resolve()
        yield parent
    assert not parent.exists()


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / 'checkout'
    shutil.copytree(ROOT / 'ci', root / 'ci', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(ROOT / 'pyproject.toml', root / 'pyproject.toml')
    shutil.copy(ROOT / '.gitignore', root / '.gitignore')
    (root / 'tests/unit').mkdir(parents=True)
    (root / 'tests/support').mkdir()
    for name in ('tests/__init__.py', 'tests/support/__init__.py', 'tests/conftest.py',
                 'tests/support/exact_evidence_finalization.py', 'tests/support/test_run_result.py'):
        if (ROOT / name).exists():
            shutil.copy(ROOT / name, root / name)
    case = root / 'tests/unit/test_cases.py'
    case.write_text('def test_good():\n    assert True\n\ndef test_bad():\n    assert False, "ordinary case failure"\n')
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    subprocess.run(['git', '-C', str(root), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(root), '-c', 'user.name=Batch Test', '-c',
                    'user.email=batch@example.invalid', 'commit', '-qm', 'fixture'], check=True)
    return root


def group(name, nodes, **values):
    return {'id': name, 'mode': 'nonlive', 'version': 'none', 'host': 'none',
            'nodes': nodes, 'sources': ['tests/unit/test_cases.py'], 'depends_on': [], **values}


def test_targeted_budget_follows_failed_case_across_launchers(checkout, capsys):
    from ci.test_driver import TestDriver, TestRequest

    node = 'tests/unit/test_cases.py::test_bad'
    now = 100
    calls = []

    def child(command, *, timeout, env, **kwargs):
        nonlocal now
        calls.append(timeout)
        now += 185 if len(calls) == 1 else 115
        code = int(len(calls) == 1)
        Path(env['WAAPI_TEST_BATCH_RESULT']).write_text(json.dumps({
            'terminal': True, 'exit_code': code,
            'node_outcomes': [{'nodeid': node, 'outcome': 'FAIL' if code else 'PASS'}],
            'phase_reports': {node: {'setup': 'passed', 'call': 'failed' if code else 'passed',
                                    'teardown': 'passed'}}}))
        return subprocess.CompletedProcess(command, code)

    def launch(mode):
        driver = TestDriver(repo_root=checkout, clock=lambda: now, command_runner=child,
                            environment={'WAAPI_TEST_WORK': 'initiative/fix'})
        return driver.run(TestRequest('none', mode, (node,)))

    assert launch('nonlive') == 1
    assert launch('default') == 0
    assert launch('nonlive') != 0
    assert calls == [300, 115]
    status = capsys.readouterr()
    assert 'cases=1/10' in status.out and 'item exhausted' in status.err


def test_named_budget_rejects_new_expanded_case_in_linked_batch(checkout, tmp_path, monkeypatch):
    from ci.test_driver import TestDriver, TestRequest

    node = 'tests/unit/test_cases.py::test_good'
    work = 'initiative/repair'

    def first(command, *, env, **kwargs):
        assert 'WAAPI_TEST_WORK' not in env
        cases = [f'{node}[{i}]' for i in range(10)]
        Path(env['WAAPI_TEST_BATCH_RESULT']).write_text(json.dumps({
            'terminal': True, 'exit_code': 0,
            'node_outcomes': [{'nodeid': n, 'outcome': 'PASS'} for n in cases],
            'phase_reports': {n: dict.fromkeys(('setup', 'call', 'teardown'), 'passed') for n in cases}}))
        return subprocess.CompletedProcess(command, 0)

    driver = TestDriver(repo_root=checkout, environment={'WAAPI_TEST_WORK': work}, command_runner=first)
    assert driver.run(TestRequest('none', 'nonlive', (node,))) == 0
    other = tmp_path / 'linked'
    subprocess.run(['git', '-C', str(checkout), 'worktree', 'add', '--detach', str(other)], check=True)
    second = _parameter_cases(other, count=1)
    monkeypatch.setenv('WAAPI_TEST_WORK', work)
    monkeypatch.setenv('WAAPI_TEST_BUDGET_PRIOR', '[]')
    result = run_batch(other, tmp_path / 'second', [group('cases', [second])])
    assert not (other / 'started').exists(), result.stdout + result.stderr
    assert result.returncode == 2 and '11' in result.stderr


def test_batch_budget_refusal_allows_narrowed_previous_selection(checkout, tmp_path):
    with (checkout / '.gitignore').open('a') as stream:
        stream.write('\n/started\n')
    node = _parameter_cases(checkout)
    root = tmp_path / 'excess'
    result = run_batch(checkout, root, [group('cases', [node])])
    assert result.returncode == 2 and not (checkout / 'started').exists()
    prior = root / 'summary.json'
    row, = json.loads(prior.read_bytes())['groups']
    assert row['outcome'] == 'BLOCKED' and row['execution_state'] == 'NOT_STARTED'
    assert not row['executed'] and not row['result']
    selection = Path(row['selection_failure']['artifact'])
    proof = selection.read_bytes()
    assert json.loads(proof)['phase_reports'] == {}
    retry = run_batch(checkout, tmp_path / 'retry', [group('cases', [node + '[10]'])],
                      previous=str(prior))
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert (checkout / 'started').exists() and selection.read_bytes() == proof


def test_targeted_interruption_and_timeout_stop_for_initiative_review(checkout, capsys):
    from ci.test_driver import TestDriver, TestRequest

    good, bad = ('tests/unit/test_cases.py::test_' + name for name in ('good', 'bad'))
    now = 0
    calls = []

    def child(command, *, env, timeout, **kwargs):
        nonlocal now
        calls.append(timeout)
        if len(calls) == 1:
            now += 25
            Path(env['WAAPI_TEST_BATCH_RESULT']).write_text(json.dumps({
                'terminal': False, 'node_outcomes': [
                    {'nodeid': good, 'outcome': 'PASS'}, {'nodeid': bad, 'outcome': 'BLOCKED'}]}))
            raise KeyboardInterrupt
        now += timeout
        raise subprocess.TimeoutExpired(command, timeout)

    def launch(item, *cases):
        driver = TestDriver(repo_root=checkout, clock=lambda: now, command_runner=child,
                            environment={'WAAPI_TEST_WORK': 'initiative/' + item})
        return driver.run(TestRequest('none', 'default', cases))

    assert launch('repair', good, bad) == 130
    status = capsys.readouterr()
    assert good in status.out and 'PASS' in status.out and bad in status.out and 'BLOCKED' in status.out
    assert launch('repair', bad) == 124
    for i in range(5):
        assert launch(f'other-{i}', bad) == 124
    assert launch('unstarted', bad) != 0
    assert calls == [300, 275, 300, 300, 300, 300, 300]
    assert 'initiative review' in capsys.readouterr().err


def test_budget_preserves_skipped_and_unstarted_batch_cases(checkout, tmp_path):
    from ci.test_driver import TestDriver, TestRequest

    node = 'tests/unit/test_cases.py::test_good'
    now = 0

    def child(command, *, env, **kwargs):
        nonlocal now
        assert now == 0
        now += 300
        Path(env['WAAPI_TEST_BATCH_RESULT']).write_text(json.dumps({
            'terminal': True, 'exit_code': 0, 'node_outcomes': [{'nodeid': node, 'outcome': 'SKIP'}],
            'phase_reports': {node: {'setup': 'skipped', 'teardown': 'passed'}}}))
        return subprocess.CompletedProcess(command, 0)

    def attempt(name):
        plan = tmp_path / (name + '.json')
        root = tmp_path / name
        plan.write_text(json.dumps({'contract': 'waapi-skill.test-batch/v1', 'root': str(root),
                                    'groups': [group(name, [node])]}))
        driver = TestDriver(repo_root=checkout, clock=lambda: now, command_runner=child,
                            environment={'WAAPI_TEST_WORK': 'initiative/repair'})
        assert driver.run(TestRequest('none', 'batch', (), plan)) != 0
        return json.loads((root / 'summary.json').read_bytes())['groups'][0]

    first = attempt('initial')
    assert first['outcome'] == 'BLOCKED' and first['node_outcomes'] == [{'nodeid': node, 'outcome': 'SKIP'}]
    second = attempt('renamed')
    assert not second['executed'] and second['execution_state'] == 'NOT_STARTED'


def _parameter_cases(checkout, count=11):
    (checkout / 'tests/unit/test_cases.py').write_text(
        'import pytest\nfrom pathlib import Path\n'
        '@pytest.fixture(autouse=True)\ndef mark_setup():\n'
        '    Path("started").touch()\n'
        'def test_first(): pass\n'
        f'@pytest.mark.parametrize("case", range({count}))\n'
        'def test_many(case):\n    assert case == 10\n')
    return 'tests/unit/test_cases.py::test_many'


def test_targeted_expansion_is_bounded_before_setup_and_ids_are_discoverable(checkout):
    node = _parameter_cases(checkout)
    def launch(*args, **environment):
        return subprocess.run([sys.executable, 'ci/test_driver.py', '--mode', 'default', '--', *args, '-q'],
            cwd=checkout, env={**os.environ, 'PYTHONPATH': str(ROOT / 'skills/waapi-skill'), **environment},
            text=True, capture_output=True, timeout=15)

    excess = launch(node, '-x')
    assert not (checkout / 'started').exists(), excess.stdout + excess.stderr
    assert excess.returncode != 0 and '10' in excess.stderr
    collected = launch(node, '--collect-only')
    assert collected.returncode == 0 and node + '[10]' in collected.stdout
    assert launch(node, '-k', 'no_match').returncode != 0
    assert not (checkout / 'started').exists()
    one = launch(node + '[10]', PYTEST_ADDOPTS=node + '[1]', PYTEST_PLUGINS='unexpected_plugin')
    assert one.returncode == 0 and '1 passed' in one.stdout, one.stdout + one.stderr
    assert (checkout / 'started').is_file()


def run_batch(checkout, root, groups, **values):
    plan = root.with_suffix('.plan.json')
    plan.write_text(json.dumps({'contract': 'waapi-skill.test-batch/v1',
        'root': str(root), 'groups': groups, **values}))
    env = {**os.environ, 'WAAPI_TEST_PYTHON': sys.executable,
           'PYTHONPATH': str(ROOT / 'skills/waapi-skill'), 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'}
    env.pop('PYTEST_ADDOPTS', None)
    launcher = (['cmd.exe', '/d', '/c', str(checkout / 'ci/test.bat')] if os.name == 'nt'
                else ['bash', str(checkout / 'ci/test.sh')])
    result = subprocess.run([*launcher, '--batch-plan', str(plan)],
        cwd=checkout, env=env, text=True, capture_output=True, timeout=90)
    (root.parent / (root.name + '.stdout')).write_text(result.stdout)
    (root.parent / (root.name + '.stderr')).write_text(result.stderr)
    return result


def test_public_batch_keeps_independent_outcomes_and_deduplicates(checkout, tmp_path):
    node = 'tests/unit/test_cases.py::'
    root = tmp_path / 'durable-first'
    result = run_batch(checkout, root, [group('cases', [node + 'test_good', node + 'test_bad', node + 'test_good'])])
    assert result.returncode == 1, result.stdout + result.stderr
    summary = json.loads((root / 'summary.json').read_bytes())
    assert summary['outcome'] == 'FAIL'
    assert summary['groups'][0]['node_outcomes'] == [
        {'nodeid': node + 'test_good', 'outcome': 'PASS'},
        {'nodeid': node + 'test_bad', 'outcome': 'FAIL'}]
    assert summary['groups'][0]['failure_layer'] == 'case'
    assert summary['rerun'] == [{'group': 'cases', 'nodes': [node + 'test_bad'], 'reason': 'failed'}]
    receipt = json.loads((root / 'groups/cases/result.json').read_bytes())
    assert receipt['terminal'] is True and receipt['duplicates_removed'] == 1
    assert 'ordinary case failure' in result.stdout


def test_batch_requires_each_selector_after_marker_filter(checkout, tmp_path):
    node = _parameter_cases(checkout, count=1)
    with (checkout / 'tests/unit/test_cases.py').open('a') as stream:
        stream.write('@pytest.mark.live\ndef test_live(): pass\n')
    result = run_batch(checkout, tmp_path / 'filtered', [group('cases', [
        node.replace('test_many', 'test_first'), node.replace('test_many', 'test_live')])])
    assert not (checkout / 'started').exists(), result.stdout + result.stderr
    assert result.returncode == 2 and 'selector' in result.stderr


def test_batch_rejects_smaller_expansion_after_union_probe(checkout, tmp_path):
    node = _parameter_cases(checkout, count=2)
    case = checkout / 'tests/unit/test_cases.py'
    case.write_text('import sys\n' + case.read_text().replace(
        'range(2)', 'range(2 if "--collect-only" in sys.argv else 1)'))
    result = run_batch(checkout, tmp_path / 'shrink', [group('many', [node]),
        group('other', [node.replace('test_many', 'test_first')])])
    assert not (checkout / 'started').exists(), result.stdout + result.stderr
    assert result.returncode == 2 and 'selection changed' in result.stderr


def test_batch_checks_the_expanded_union_before_any_group_starts(checkout, tmp_path):
    node = _parameter_cases(checkout, count=10)
    root = tmp_path / 'excess'
    result = run_batch(checkout, root, [group('first', ['tests/unit/test_cases.py::test_first']),
                                       group('second', [node])])
    assert result.returncode == 2, result.stdout + result.stderr
    assert not (checkout / 'started').exists()
    summary = json.loads((root / 'summary.json').read_bytes())
    assert summary['outcome'] == 'BLOCKED' and summary['groups'] == []
    assert '10' in result.stderr + result.stdout


@pytest.mark.parametrize('source_ready,sandbox_kind', [(True, 'short'), (True, 'overlong'), (False, 'short')])
def test_public_native_plan_without_pythonpath_records_prelaunch_failure(tmp_path, native_sandbox_parent, source_ready, sandbox_kind):
    """The actual launcher fingerprints a private project before blocked preflight."""
    from ci.test_batch import CONSOLE_NODE
    project = tmp_path / 'source/SampleProject.wproj'
    if source_ready:
        project.parent.mkdir()
        project.write_text('<Project/>')
    launched = tmp_path / 'unexpected-console-launch'
    console = tmp_path / 'fake-console'
    console.write_text('#!/bin/sh\ntouch "' + str(launched) + '"\nexit 99\n')
    console.chmod(0o755)
    config = tmp_path / 'live-config.json'
    sandbox_parent = native_sandbox_parent / ('s' if sandbox_kind == 'short' else 'x' * 150)
    config.write_text(json.dumps({'versions': {'2025.1': {
        'sample_project': str(project), 'wwise_console': str(console),
        'sandbox_root': str(sandbox_parent)}}}))
    root = tmp_path / ('durable-report-' + 'd' * 80) / ('retained-evidence-' + 'e' * 50) / 'prelaunch-failure'
    plan = tmp_path / 'native.plan.json'
    plan.write_text(json.dumps({'contract': 'waapi-skill.test-batch/v1', 'root': str(root),
        'groups': [group('native', [CONSOLE_NODE], mode='destructive', version='2025.1',
                         host='wwise-console', sources=[CONSOLE_NODE.split('::')[0]])],
        'preflight_evidence': {'artifact': str(tmp_path / 'deliberately-absent-preflight.json'),
                               'sha256': '0' * 64}}))
    env = {k: v for k, v in os.environ.items() if k not in {
        'PYTHONPATH', 'PYTEST_ADDOPTS', 'WWISE_CONSOLE', 'WWISE_SAMPLE_PROJECT_PATH',
        'WWISE_SANDBOX_ROOT'}}
    env.update(WAAPI_TEST_PYTHON=sys.executable, WWISE_TEST_CONFIG=str(config),
               PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
    launcher = (['cmd.exe', '/d', '/c', str(ROOT / 'ci/test.bat')] if os.name == 'nt'
                else ['bash', str(ROOT / 'ci/test.sh')])
    result = subprocess.run([*launcher, '--batch-plan', str(plan)], cwd=ROOT, env=env,
                            text=True, capture_output=True, timeout=30)
    (tmp_path / 'launcher.stdout').write_text(result.stdout)
    (tmp_path / 'launcher.stderr').write_text(result.stderr)
    assert result.returncode == 2, result.stdout + result.stderr
    summary = json.loads((root / 'summary.json').read_bytes())
    assert summary['contract'] == 'waapi-skill.test-batch/v1'
    assert summary['outcome'] == 'BLOCKED' and summary['groups'] == []
    assert not (root / 'dispatch.json').exists() and not (root / 'groups').exists()
    assert not launched.exists() and 'Traceback' not in result.stderr
    if source_ready and sandbox_kind == 'short':
        # Known SHA256 of b'SampleProject.wproj\0<Project/>\0', independent of the helper.
        assert summary['source_identity']['native_scopes']['native']['source_hash'] == (
            '7f412d5aaba6050d2f5ec9b358df2295c3388463974f156105a853006fe8dab6')
        assert 'deliberately-absent-preflight' in summary['error']
        scope = summary['source_identity']['native_scopes']['native']
        assert scope['sandbox_root'] == str(sandbox_parent)
        assert scope['native_path_budget']['utf16_units_including_nul'] <= 260
        assert not Path(scope['sandbox_root']).is_relative_to(root)
        # The ordinary lifecycle still owns unique copies and their cleanup;
        # this exercises only copy/metadata helpers, without launching Wwise.
        from tests.destructive.support.sandbox_fixture import prepare_sample_project_sandbox, cleanup_sandbox
        lifecycle_env = {**env, 'WWISE_VERSION': '2025.1', 'WWISE_LIVE': '1',
            'WWISE_CONSOLE': str(console), 'WWISE_SAMPLE_PROJECT_PATH': str(project),
            'WWISE_SANDBOX_ROOT': scope['sandbox_root']}
        before = project.stat().st_mtime_ns
        copies = [prepare_sample_project_sandbox(lifecycle_env,
            sandbox_root=sandbox_parent / ('gateway-workflows-' + uuid.uuid4().hex))
            for _ in range(2)]
        assert copies[0].sandbox_path != copies[1].sandbox_path
        for sandbox in copies:
            assert sandbox.sandbox_path.is_relative_to(sandbox_parent)
            assert sandbox.metadata.source_path == str(project)
            assert sandbox.metadata.source_hash.digest == scope['source_hash']
            cleanup_sandbox(sandbox)
            assert sandbox.metadata.keep_decision == 'deleted' and not sandbox.sandbox_path.exists()
        assert project.stat().st_mtime_ns == before and project.read_text() == '<Project/>'
    elif source_ready:
        assert 'source_identity' not in summary and '260' in summary['error']
        assert 'path' in summary['error'] and not sandbox_parent.exists()
    else:
        assert 'source_identity' not in summary and 'source' in summary['error']


def test_ordinary_failure_blocks_dependents_but_collects_independent_groups(checkout, tmp_path):
    node = 'tests/unit/test_cases.py::'
    root = tmp_path / 'dependency-batch'
    result = run_batch(checkout, root, [group('failed', [node + 'test_bad']),
        group('dependent', [node + 'test_good'], depends_on=['failed']),
        group('independent', [node + 'test_good'])])
    assert result.returncode == 1, result.stdout + result.stderr
    summary = json.loads((root / 'summary.json').read_bytes())
    assert [row['outcome'] for row in summary['groups']] == ['FAIL', 'BLOCKED', 'PASS']
    assert summary['groups'][1]['failure_layer'] == 'prerequisite'
    assert summary['groups'][2]['node_outcomes'][0]['outcome'] == 'PASS'
    assert summary['rerun'] == [
        {'group': 'failed', 'nodes': [node + 'test_bad'], 'reason': 'failed'},
        {'group': 'dependent', 'nodes': [node + 'test_good'], 'reason': 'prerequisite'}]
    assert not (root / 'groups/dependent/result.json').exists()


def test_existing_root_is_preserved_and_unknown_dependencies_never_dispatch(checkout, tmp_path):
    node = 'tests/unit/test_cases.py::test_good'
    root = tmp_path / 'retained'
    assert run_batch(checkout, root, [group('one', [node])]).returncode == 0
    before = (root / 'summary.json').read_bytes()
    assert run_batch(checkout, root, [group('one', [node])]).returncode == 2
    assert (root / 'summary.json').read_bytes() == before
    invalid = tmp_path / 'unknown-dependency'
    result = run_batch(checkout, invalid, [group('one', [node], depends_on=['missing'])])
    assert result.returncode == 2
    assert not (invalid / 'groups/one/result.json').exists()
    assert 'missing' in result.stdout + result.stderr


@pytest.mark.parametrize('fault', ['source', 'finalizer'])
def test_systemic_fault_stops_later_independent_groups(checkout, tmp_path, fault):
    case = checkout / 'tests/unit/test_cases.py'
    case.write_text(case.read_text() + '\n\ndef test_fault(request):\n' + (
        '    from pathlib import Path\n    Path("mechanism.py").write_text("changed")\n' if fault == 'source' else
        '    from tests.support.exact_evidence_finalization import register_exact_evidence_finalizer\n'
        '    def fail(phases):\n        raise RuntimeError("controlled evidence writer fault")\n'
        '    register_exact_evidence_finalizer(request.node, fail)\n'))
    (checkout / 'mechanism.py').write_text('original')
    root = tmp_path / ('systemic-' + fault)
    prefix = 'tests/unit/test_cases.py::'
    result = run_batch(checkout, root, [group('fault', [prefix + 'test_fault'], sources=['mechanism.py']),
        group('later', [prefix + 'test_good'])])
    assert result.returncode == 2, result.stdout + result.stderr
    summary = json.loads((root / 'summary.json').read_bytes())
    assert summary['groups'][0]['failure_layer'] == ('source' if fault == 'source' else 'framework')
    assert summary['groups'][1]['outcome'] == 'BLOCKED'
    assert not (root / 'groups/later/result.json').exists()


def test_rerun_keeps_original_pass_and_runs_failed_plus_affected_callers(checkout, tmp_path):
    case = checkout / 'tests/unit/test_cases.py'
    case.write_text('from pathlib import Path\ndef test_good():\n    assert True\n'
                    'def test_bad():\n    assert Path("bad.txt").read_text() == "fixed"\n')
    (checkout / 'bad.txt').write_text('broken')
    (checkout / 'good.txt').write_text('stable')
    prefix = 'tests/unit/test_cases.py::'
    groups = [group('repair', [prefix + 'test_bad'], sources=['bad.txt']),
        group('caller', [prefix + 'test_good'], depends_on=['repair'], sources=['good.txt']),
        group('unchanged', [prefix + 'test_good'], sources=['good.txt'])]
    first = tmp_path / 'first'
    assert run_batch(checkout, first, groups).returncode == 1
    original = (first / 'groups/unchanged/result.json').read_bytes()
    (checkout / 'bad.txt').write_text('fixed')
    second = tmp_path / 'repaired'
    result = run_batch(checkout, second, groups, previous=str(first / 'summary.json'))
    assert result.returncode == 0, result.stdout + result.stderr
    summary = json.loads((second / 'summary.json').read_bytes())
    assert [r['outcome'] for r in summary['groups']] == ['PASS', 'PASS', 'REUSED']
    assert [r['id'] for r in summary['groups'] if r['executed']] == ['repair', 'caller']
    assert not (second / 'groups/unchanged/result.json').exists()
    assert (first / 'groups/unchanged/result.json').read_bytes() == original
    assert summary['groups'][2]['original_result']['artifact'] == str(first / 'groups/unchanged/result.json')
    assert summary['rerun'] == []


def test_unknown_change_blocks_reuse_and_explicit_irrelevance_keeps_original(checkout, tmp_path):
    groups = [group('one', ['tests/unit/test_cases.py::test_good'])]
    first = tmp_path / 'first'
    assert run_batch(checkout, first, groups).returncode == 0
    (checkout / 'review-notes.md').write_text('unrelated notes')
    unknown = tmp_path / 'unknown'
    result = run_batch(checkout, unknown, groups, previous=str(first / 'summary.json'))
    assert result.returncode == 2, result.stdout + result.stderr
    summary = json.loads((unknown / 'summary.json').read_bytes())
    assert summary['unknown_impact'] == ['review-notes.md']
    assert not (unknown / 'groups/one/result.json').exists()
    relevant = tmp_path / 'reviewed'
    result = run_batch(checkout, relevant, groups, previous=str(first / 'summary.json'),
        irrelevant_changes={'review-notes.md': 'Only maintainer notes; no runtime or fixture dependency.'})
    assert result.returncode == 0, result.stdout + result.stderr
    row, = json.loads((relevant / 'summary.json').read_bytes())['groups']
    assert row['outcome'] == 'REUSED' and row['executed'] is False


def test_partial_rerun_retains_passes_in_same_group_and_missing_evidence_blocks(checkout, tmp_path):
    case = checkout / 'tests/unit/test_cases.py'
    case.write_text('import os\ndef test_good():\n    assert True\ndef test_bad():\n    assert os.getenv("BATCH_REPAIRED") == "yes"\n')
    prefix = 'tests/unit/test_cases.py::'
    groups = [group('one', [prefix + 'test_good', prefix + 'test_bad'])]
    first = tmp_path / 'first'
    assert run_batch(checkout, first, groups).returncode == 1
    # Repair here substitutes an external prerequisite, leaving test sources
    # fixed so only the failed node should run in the next frozen batch.
    previous = os.environ.get('BATCH_REPAIRED')
    os.environ['BATCH_REPAIRED'] = 'yes'
    try:
        second = tmp_path / 'second'
        result = run_batch(checkout, second, groups, previous=str(first / 'summary.json'))
    finally:
        if previous is None:
            os.environ.pop('BATCH_REPAIRED', None)
        else:
            os.environ['BATCH_REPAIRED'] = previous
    assert result.returncode == 0, result.stdout + result.stderr
    row, = json.loads((second / 'summary.json').read_bytes())['groups']
    assert row['selection'] == [prefix + 'test_bad']
    assert row['node_outcomes'] == [{'nodeid': prefix + 'test_good', 'outcome': 'PASS'},
                                    {'nodeid': prefix + 'test_bad', 'outcome': 'PASS'}]
    assert row['node_results'][prefix + 'test_good']['artifact'] == str(first / 'groups/one/result.json')
    (first / 'groups/one/result.json').unlink()
    third = tmp_path / 'third'
    assert run_batch(checkout, third, groups, previous=str(second / 'summary.json')).returncode == 2
    assert not (third / 'groups/one/result.json').exists()


@pytest.mark.parametrize('unsafe', [False, True])
def test_five_native_lanes_use_existing_preflight_and_authoritative_cleanup(checkout, tmp_path, native_sandbox_parent, unsafe):
    from ci.test_driver import main, SUPPORTED_VERSIONS, WWISE_BUILDS
    from tests.destructive.support.category_evidence import build_category_evidence_record
    native = 'tests/destructive/test_gateway_workflow_transaction_matrix.py::test_console_owned_runtime_read_batch'
    (checkout / 'tests/destructive').mkdir()
    shutil.copy(ROOT / native.split('::')[0], checkout / native.split('::')[0])
    # Only the child-process boundary is substituted. The developer driver,
    # readiness checks, finite selection, category writer and result reader run.
    prefix = 'tests/unit/test_console_runtime_read_batch.py::'
    grouped = prefix + 'test_grouped_console_reads_reach_final_writer_at_one_numeric_position'
    meter = 'tests/unit/test_meter_runtime_read_evidence.py::test_meter_cardinality_and_missing_notes_survive_retained_pages'
    expected_preflight = [
        *(f'{grouped}[{v}]' for v in ('2021.1', '2022.1', '2023.1', '2024.1', '2025.1')),
        prefix + 'test_grouped_reader_failure_preserves_sibling_facts_after_final_cleanup[invalid-busses-busses]',
        prefix + 'test_grouped_shared_failure_stops_dependents_and_cleanup_cannot_create_pass[cleanup]',
        meter,
    ]
    for test_file in {node.split('::')[0] for node in expected_preflight}:
        shutil.copy(ROOT / test_file, checkout / test_file)
    collector = 'tests/destructive/support/console_profiler_probe.py'
    (checkout / 'tests/destructive/support').mkdir()
    shutil.copy(ROOT / collector, checkout / collector)
    configs = {}
    index = checkout / 'skills/waapi-skill/resources/native-catalog/index.json'
    index.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / 'skills/waapi-skill/resources/native-catalog/index.json', index)
    for version in SUPPORTED_VERSIONS:
        source = tmp_path / ('source-' + version); source.mkdir()
        project = source / 'SampleProject.wproj'; project.write_text('<Project WwiseVersion="' + version + '"/>')
        console = source / 'WwiseConsole'; console.write_text('fake external process boundary')
        console.chmod(0o755)
        configs[version] = {'wwise_console': str(console), 'sample_project': str(project),
                            'sandbox_root': str(native_sandbox_parent / ('s-' + version))}
        catalog = 'skills/waapi-skill/resources/native-catalog/' + version + '/wwise-console.json'
        (checkout / catalog).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / catalog, checkout / catalog)
    config = tmp_path / 'live-environment.json'; config.write_text(json.dumps({'versions': configs}))
    root = tmp_path / 'five-native-lanes'
    groups = [group('native-' + v[:4], [native], mode='destructive', version=v,
                    host='wwise-console', sources=[collector]) for v in SUPPORTED_VERSIONS]
    plan = tmp_path / 'native.plan.json'; plan.write_text(json.dumps({
        'contract': 'waapi-skill.test-batch/v1', 'root': str(root), 'groups': groups}))
    order = []
    report_fault = {'enabled': False}
    def external(command, **options):
        env = options['env']; version = env.get('WWISE_VERSION', 'none')
        order.append(version)
        args = list(command); nodes = [n for n in args if n.startswith('tests/')]
        if version == 'none':
            assert nodes == expected_preflight
        failed = version == '2022.1'; code = int(failed)
        path = Path(env['WAAPI_TEST_BATCH_RESULT']); path.parent.mkdir(parents=True, exist_ok=True)
        phases = {n: {'setup': 'passed', 'call': 'failed' if failed else 'passed', 'teardown': 'passed'} for n in nodes}
        path.write_text(json.dumps({'terminal': True, 'exit_code': code, 'duplicates_removed': 0,
            'node_outcomes': [{'nodeid': n, 'outcome': 'FAIL' if failed else 'PASS'} for n in nodes],
            'phase_reports': phases, 'batch_context': json.loads(env['WAAPI_TEST_BATCH_CONTEXT'])}))
        if version != 'none':
            assert env['WWISE_SANDBOX_ROOT'] == configs[version]['sandbox_root']
            outcome = 'FAIL' if failed else 'PASS'
            quarantine = path.parent / 'quarantine'; quarantine.mkdir()
            report = path.parent / 'observation.json'; report.write_text(json.dumps({'cleanup': {'complete': True}}))
            year, major, minor, build = map(int, WWISE_BUILDS[version].split('.'))
            candidate = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=checkout, text=True).strip()
            record = build_category_evidence_record(repo_root=checkout, candidate=candidate, version=version,
                host={'is_command_line': True, 'version': {'year': year, 'major': major, 'minor': minor, 'build': build}},
                categories=[{'category': 'console-runtime-read-batch', 'status': 'blocked' if failed else 'PASS',
                    'verifier_strength': 'fake scheduling boundary', 'observation_path': str(report),
                    'observation_sha256': __import__('hashlib').sha256(report.read_bytes()).hexdigest()}],
                source={'hash_before': 'a' * 64, 'hash_after': 'b' * 64 if unsafe and failed else 'a' * 64,
                    'mtime_before_ns': 1, 'mtime_after_ns': 1, 'project': env['WWISE_SAMPLE_PROJECT_PATH']},
                residual_state={'sandbox': 'quarantined' if failed else 'deleted', 'quarantine_path': str(quarantine),
                    'process_cleanup': 'cleaned', 'residual_processes': []},
                invocation={'selected_test_nodeids': nodes, 'node_outcomes': [{'nodeid': n, 'outcome': outcome} for n in nodes],
                    'started_at_unix_ns': 1, 'finished_at_unix_ns': 2, 'phase': 'final', 'outcome': outcome}, transactions=[])
            Path(env['WWISE_CATEGORY_EVIDENCE_PATH']).write_text(json.dumps(record) + '\n')
            if report_fault['enabled']:
                (path.parents[2] / 'summary.pending').mkdir()
        return subprocess.CompletedProcess(command, code)
    code = main(['--batch-plan', str(plan)], repo_root=checkout, python_executable=sys.executable,
        command_runner=external, environment={**os.environ, 'WWISE_TEST_CONFIG': str(config),
        'PYTEST_ADDOPTS': '-x', 'PYTEST_PLUGINS': 'unrelated-plugin'})
    assert code == (2 if unsafe else 1)
    assert order == ['none', *SUPPORTED_VERSIONS[:2 if unsafe else 5]]
    summary = json.loads((root / 'summary.json').read_bytes())
    assert summary['groups'][0]['id'] == 'collector-preflight'
    assert all(scope['native_path_budget']['utf16_units_including_nul'] <= 260
               for scope in summary['source_identity']['native_scopes'].values())
    assert summary['groups'][2]['failure_layer'] == ('evidence' if unsafe else 'case')
    assert summary['groups'][-1]['outcome'] == ('BLOCKED' if unsafe else 'PASS')
    if not unsafe:
        import hashlib
        # The existing consumer proofs remain valid after a separately tested
        # batch-wrapper edit. Reuse references them, without repackaging them.
        helper = checkout / 'ci/test_batch.py'
        helper.write_text(helper.read_text() + '\n# Wrapper-only successor\n')
        original = root / 'summary.json'
        successor = tmp_path / 'native-with-retained-preflight'
        plan.write_text(json.dumps({'contract': 'waapi-skill.test-batch/v1', 'root': str(successor),
            'groups': [groups[-1]], 'preflight_evidence': {'artifact': str(original),
                'sha256': hashlib.sha256(original.read_bytes()).hexdigest()}}))
        order.clear()
        assert main(['--batch-plan', str(plan)], repo_root=checkout, python_executable=sys.executable,
            command_runner=external, environment={**os.environ, 'WWISE_TEST_CONFIG': str(config)}) == 0
        assert order == ['2025.1']
        reused = json.loads((successor / 'summary.json').read_bytes())['groups'][0]
        assert reused['outcome'] == 'REUSED' and reused['executed'] is False
        assert reused['original_result']['artifact'] == str(root / 'groups/collector-preflight/result.json')
        native_plan = json.loads(plan.read_bytes())
        # A complete summary cannot replace a missing node in the original
        # terminal receipt, even when both file digests match.
        incomplete = tmp_path / 'incomplete-result.json'
        receipt = json.loads(Path(reused['original_result']['artifact']).read_bytes())
        receipt['node_outcomes'] = [row for row in receipt['node_outcomes'] if row['nodeid'] != meter]
        del receipt['phase_reports'][meter]
        incomplete.write_text(json.dumps(receipt))
        partial = tmp_path / 'incomplete-summary.json'
        summary['groups'][0]['node_results'][meter] = {
            'artifact': str(incomplete), 'sha256': hashlib.sha256(incomplete.read_bytes()).hexdigest()}
        partial.write_text(json.dumps(summary))
        plan.write_text(json.dumps({**native_plan, 'root': str(tmp_path / 'incomplete-preflight'),
            'preflight_evidence': {'artifact': str(partial), 'sha256': hashlib.sha256(partial.read_bytes()).hexdigest()}}))
        order.clear()
        assert main(['--batch-plan', str(plan)], repo_root=checkout, python_executable=sys.executable,
            command_runner=external, environment={**os.environ, 'WWISE_TEST_CONFIG': str(config)}) == 2
        assert order == []
        native_plan['previous'] = str(successor / 'summary.json')
        native_plan['root'] = str(tmp_path / 'unchanged-native')
        plan.write_text(json.dumps(native_plan)); order.clear()
        assert main(['--batch-plan', str(plan)], repo_root=checkout, python_executable=sys.executable,
            command_runner=external, environment={**os.environ, 'WWISE_TEST_CONFIG': str(config)}) == 0
        assert order == []
        # Report recovery also reopens native finalizer/cleanup evidence and
        # requires no current native environment or child process.
        report_fault['enabled'] = True
        failed_report_root = tmp_path / 'native-report-failed'
        plan.write_text(json.dumps({'contract': 'waapi-skill.test-batch/v1',
            'root': str(failed_report_root), 'groups': [groups[-1]]}))
        assert main(['--batch-plan', str(plan)], repo_root=checkout, python_executable=sys.executable,
            command_runner=external, environment={**os.environ, 'WWISE_TEST_CONFIG': str(config)}) == 2
        assert (failed_report_root / 'groups/native-2025/completion.json').is_file()
        recovery = {'contract': 'waapi-skill.test-batch/v1',
            'root': str(tmp_path / 'native-report-recovered'), 'groups': [groups[-1]],
            'recover_from': str(failed_report_root / 'summary.json')}
        plan.write_text(json.dumps(recovery)); order.clear()
        assert main(['--batch-plan', str(plan)], repo_root=checkout, python_executable=sys.executable,
            command_runner=external, environment={}) == 0
        assert order == []
        category = failed_report_root / 'groups/native-2025/category.jsonl'
        row = json.loads(category.read_text()); row['residual_state']['process_cleanup'] = 'unknown'
        category.write_text(json.dumps(row) + '\n')
        completion_path = failed_report_root / 'groups/native-2025/completion.json'
        completion = json.loads(completion_path.read_bytes())
        completion['row']['native_result']['sha256'] = hashlib.sha256(category.read_bytes()).hexdigest()
        completion_path.write_text(json.dumps(completion))
        recovery['root'] = str(tmp_path / 'unsafe-native-report')
        plan.write_text(json.dumps(recovery))
        assert main(['--batch-plan', str(plan)], repo_root=checkout, python_executable=sys.executable,
            command_runner=external, environment={}) == 2
        assert order == []
        report_fault['enabled'] = False
        # A different source fixture is a meaningful native dependency even
        # when the selected test node and Git candidate are unchanged.
        project = Path(configs['2025.1']['sample_project'])
        project.write_text(project.read_text() + '\n<!-- fixture changed -->')
        native_plan['root'] = str(tmp_path / 'changed-native-fixture')
        plan.write_text(json.dumps(native_plan)); order.clear()
        assert main(['--batch-plan', str(plan)], repo_root=checkout, python_executable=sys.executable,
            command_runner=external, environment={**os.environ, 'WWISE_TEST_CONFIG': str(config)}) == 0
        assert order == ['2025.1']
        collector_path = checkout / collector
        collector_path.write_text(collector_path.read_text() + '\n# Collector changed\n')
        native_plan['root'] = str(tmp_path / 'changed-consumer')
        plan.write_text(json.dumps(native_plan)); order.clear()
        assert main(['--batch-plan', str(plan)], repo_root=checkout, python_executable=sys.executable,
            command_runner=external, environment={**os.environ, 'WWISE_TEST_CONFIG': str(config)}) == 2
        assert order == []


def test_evidence_survives_later_default_pytest_retention_cycles(checkout, tmp_path):
    (checkout / 'tests/unit/test_cases.py').write_text(
        'import json\ndef test_good(tmp_path):\n'
        '    (tmp_path / "evidence.json").write_text(json.dumps({"business_value": 42}))\n')
    root = tmp_path / 'durable-evidence'
    result = run_batch(checkout, root, [group('one', ['tests/unit/test_cases.py::test_good'])])
    assert result.returncode == 0, result.stdout + result.stderr
    original, = (root / 'groups/one/pytest').rglob('evidence.json')
    before = original.read_bytes()
    default_root = tmp_path / 'default-temps'; default_root.mkdir()
    environment = {**os.environ, 'TMPDIR': str(default_root), 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
        'PYTHONPATH': str(ROOT / 'skills/waapi-skill')}
    environment.pop('WAAPI_TEST_BATCH_RESULT', None)
    for _ in range(4):
        completed = subprocess.run([sys.executable, '-m', 'pytest', 'tests/unit/test_cases.py::test_good',
            '-o', 'addopts=', '-q'], cwd=checkout, env=environment, capture_output=True, text=True, timeout=30)
        assert completed.returncode == 0, completed.stdout + completed.stderr
    assert original.read_bytes() == before
    assert json.loads(original.read_bytes()) == {'business_value': 42}


def test_same_frozen_selection_is_not_executed_again_for_another_group(checkout, tmp_path):
    node = 'tests/unit/test_cases.py::test_good'
    root = tmp_path / 'duplicate-groups'
    result = run_batch(checkout, root, [group('ticket-a', [node]), group('ticket-b', [node])])
    assert result.returncode == 0, result.stdout + result.stderr
    rows = json.loads((root / 'summary.json').read_bytes())['groups']
    assert [r['outcome'] for r in rows] == ['PASS', 'REUSED']
    assert rows[1]['executed'] is False
    assert not (root / 'groups/ticket-b/result.json').exists()
    assert rows[1]['original_result'] == rows[0]['result']


def test_abrupt_child_exit_retains_completed_phase_records_and_stops(checkout, tmp_path):
    case = checkout / 'tests/unit/test_cases.py'
    case.write_text(case.read_text() + '\ndef test_exit():\n    import os\n    os._exit(2)\n')
    prefix = 'tests/unit/test_cases.py::'
    root = tmp_path / 'abrupt'
    result = run_batch(checkout, root, [group('abrupt', [prefix + 'test_good', prefix + 'test_exit']),
        group('later', [prefix + 'test_good'])])
    assert result.returncode == 2, result.stdout + result.stderr
    partial = json.loads((root / 'groups/abrupt/result.json').read_bytes())
    assert partial['terminal'] is False
    assert partial['phase_reports'][prefix + 'test_good'] == dict.fromkeys(('setup', 'call', 'teardown'), 'passed')
    assert not (root / 'groups/later/result.json').exists()
    assert json.loads((root / 'summary.json').read_bytes())['outcome'] == 'BLOCKED'


@pytest.mark.parametrize('damage', ['missing', 'changed', 'nonterminal', 'source-context', 'valid'])
def test_partial_repair_reopens_every_retained_pass_before_dispatch(checkout, tmp_path, monkeypatch, damage):
    import hashlib
    counter = tmp_path / 'invocations.jsonl'
    monkeypatch.setenv('BATCH_COUNTER', str(counter))
    monkeypatch.delenv('BATCH_REPAIRED', raising=False)
    case = checkout / 'tests/unit/test_cases.py'
    case.write_text('import os\nfrom pathlib import Path\n'
        'def record(name):\n    with Path(os.environ["BATCH_COUNTER"]).open("a") as f: f.write(name + "\\n")\n'
        'def test_good():\n    record("good")\n'
        'def test_bad():\n    record("bad")\n    assert os.getenv("BATCH_REPAIRED") == "yes"\n')
    prefix = 'tests/unit/test_cases.py::'
    groups = [group('one', [prefix + 'test_good', prefix + 'test_bad'])]
    first = tmp_path / 'first'
    assert run_batch(checkout, first, groups).returncode == 1
    receipt = first / 'groups/one/result.json'
    if damage == 'missing':
        receipt.unlink()
    elif damage == 'changed':
        receipt.write_text(receipt.read_text() + '\n')
    elif damage in {'nonterminal', 'source-context'}:
        value = json.loads(receipt.read_bytes())
        if damage == 'nonterminal':
            value['terminal'] = False
        else:
            context_path = first / 'groups/one/context.json'
            context = json.loads(context_path.read_bytes())
            context['source_identity']['sources']['tests/unit/test_cases.py'] = '0' * 64
            context_path.write_text(json.dumps(context))
            value['batch_context'] = {'artifact': str(context_path),
                'sha256': hashlib.sha256(context_path.read_bytes()).hexdigest()}
        receipt.write_text(json.dumps(value))
        summary_path = first / 'summary.json'; summary = json.loads(summary_path.read_bytes())
        ref = {'artifact': str(receipt), 'sha256': hashlib.sha256(receipt.read_bytes()).hexdigest()}
        summary['groups'][0]['node_results'][prefix + 'test_good'] = ref
        summary_path.write_text(json.dumps(summary))
    monkeypatch.setenv('BATCH_REPAIRED', 'yes')
    second = tmp_path / 'repaired'
    result = run_batch(checkout, second, groups, previous=str(first / 'summary.json'))
    assert result.returncode == (0 if damage == 'valid' else 2), result.stdout + result.stderr
    assert counter.read_text().splitlines() == (['good', 'bad', 'bad'] if damage == 'valid' else ['good', 'bad'])
    if damage != 'valid':
        assert not (second / 'groups/one/result.json').exists()
        assert json.loads((second / 'summary.json').read_bytes())['outcome'] == 'BLOCKED'


@pytest.mark.parametrize('producer_fails', [False, True])
def test_report_only_recovery_reuses_saved_completion_without_producer_replay(checkout, tmp_path, monkeypatch, producer_fails):
    counter = tmp_path / 'invocations.jsonl'
    monkeypatch.setenv('BATCH_COUNTER', str(counter))
    (checkout / 'tests/unit/test_cases.py').write_text('import os\nfrom pathlib import Path\n'
        'def test_good():\n'
        '    with Path(os.environ["BATCH_COUNTER"]).open("a") as f: f.write("producer\\n")\n'
        '    root = Path(os.environ["WAAPI_TEST_BATCH_RESULT"]).parents[2]\n'
        '    (root / "summary.pending").mkdir()\n' + ('    assert False, "original producer failure"\n' if producer_fails else ''))
    groups = [group('one', ['tests/unit/test_cases.py::test_good'])]
    first = tmp_path / 'report-failed'
    result = run_batch(checkout, first, groups)
    assert result.returncode != 0
    original_summary = (first / 'summary.json').read_bytes()
    original_receipt = (first / 'groups/one/result.json').read_bytes()
    assert json.loads(original_receipt)['terminal'] is True
    assert json.loads(original_summary)['outcome'] == 'RUNNING'
    second = tmp_path / 'report-recovered'
    result = run_batch(checkout, second, groups, recover_from=str(first / 'summary.json'))
    assert result.returncode == int(producer_fails), result.stdout + result.stderr
    assert counter.read_text().splitlines() == ['producer']
    assert (first / 'summary.json').read_bytes() == original_summary
    assert (first / 'groups/one/result.json').read_bytes() == original_receipt
    summary = json.loads((second / 'summary.json').read_bytes())
    assert summary['groups'][0]['outcome'] == ('FAIL' if producer_fails else 'REUSED')
    assert summary['groups'][0]['executed'] is False
    assert summary['source_identity'] == json.loads(original_summary)['source_identity']
    assert summary['recovered_from']['artifact'] == str(first / 'summary.json')


@pytest.mark.parametrize('damage', ['missing-completion', 'receipt', 'unsafe-source'])
def test_report_recovery_blocks_missing_or_unsafe_saved_facts(checkout, tmp_path, monkeypatch, damage):
    counter = tmp_path / 'invocations.jsonl'
    monkeypatch.setenv('BATCH_COUNTER', str(counter))
    (checkout / 'tests/unit/test_cases.py').write_text('import os\nfrom pathlib import Path\n'
        'def test_good():\n'
        '    with Path(os.environ["BATCH_COUNTER"]).open("a") as f: f.write("producer\\n")\n'
        '    (Path(os.environ["WAAPI_TEST_BATCH_RESULT"]).parents[2] / "summary.pending").mkdir()\n')
    groups = [group('one', ['tests/unit/test_cases.py::test_good'])]
    first = tmp_path / 'report-failed'
    assert run_batch(checkout, first, groups).returncode != 0
    completion = first / 'groups/one/completion.json'
    assert completion.is_file()
    if damage == 'missing-completion':
        completion.unlink()
    elif damage == 'receipt':
        path = first / 'groups/one/result.json'; path.write_text(path.read_text() + '\n')
    else:
        value = json.loads(completion.read_bytes()); value['source_unchanged'] = False
        completion.write_text(json.dumps(value))
    # An incomplete ordinary --previous never silently retries the producer.
    assert run_batch(checkout, tmp_path / 'no-replay', groups,
                     previous=str(first / 'summary.json')).returncode == 2
    result = run_batch(checkout, tmp_path / 'recovery-blocked', groups,
                       recover_from=str(first / 'summary.json'))
    assert result.returncode == 2, result.stdout + result.stderr
    assert counter.read_text().splitlines() == ['producer']


def test_multigroup_report_recovery_preserves_completed_and_runs_only_proven_unstarted(checkout, tmp_path, monkeypatch):
    counter = tmp_path / 'invocations.jsonl'
    monkeypatch.setenv('BATCH_COUNTER', str(counter))
    (checkout / 'tests/unit/test_cases.py').write_text('import os\nfrom pathlib import Path\n'
        'def record(name):\n    with Path(os.environ["BATCH_COUNTER"]).open("a") as f: f.write(name + "\\n")\n'
        'def test_first():\n    record("first")\n'
        '    (Path(os.environ["WAAPI_TEST_BATCH_RESULT"]).parents[2] / "summary.pending").mkdir()\n'
        'def test_later():\n    record("later")\n')
    prefix = 'tests/unit/test_cases.py::'
    groups = [group('first', [prefix + 'test_first']),
              group('later', [prefix + 'test_later'], depends_on=['first'])]
    first = tmp_path / 'report-failed'
    assert run_batch(checkout, first, groups).returncode != 0
    original_summary = (first / 'summary.json').read_bytes()
    assert (first / 'groups/first/completion.json').is_file()
    recovered = tmp_path / 'recovered'
    result = run_batch(checkout, recovered, groups, recover_from=str(first / 'summary.json'))
    assert result.returncode == 2, result.stdout + result.stderr
    rows = json.loads((recovered / 'summary.json').read_bytes())['groups']
    assert [(r['id'], r['outcome']) for r in rows] == [('first', 'REUSED'), ('later', 'BLOCKED')]
    assert rows[1]['execution_state'] == 'NOT_STARTED'
    assert counter.read_text().splitlines() == ['first']
    assert (first / 'summary.json').read_bytes() == original_summary
    repaired = tmp_path / 'repaired'
    result = run_batch(checkout, repaired, groups, previous=str(recovered / 'summary.json'))
    assert result.returncode == 0, result.stdout + result.stderr
    rows = json.loads((repaired / 'summary.json').read_bytes())['groups']
    assert [r['outcome'] for r in rows] == ['REUSED', 'PASS']
    assert counter.read_text().splitlines() == ['first', 'later']
    assert not (repaired / 'groups/first/result.json').exists()
    # A legacy/missing dispatch record cannot turn absence of a later result
    # into evidence that the producer never started.
    (first / 'dispatch.json').unlink()
    legacy = tmp_path / 'legacy-unknown'
    assert run_batch(checkout, legacy, groups, recover_from=str(first / 'summary.json')).returncode == 2
    rows = json.loads((legacy / 'summary.json').read_bytes())['groups']
    assert rows[0]['outcome'] == 'REUSED' and rows[1]['execution_state'] == 'UNKNOWN'
    assert run_batch(checkout, tmp_path / 'no-legacy-retry', groups,
                     previous=str(legacy / 'summary.json')).returncode == 2
    assert counter.read_text().splitlines() == ['first', 'later']


def test_started_without_terminal_completion_remains_unknown_and_never_auto_retries(checkout, tmp_path, monkeypatch):
    counter = tmp_path / 'invocations.jsonl'
    monkeypatch.setenv('BATCH_COUNTER', str(counter))
    (checkout / 'tests/unit/test_cases.py').write_text('import os\nfrom pathlib import Path\n'
        'def record(name):\n    with Path(os.environ["BATCH_COUNTER"]).open("a") as f: f.write(name + "\\n")\n'
        'def test_first():\n    record("first")\n'
        'def test_started():\n    record("started")\n    os._exit(2)\n')
    prefix = 'tests/unit/test_cases.py::'
    groups = [group('first', [prefix + 'test_first']), group('started', [prefix + 'test_started'])]
    first = tmp_path / 'interrupted'
    assert run_batch(checkout, first, groups).returncode == 2
    recovered = tmp_path / 'recovered'
    result = run_batch(checkout, recovered, groups, recover_from=str(first / 'summary.json'))
    assert result.returncode == 2, result.stdout + result.stderr
    summary = json.loads((recovered / 'summary.json').read_bytes())
    assert [r['outcome'] for r in summary['groups']] == ['REUSED', 'BLOCKED']
    assert summary['groups'][1]['execution_state'] == 'UNKNOWN'
    assert summary['requires_resolution'] == ['started']
    for previous in (first, recovered):
        result = run_batch(checkout, tmp_path / ('no-retry-' + previous.name), groups,
                           previous=str(previous / 'summary.json'))
        assert result.returncode == 2, result.stdout + result.stderr
    assert counter.read_text().splitlines() == ['first', 'started']
