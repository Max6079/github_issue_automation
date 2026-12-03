"""Unit tests for scripts/pr_creator.py - branch, commit, push and PR creation.

Every test that touches git or gh mocks subprocess.run, so no real repository
is required.
"""
import subprocess

import pytest

from scripts.pr_creator import CommitInfo, PRCreator, PRCreationError, PRInfo


def fake_run(calls, outputs):
    """Return a subprocess.run replacement driven by `outputs`."""

    def _run(cmd, **kwargs):
        calls.append(cmd)
        for prefix, result in outputs.items():
            if list(cmd[:len(prefix)]) == list(prefix):
                return subprocess.CompletedProcess(cmd, result.get('code', 0),
                                                   result.get('out', ''), result.get('err', ''))
        return subprocess.CompletedProcess(cmd, 0, '', '')

    return _run


@pytest.fixture()
def creator(tmp_path):
    return PRCreator('Max6079', 'demo', 'main', work_dir=str(tmp_path))


def test_generate_branch_name_sanitizes_the_title(creator):
    branch = creator.generate_branch_name(42, 'Fix the Welcome Message!')

    assert branch == 'fix/issue-42-fix-the-welcome-message'
    assert ' ' not in branch


def test_generate_branch_name_truncates_long_titles(creator):
    branch = creator.generate_branch_name(7, 'x' * 120)

    assert branch.startswith('fix/issue-7-')
    assert len(branch) <= len('fix/issue-7-') + 50


def test_generate_commit_message_is_conventional_and_closes_the_issue(creator):
    message = creator.generate_commit_message(42, 'Fix the welcome message', 'Details here.')

    assert message.startswith('fix: Fix the welcome message (#42)')
    assert message.endswith('Closes #42')
    assert 'Details here.' in message


def test_generate_commit_message_uses_the_template(creator):
    message = creator.generate_commit_message(42, 'Title', template='{issue_number}:{issue_title}')

    assert message == '42:Title'


def test_generate_pr_body_contains_the_compliance_sections(creator):
    body = creator.generate_pr_body(42, 'Fix the welcome message',
                                    '- `src/app.py`', 'pytest -q: 3 passed')

    assert '## Summary' in body
    assert 'Fixes #42' in body
    assert '## Testing' in body
    assert 'pytest -q: 3 passed' in body
    assert '## Compliance' in body
    assert body.endswith('Closes #42')


def test_apply_changes_writes_and_reports_changed_files(creator):
    changed = creator.apply_changes({'src/app.py': 'print(1)\n'})

    assert changed == ['src/app.py']
    assert (creator.work_dir / 'src' / 'app.py').read_text(encoding='utf-8') == 'print(1)\n'


def test_apply_changes_skips_identical_files(creator):
    creator.apply_changes({'src/app.py': 'print(1)\n'})

    assert creator.apply_changes({'src/app.py': 'print(1)\n'}) == []


def test_add_working_on_comments_uses_the_language_syntax(creator):
    files = {'a.py': 'print(1)\n', 'b.ts': 'const a = 1\n'}

    result = creator.add_working_on_comments(files, [{'file': 'a.py', 'line': 0, 'comment': 'Working on: #42 - fix'},
                                                     {'file': 'b.ts', 'line': 0, 'comment': 'Working on: #42 - fix'}])

    assert result['a.py'].startswith('# Working on: #42 - fix\n')
    assert result['b.ts'].startswith('// Working on: #42 - fix\n')


def test_comment_prefix_follows_the_file_type(creator):
    assert creator.comment_prefix('a.py') == '# '
    assert creator.comment_prefix('a.ts') == '// '
    assert creator.comment_prefix('a.md') == '<!-- '
    assert creator.comment_prefix('a.sql') == '// '


def test_full_workflow_in_working_tree_mode_stops_before_the_push(creator, monkeypatch):
    calls = []
    monkeypatch.setattr(creator, 'ensure_git_repo', lambda: calls.append('ensure'))
    monkeypatch.setattr(creator, 'create_branch', lambda b, f=None: calls.append(('branch', b)))
    monkeypatch.setattr(creator, 'create_commit', lambda c: calls.append(('commit', c.message)))
    monkeypatch.setattr(creator, 'push_branch', lambda b, force=False: calls.append(('push', b)))
    monkeypatch.setattr(creator, 'create_pr', lambda i: calls.append(('pr', i)))

    pr_info = PRInfo(1, 'Title', 'fix/issue-1-title', 'main', 'fix: Title (#1)', 'body')
    result = creator.full_workflow(pr_info, [CommitInfo(message='fix: Title (#1)', files={'a.py': 'x'})],
                                   delivery_mode='working-tree')

    assert result['pushed'] is False
    assert result['pr'] is None
    assert result['status'] == 'working-tree'
    assert not any(call[0] == 'push' for call in calls if isinstance(call, tuple))
    assert not any(call[0] == 'pr' for call in calls if isinstance(call, tuple))
    assert ('commit', 'fix: Title (#1)') in calls


