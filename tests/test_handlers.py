"""Tests for handlers.py - the subagent bridge, the pipeline and the commands."""
import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import handlers  # noqa: E402

ISSUE = {
    'number': 42,
    'title': 'Fix the welcome message',
    'body': 'The welcome message is wrong.',
    'state': 'open',
    'labels': [{'name': 'bug'}],
    'assignees': [],
    'author': {'login': 'octocat'},
    'createdAt': '2026-01-01T00:00:00Z',
    'updatedAt': '2026-01-02T00:00:00Z',
    'url': 'https://github.com/Max6079/demo/issues/42',
    'comments': [{'id': 1}, {'id': 2}],
    'reactionGroups': [],
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def fake_run_cli(commands, status_output=' M src/app.py\n?? tests/test_app.py\n'):
    def _run(args, timeout=60, cwd=None):
        commands.append(list(args))
        if args[:3] == ['gh', 'issue', 'list']:
            return subprocess.CompletedProcess(args, 0, json.dumps([ISSUE]), '')
        if args[:3] == ['gh', 'issue', 'view']:
            return subprocess.CompletedProcess(args, 0, json.dumps(ISSUE), '')
        if args[:2] == ['gh', 'api']:
            return subprocess.CompletedProcess(args, 0, 'src\ntests\n', '')
        if args[:3] == ['git', 'status', '--porcelain']:
            return subprocess.CompletedProcess(args, 0, status_output, '')
        return subprocess.CompletedProcess(args, 0, '', '')

    return _run


class FakePRCreator:
    """Stands in for scripts.pr_creator.PRCreator - no git or gh calls."""

    instances = []

    def __init__(self, repo_owner, repo_name, base_branch='main', token=None, work_dir='.'):
        self.repo_owner = repo_owner
        self.repo_name = repo_name
        self.base_branch = base_branch
        self.work_dir = work_dir
        self.full_workflow_calls = []
        FakePRCreator.instances.append(self)

    def generate_branch_name(self, issue_number, issue_title):
        return f'fix/issue-{issue_number}-slug'

    def generate_commit_message(self, issue_number, issue_title, description='', template=None):
        return f'fix: {issue_title} (#{issue_number})\n\n{description}\n\nCloses #{issue_number}'

    def generate_pr_body(self, issue_number, issue_title, changes_summary,
                         test_summary='', breaking_changes=None):
        return f'## Summary\n\nFixes #{issue_number}: {issue_title}\n\nCloses #{issue_number}'

    def full_workflow(self, pr_info, commits, working_on_comments=None, delivery_mode='pull-request'):
        self.full_workflow_calls.append({
            'pr_info': pr_info,
            'commits': commits,
            'delivery_mode': delivery_mode,
        })
        return {
            'branch': pr_info.branch_name,
            'commits': len(commits),
            'files_changed': list(commits[0].files),
            'delivery_mode': delivery_mode,
            'status': 'pull-request',
            'pushed': True,
            'pr': {'url': 'https://github.com/Max6079/demo/pull/7', 'number': 7},
        }


def make_subagent(calls, tester_status='pass', researcher_findings=('use pytest',)):
    """Build a fake call_subagent that writes the real files into the work dir."""

    async def _call(agent_name, prompt, work_dir=None, timeout=3600):
        calls.append(agent_name)
        root = Path(work_dir) if work_dir else Path.cwd()

        if agent_name == 'issue_planner':
            return {
                'subtasks': [{
                    'id': 'fix-app',
                    'description': 'Fix the welcome message',
                    'type': 'implementation',
                    'dependencies': [],
                    'parallel': True,
                    'assigned_role': 'worker',
                    'files_affected': ['src/app.py'],
                }],
                'interfaces': {},
                'approach': 'edit the app',
                'complexity': 'low',
            }
        if agent_name == 'issue_researcher':
            return {'findings': list(researcher_findings), 'patterns': {}, 'libraries': []}
        if agent_name == 'issue_worker':
            (root / 'src').mkdir(parents=True, exist_ok=True)
            (root / 'tests').mkdir(parents=True, exist_ok=True)
            (root / 'src' / 'app.py').write_text('# Working on: #42 - fix the welcome message\nprint("fixed")\n',
                                                 encoding='utf-8')
            (root / 'tests' / 'test_app.py').write_text('# Working on: #42 - fix the welcome message\n\ndef test_fixed():\n    assert True\n',
                                                        encoding='utf-8')
            return {'files': ['src/app.py', 'tests/test_app.py'], 'summary': 'fixed the message'}
        if agent_name == 'issue_critic':
            return {'scores': {'correctness': 9}, 'issues': [], 'suggestions': [],
                    'approved': True, 'overall_score': 9.0}
        if agent_name == 'issue_optimizer':
            return {'optimizations': ['cache the result'], 'files': ['src/app.py']}
        if agent_name == 'issue_tester':
            return {
                'status': tester_status,
                'commands': [{'cmd': 'pytest -q', 'exit': 0, 'summary': '2 passed'}],
                'failures': [] if tester_status == 'pass' else [{'file': 'src/app.py', 'message': 'boom'}],
                'log_excerpt': '' if tester_status == 'pass' else 'FAILED tests/test_app.py',
            }
        if agent_name == 'issue_aggregator':
            return {'project_structure': {'src/': ['app.py'], 'tests/': ['test_app.py']},
                    'documentation': 'README updated'}
        if agent_name == 'issue_acceptor':
            return {'done': True, 'missing': [], 'route': None, 'notes': 'all good'}
        raise AssertionError(f'unexpected subagent {agent_name}')

    return _call


@pytest.fixture(autouse=True)
def reset_fake_pr_creator():
    """Every test starts with a clean list of fake PR creators."""
    FakePRCreator.instances = []
    yield
    FakePRCreator.instances = []


@pytest.fixture()
def repo(tmp_path):
    """A work tree that looks like a project with a test setup."""
    (tmp_path / 'pytest.ini').write_text('[pytest]\n', encoding='utf-8')
    (tmp_path / 'src').mkdir()
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'src' / 'app.py').write_text('print("old")\n', encoding='utf-8')
    return tmp_path