def test_full_workflow_in_pull_request_mode_pushes_and_opens_the_pr(creator, monkeypatch):
    calls = []
    monkeypatch.setattr(creator, 'ensure_git_repo', lambda: calls.append('ensure'))
    monkeypatch.setattr(creator, 'create_branch', lambda b, f=None: calls.append(('branch', b)))
    monkeypatch.setattr(creator, 'create_commit', lambda c: calls.append(('commit', c.message)))
    monkeypatch.setattr(creator, 'push_branch', lambda b, force=False: calls.append(('push', b)))
    monkeypatch.setattr(creator, 'create_pr',
                        lambda i: {'url': 'https://github.com/Max6079/demo/pull/7', 'number': 7})

    pr_info = PRInfo(1, 'Title', 'fix/issue-1-title', 'main', 'fix: Title (#1)', 'body')
    result = creator.full_workflow(pr_info, [CommitInfo(message='fix: Title (#1)', files={'a.py': 'x'})])

    assert result['pushed'] is True
    assert result['pr']['number'] == 7
    assert result['status'] == 'pull-request'
    assert ('push', 'fix/issue-1-title') in calls


def test_create_commit_stages_the_reported_files(creator, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(subprocess, 'run', fake_run(calls, {
        ('git', 'diff'): {'out': 'src/app.py\n'},
        ('git', 'rev-parse', 'HEAD'): {'out': 'abc123\n'},
    }))

    sha = creator.create_commit(CommitInfo(message='fix: Title (#1)', files={'src/app.py': 'print(1)\n'}))

    assert sha == 'abc123'
    assert ['git', 'add', 'src/app.py'] in calls
    assert ['git', 'commit', '-m', 'fix: Title (#1)'] in calls


def test_create_commit_raises_when_nothing_is_staged(creator, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, 'run', fake_run(calls, {
        ('git', 'diff'): {'out': ''},
    }))

    with pytest.raises(PRCreationError):
        creator.create_commit(CommitInfo(message='fix: Title (#1)', files={'src/app.py': 'print(1)\n'}))


def test_create_commit_raises_without_files(creator, monkeypatch):
    monkeypatch.setattr(subprocess, 'run', fake_run([], {}))

    with pytest.raises(PRCreationError):
        creator.create_commit(CommitInfo(message='fix: Title (#1)', files={}))


def test_ensure_git_repo_requires_an_origin_remote(creator, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, 'run', fake_run(calls, {
        ('git', 'rev-parse'): {'out': '.git\n'},
        ('git', 'remote', 'get-url'): {'code': 1, 'err': 'no remote'},
    }))

    with pytest.raises(PRCreationError):
        creator.ensure_git_repo()


def test_ensure_git_repo_passes_with_a_remote(creator, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, 'run', fake_run(calls, {
        ('git', 'rev-parse'): {'out': '.git\n'},
        ('git', 'remote', 'get-url'): {'out': 'https://github.com/Max6079/demo.git\n'},
    }))

    creator.ensure_git_repo()

    assert ['git', 'remote', 'get-url', 'origin'] in calls


def test_create_pr_extracts_the_number_from_the_url(creator, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, 'run', fake_run(calls, {
        ('gh', 'pr', 'create'): {'out': 'https://github.com/Max6079/demo/pull/12\n'},
    }))

    pr_info = PRInfo(1, 'Title', 'fix/issue-1-title', 'main', 'fix: Title (#1)', 'body')
    result = creator.create_pr(pr_info)

    assert result == {'url': 'https://github.com/Max6079/demo/pull/12', 'number': 12,
                      'branch': 'fix/issue-1-title'}


def test_create_pr_raises_when_gh_fails(creator, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, 'run', fake_run(calls, {
        ('gh', 'pr', 'create'): {'code': 1, 'err': 'boom'},
    }))

    pr_info = PRInfo(1, 'Title', 'fix/issue-1-title', 'main', 'fix: Title (#1)', 'body')

    with pytest.raises(PRCreationError):
        creator.create_pr(pr_info)


def test_push_branch_uses_origin(creator, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, 'run', fake_run(calls, {}))

    creator.push_branch('fix/issue-1-title')

    assert ['git', 'push', 'origin', 'fix/issue-1-title'] in calls