# ---------------------------------------------------------------------------
# pure helpers
# ---------------------------------------------------------------------------

def test_comment_count_counts_the_array():
    assert handlers.comment_count([{'id': 1}, {'id': 2}]) == 2
    assert handlers.comment_count([]) == 0
    assert handlers.comment_count(None) == 0
    assert handlers.comment_count(3) == 3


def test_extract_agent_text_joins_the_text_parts():
    stream = '\n'.join([
        json.dumps({'type': 'step_start', 'part': {'type': 'step-start'}}),
        json.dumps({'type': 'text', 'part': {'type': 'text', 'text': '{"files": []}'}}),
        json.dumps({'type': 'step_finish', 'part': {'type': 'step-finish'}}),
    ])

    assert handlers.extract_agent_text(stream) == '{"files": []}'


def test_parse_json_contract_reads_a_plain_object():
    assert handlers.parse_json_contract('{"status": "pass"}') == {'status': 'pass'}


def test_parse_json_contract_reads_a_fenced_block():
    text = 'Here is the report:\n```json\n{"status": "pass", "commands": []}\n```\nDone.'

    assert handlers.parse_json_contract(text) == {'status': 'pass', 'commands': []}


def test_parse_json_contract_finds_an_embedded_object():
    text = 'noise\n{"subtasks": [{"id": "a"}]}\nmore noise'

    assert handlers.parse_json_contract(text) == {'subtasks': [{'id': 'a'}]}


def test_parse_json_contract_raises_on_an_empty_report():
    with pytest.raises(handlers.SubagentError):
        handlers.parse_json_contract('   ')


def test_parse_json_contract_raises_on_an_invalid_report():
    with pytest.raises(handlers.SubagentError):
        handlers.parse_json_contract('no json here')


def test_parse_commit_finds_the_issue_reference():
    parsed = handlers.parse_commit('fix: Title (#42)\n\nCloses #42')

    assert parsed['valid'] is True
    assert parsed['type'] == 'fix'
    assert parsed['issue_refs'] == [42]


def test_parse_commit_accepts_a_scope():
    parsed = handlers.parse_commit('fix(app): Title (#42)\n\nCloses #42')

    assert parsed['valid'] is True
    assert parsed['scope'] == 'app'


def test_inject_working_on_uses_the_language_syntax():
    files = {'a.py': 'print(1)\n', 'b.ts': 'const a = 1\n'}

    result = handlers.inject_working_on(files, 42, 'Implementing the fix')

    assert result['a.py'].startswith('# Working on: #42 - Implementing the fix\n')
    assert result['b.ts'].startswith('// Working on: #42 - Implementing the fix\n')


def test_detect_test_setup_finds_a_marker(tmp_path):
    (tmp_path / 'pytest.ini').write_text('[pytest]\n', encoding='utf-8')
    assert handlers.detect_test_setup(tmp_path) == 'pytest.ini'


def test_detect_test_setup_finds_a_test_directory(tmp_path):
    (tmp_path / 'tests').mkdir()
    assert handlers.detect_test_setup(tmp_path) == 'tests'


def test_detect_test_setup_returns_none_without_a_setup(tmp_path):
    assert handlers.detect_test_setup(tmp_path) is None


# ---------------------------------------------------------------------------
# the subagent bridge
# ---------------------------------------------------------------------------

def test_call_subagent_returns_the_parsed_contract(monkeypatch):
    events = '\n'.join([
        json.dumps({'type': 'text', 'part': {'text': '```json\n{"files": ["a.py"]}\n```'}}),
    ])
    commands = []

    def _run(args, timeout=60, cwd=None):
        commands.append(list(args))
        return subprocess.CompletedProcess(args, 0, events, '')

    monkeypatch.setattr(handlers, 'run_cli', _run)

    report = asyncio.run(handlers.call_subagent('issue_worker', 'do the thing'))

    assert report == {'files': ['a.py']}
    assert Path(commands[0][0]).name.lower().startswith('opencode')
    assert commands[0][1] == 'run'
    assert '--agent' in commands[0]
    assert commands[0][commands[0].index('--agent') + 1] == 'worker'


def test_call_subagent_passes_the_system_prompt(monkeypatch):
    commands = []
    events = json.dumps({'type': 'text', 'part': {'text': '{"files": []}'}})

    def _run(args, timeout=60, cwd=None):
        commands.append(list(args))
        return subprocess.CompletedProcess(args, 0, events, '')

    monkeypatch.setattr(handlers, 'run_cli', _run)

    asyncio.run(handlers.call_subagent('issue_worker', 'TASK PROMPT'))

    prompt = commands[0][-1]
    assert 'TASK PROMPT' in prompt
    assert 'Expert Software Engineer' in prompt


def test_call_subagent_rejects_an_unknown_role():
    with pytest.raises(handlers.SubagentError):
        asyncio.run(handlers.call_subagent('issue_nobody', 'prompt'))


def test_call_subagent_raises_when_the_child_fails(monkeypatch):
    def _run(args, timeout=60, cwd=None):
        return subprocess.CompletedProcess(args, 1, '', 'boom')

    monkeypatch.setattr(handlers, 'run_cli', _run)

    with pytest.raises(handlers.SubagentError):
        asyncio.run(handlers.call_subagent('issue_worker', 'prompt'))


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def test_fetch_issues_reports_the_comment_count(monkeypatch, capsys):
    commands = []
    monkeypatch.setattr(handlers, 'run_cli', fake_run_cli(commands))

    result = asyncio.run(handlers.handle_fetch_issues(['Max6079/demo', '--limit', '3']))

    assert result['total'] == 1
    assert result['issues'][0]['comments'] == 2
    assert isinstance(result['issues'][0]['comments'], int)

    printed = json.loads(capsys.readouterr().out)
    assert printed['issues'][0]['comments'] == 2


def test_status_prints_valid_json(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)

    result = asyncio.run(handlers.handle_status([]))

    assert 'tasks' in result
    printed = json.loads(capsys.readouterr().out)
    assert printed == result['tasks']
    assert isinstance(printed, list)


def test_doctor_is_healthy(monkeypatch, capsys):
    commands = []

    def _run(args, timeout=60, cwd=None):
        commands.append(list(args))
        if args[:2] == ['gh', 'auth']:
            return subprocess.CompletedProcess(args, 0, 'authenticated', '')
        if args[:3] == ['git', 'config']:
            return subprocess.CompletedProcess(args, 0, 'Gaurav', '')
        if args[:2] == ['opencode', '--version']:
            return subprocess.CompletedProcess(args, 0, 'opencode v2.4.4', '')
        return subprocess.CompletedProcess(args, 0, 'v1.0.0', '')

    monkeypatch.setattr(handlers, 'run_cli', _run)

    result = asyncio.run(handlers.handle_doctor([]))

    assert result['healthy'] is True
    assert json.loads(capsys.readouterr().out)['healthy'] is True


# ---------------------------------------------------------------------------
# end to end pipeline
# ---------------------------------------------------------------------------

def test_implement_issue_runs_the_whole_pipeline(monkeypatch, tmp_path, repo, capsys):
    calls = []
    commands = []
    monkeypatch.setattr(handlers, 'run_cli', fake_run_cli(commands))
    monkeypatch.setattr(handlers, 'call_subagent', make_subagent(calls))
    monkeypatch.setattr(handlers, 'resolve_work_dir',
                        lambda owner, repo_name, explicit, output_dir, task_id: repo)
    monkeypatch.setattr(handlers, 'PRCreator', FakePRCreator)
    monkeypatch.chdir(tmp_path)

    result = asyncio.run(handlers.handle_implement_issue(['Max6079/demo', '42']))

    # every phase ran with the right subagent
    for agent in ('issue_planner', 'issue_researcher', 'issue_worker', 'issue_critic',
                  'issue_optimizer', 'issue_tester', 'issue_aggregator', 'issue_acceptor'):
        assert agent in calls

    assert result['task_id']
    assert result['verification']['status'] == 'pass'
    assert result['branch'] == 'fix/issue-42-slug'
    assert result['pr']['url'] == 'https://github.com/Max6079/demo/pull/7'

    # the PR was really requested, with a compliant branch and commit
    creator = FakePRCreator.instances[-1]
    assert creator.full_workflow_calls
    call = creator.full_workflow_calls[0]
    assert call['delivery_mode'] == 'pull-request'
    assert call['pr_info'].branch_name == 'fix/issue-42-slug'
    assert call['pr_info'].base_branch == 'main'
    assert 'Closes #42' in call['commits'][0].message
    assert call['commits'][0].message.startswith('fix: Fix the welcome message (#42)')
    for content in call['commits'][0].files.values():
        assert 'Working on: #42' in content

    # the guard reports were written for every validated wave
    reports = list((tmp_path / '.opencode' / 'github_issue_output').glob('*/reports/*.json'))
    names = {p.name for p in reports}
    assert {'research.json', 'implement.json', 'optimize.json', 'verify.json'} <= names

    # the command prints one JSON document
    printed = json.loads(capsys.readouterr().out)
    assert printed['task_id'] == result['task_id']


def test_implement_issue_routes_a_verification_failure_back_to_the_worker(monkeypatch, tmp_path, repo):
    calls = []
    commands = []
    monkeypatch.setattr(handlers, 'run_cli', fake_run_cli(commands))
    monkeypatch.setattr(handlers, 'call_subagent', make_subagent(calls, tester_status='fail'))
    monkeypatch.setattr(handlers, 'resolve_work_dir',
                        lambda owner, repo_name, explicit, output_dir, task_id: repo)
    monkeypatch.setattr(handlers, 'PRCreator', FakePRCreator)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(handlers.PipelineBlocked) as excinfo:
        asyncio.run(handlers.handle_implement_issue(['Max6079/demo', '42']))

    assert 'verification failed' in str(excinfo.value)
    # one implementation wave plus the two allowed fix rounds
    assert calls.count('issue_worker') == 3
    assert calls.count('issue_tester') == 3


def test_implement_issue_escalates_when_a_wave_breaks_the_contract(monkeypatch, tmp_path, repo):
    calls = []
    commands = []
    monkeypatch.setattr(handlers, 'run_cli', fake_run_cli(commands))
    monkeypatch.setattr(handlers, 'call_subagent',
                        make_subagent(calls, researcher_findings=()))
    monkeypatch.setattr(handlers, 'resolve_work_dir',
                        lambda owner, repo_name, explicit, output_dir, task_id: repo)
    monkeypatch.setattr(handlers, 'PRCreator', FakePRCreator)
    monkeypatch.chdir(tmp_path)

    async def _researcher_without_findings(agent_name, prompt, work_dir=None, timeout=3600):
        calls.append(agent_name)
        if agent_name == 'issue_researcher':
            return {'patterns': {}}
        return await make_subagent(calls)(agent_name, prompt, work_dir, timeout)

    monkeypatch.setattr(handlers, 'call_subagent', _researcher_without_findings)

    with pytest.raises(handlers.PipelineBlocked) as excinfo:
        asyncio.run(handlers.handle_implement_issue(['Max6079/demo', '42']))

    assert 'research' in str(excinfo.value)
    # one attempt plus the two allowed retries
    assert calls.count('issue_researcher') == 3


def test_implement_issue_stops_when_the_repository_has_no_test_setup(monkeypatch, tmp_path):
    calls = []
    commands = []
    work_dir = tmp_path / 'no-tests'
    work_dir.mkdir()
    monkeypatch.setattr(handlers, 'run_cli', fake_run_cli(commands))
    monkeypatch.setattr(handlers, 'call_subagent', make_subagent(calls))
    monkeypatch.setattr(handlers, 'resolve_work_dir',
                        lambda owner, repo_name, explicit, output_dir, task_id: work_dir)
    monkeypatch.setattr(handlers, 'PRCreator', FakePRCreator)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(handlers.PipelineBlocked) as excinfo:
        asyncio.run(handlers.handle_implement_issue(['Max6079/demo', '42']))

    assert 'no test setup' in str(excinfo.value)
    assert not FakePRCreator.instances or FakePRCreator.instances[-1].full_workflow_calls == []


def test_implement_issue_stops_when_the_change_is_too_wide(monkeypatch, tmp_path, repo):
    calls = []
    commands = []
    wide = '\n'.join(f' M file_{i}.py\n' for i in range(20))
    monkeypatch.setattr(handlers, 'run_cli', fake_run_cli(commands, status_output=wide))
    monkeypatch.setattr(handlers, 'call_subagent', make_subagent(calls))
    monkeypatch.setattr(handlers, 'resolve_work_dir',
                        lambda owner, repo_name, explicit, output_dir, task_id: repo)
    monkeypatch.setattr(handlers, 'PRCreator', FakePRCreator)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(handlers.PipelineBlocked) as excinfo:
        asyncio.run(handlers.handle_implement_issue(['Max6079/demo', '42']))

    assert 'more than 15 files' in str(excinfo.value) or 'limit 15' in str(excinfo.value)
    assert not FakePRCreator.instances or FakePRCreator.instances[-1].full_workflow_calls == []


def test_implement_issue_stops_when_the_issue_is_already_closed(monkeypatch, tmp_path, repo):
    calls = []
    commands = []
    closed = dict(ISSUE, state='closed')
    monkeypatch.setattr(handlers, 'run_cli', fake_run_cli(commands))
    monkeypatch.setattr(handlers, 'call_subagent', make_subagent(calls))
    monkeypatch.setattr(handlers, 'resolve_work_dir',
                        lambda owner, repo_name, explicit, output_dir, task_id: repo)
    monkeypatch.setattr(handlers, 'PRCreator', FakePRCreator)
    monkeypatch.chdir(tmp_path)

    def _run(args, timeout=60, cwd=None):
        commands.append(list(args))
        if args[:3] == ['gh', 'issue', 'view']:
            return subprocess.CompletedProcess(args, 0, json.dumps(closed), '')
        return fake_run_cli(commands)(args, timeout, cwd)

    monkeypatch.setattr(handlers, 'run_cli', _run)

    with pytest.raises(handlers.PipelineBlocked) as excinfo:
        asyncio.run(handlers.handle_implement_issue(['Max6079/demo', '42']))

    assert 'already closed' in str(excinfo.value)
    assert not FakePRCreator.instances or FakePRCreator.instances[-1].full_workflow_calls == []
