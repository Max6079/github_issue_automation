#!/usr/bin/env python3
"""
Command handlers for GitHub Issue Automation OpenCode skill.
"""
import json
import sys
import os
import shutil
import subprocess
import asyncio
import uuid
import argparse
import re
from pathlib import Path
from typing import Dict, List, Any, Optional, Callable, Tuple
from dataclasses import dataclass, field
from enum import Enum

# Add skill directory to path
SKILL_DIR = Path(__file__).parent
sys.path.insert(0, str(SKILL_DIR))
sys.path.insert(0, str(SKILL_DIR / 'scripts'))

try:
    from scripts.state import StateManager, Phase, PhaseStatus
    from scripts.guard import WaveGuard, AcceptanceGuard, GuardDecision, AcceptanceDecision
    from scripts.github_api import GitHubAPIClient, GitHubIssue, GitHubAPIError
    from scripts.pr_creator import PRCreator, CommitInfo, PRInfo, PRCreationError
    from scripts.config import merged as load_skill_config
except ImportError as e:
    print(f'Warning: Could not import scripts: {e}', file=sys.stderr)


# ============================================================================
# AI Code Compliance Checker
# ============================================================================

COMMENT_PREFIX = {
    '.py': '# ', '.sh': '# ', '.yaml': '# ', '.yml': '# ', '.toml': '# ',
    '.rb': '# ', '.cfg': '# ', '.ini': '# ',
    '.js': '// ', '.ts': '// ', '.tsx': '// ', '.jsx': '// ',
    '.java': '// ', '.go': '// ', '.c': '// ', '.h': '// ',
    '.cpp': '// ', '.cs': '// ', '.rs': '// ', '.swift': '// ',
    '.sql': '-- ', '.html': '<!-- ', '.xml': '<!-- ',
}

CC_HEADER = re.compile(
    r'^(?P<type>feat|fix|docs|style|refactor|perf|test|chore|build|ci|revert)'
    r'(?:\((?P<scope>[a-z0-9_.\-]+)\))?'
    r'(?P<breaking>!)?: (?P<description>.+)$'
)
CC_FOOTER = re.compile(r'^(?P<token>BREAKING[ -]CHANGE|[A-Za-z][A-Za-z0-9-]*): (?P<value>.+)$', re.M)
CLOSING = re.compile(r'\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+:?\s*#(\d+)', re.I)


@dataclass
class ComplianceReport:
    passed: bool
    violations: List[str] = field(default_factory=list)
    checks: Dict[str, bool] = field(default_factory=dict)


def parse_commit(msg: str) -> Dict[str, Any]:
    """Parse a commit message for Conventional Commits compliance."""
    lines = msg.strip().splitlines()
    m = CC_HEADER.match(lines[0]) if lines else None
    if not m:
        return {'valid': False, 'reason': 'header does not match Conventional Commits'}
    footers = dict(CC_FOOTER.findall('\n'.join(lines[1:])))
    refs = {int(n) for _, n in CLOSING.findall(msg)}
    breaking = bool(m.group('breaking')) or any(k.upper().startswith('BREAKING') for k in footers)
    return {
        'valid': True,
        'type': m.group('type'),
        'scope': m.group('scope'),
        'description': m.group('description'),
        'breaking': breaking,
        'footers': footers,
        'issue_refs': sorted(refs),
        'semver': 'major' if breaking else 'minor' if m.group('type') == 'feat' else 'patch' if m.group('type') in ('fix', 'perf') else None,
    }


def inject_working_on(files: Dict[str, str], issue_number: int, description: str) -> Dict[str, str]:
    """Language-aware 'Working on: #N - desc' injection."""
    line = f'Working on: #{issue_number} - {description}'
    out = dict(files)
    for path, body in list(out.items()):
        suffix = Path(path).suffix.lower()
        prefix = COMMENT_PREFIX.get(suffix)
        if not prefix or line in body:
            continue
        closing = ' -->' if prefix == '<!-- ' else ''
        out[path] = f'{prefix}{line}{closing}\n' + body
    return out


def compliant_commit_message(issue_number: int, issue_title: str,
                             description: str = '', ctype: str = 'fix',
                             breaking: bool = False, scope: str = None) -> str:
    """Render a spec-valid Conventional Commit with issue reference."""
    head = f'{ctype}{f"({scope})" if scope else ""}{"!" if breaking else ""}: {issue_title} (#{issue_number})'
    parts = [head]
    if description:
        parts += ['', description]
    if breaking:
        parts += ['', f'BREAKING CHANGE: {issue_title} changes public behaviour (#{issue_number})']
    parts += ['', f'Closes #{issue_number}',
              f'AI-Generated-By: github_issue_automation',
              f'Issue-Ref: #{issue_number}']
    return '\n'.join(parts)


class ComplianceChecker:
    """Deterministic AI code-compliance gate. Pure - never mutates input."""

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg or {}

    def check(self, issue_number: int, files: Dict[str, str], commit_message: str,
              changed_docs: List[str] = None, tests_run: List[str] = None) -> ComplianceReport:
        v, checks = [], {}
        c = self.cfg.get('compliance', {})

        # 1. Issue reference in commit message
        if c.get('require_issue_references', True):
            parsed = parse_commit(commit_message)
            has_ref = issue_number in parsed.get('issue_refs', []) or f'#{issue_number}' in commit_message
            checks['issue_references'] = has_ref
            if not has_ref:
                v.append(f'commit does not reference #{issue_number}')
            if not parsed.get('valid'):
                checks['descriptive_commits'] = False
                v.append(parsed.get('reason', 'non-conventional commit'))
            else:
                checks['descriptive_commits'] = True

        # 2. Working-on comments in changed source files
        if c.get('require_working_on_comments', True):
            marker = f'#{issue_number}'
            missing = [p for p, body in files.items()
                       if Path(p).suffix in COMMENT_PREFIX and marker not in body]
            checks['working_on_comments'] = not missing
            if missing:
                v.append(f'missing "Working on: {marker}" in: {", ".join(missing)}')

        # 3. Tests
        if c.get('require_tests', True):
            has_tests = any('test' in Path(p).name.lower() for p in files)
            checks['tests'] = has_tests or bool(tests_run)
            if not checks['tests']:
                v.append('no test files added or tests executed')

        # 4. Docs
        if c.get('require_docs_update', True):
            docs = set(changed_docs or []) | {p for p in files if Path(p).name.upper() in
                    ('README.MD', 'CHANGELOG.MD', 'API.MD', 'CONTRIBUTING.MD')}
            checks['docs_update'] = bool(docs)
            if not docs:
                v.append('no documentation updated')

        return ComplianceReport(passed=not v, violations=v, checks=checks)


def run_cli(args: List[str], timeout: int = 60, cwd: Optional[str] = None) -> subprocess.CompletedProcess:
    """Windows-safe subprocess wrapper. encoding='utf-8' is REQUIRED."""
    try:
        return subprocess.run(args, capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=timeout, cwd=cwd)
    except FileNotFoundError:
        raise RuntimeError(f"'{args[0]}' not found on PATH")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"'{' '.join(args)}' timed out after {timeout}s")


def resolve_command(name: str) -> List[str]:
    """Resolve an executable through PATH - Windows batch shims included."""
    found = shutil.which(name)
    return [found] if found else [name]


# ============================================================================
# OpenCode subagent bridge
# ============================================================================

# skill.yaml role -> OpenCode subagent that implements the role.
AGENT_MAP: Dict[str, str] = {
    'issue_fetcher': 'general',
    'issue_planner': 'planner',
    'issue_researcher': 'researcher',
    'issue_worker': 'worker',
    'issue_critic': 'critic',
    'issue_optimizer': 'optimizer',
    'issue_tester': 'tester',
    'issue_aggregator': 'aggregator',
    'issue_acceptor': 'acceptor',
    'pr_creator': 'general',
}

AGENT_DEFS: Dict[str, Dict[str, Any]] = {}


class SubagentError(RuntimeError):
    """Raised when a subagent returns an empty or invalid JSON contract."""


class PipelineBlocked(RuntimeError):
    """Raised when the pipeline cannot continue (guard escalation / stop rule)."""


def load_agent_definitions(force: bool = False) -> Dict[str, Dict[str, Any]]:
    """Load the skill.yaml `subagents:` block (name -> definition)."""
    global AGENT_DEFS
    if AGENT_DEFS and not force:
        return AGENT_DEFS

    import yaml
    raw = yaml.safe_load((SKILL_DIR / 'skill.yaml').read_text(encoding='utf-8')) or {}
    defs: Dict[str, Dict[str, Any]] = {}
    for entry in raw.get('subagents', []) or []:
        if isinstance(entry, dict) and entry.get('name'):
            defs[entry['name']] = entry
    AGENT_DEFS = defs
    return defs


def extract_agent_text(stdout: str) -> str:
    """Concatenate the text parts of an `opencode run --format json` event stream."""
    parts: List[str] = []
    for line in (stdout or '').splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        part = event.get('part') or {}
        if event.get('type') == 'text' and isinstance(part, dict):
            text = part.get('text')
            if text:
                parts.append(text)
    return '\n'.join(parts)


def _loads_dict(raw: str) -> Optional[Dict[str, Any]]:
    """json.loads a candidate string, returning it only when it is an object."""
    raw = (raw or '').strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _balanced_objects(raw: str) -> List[str]:
    """Return balanced {...} slices found in `raw`, longest first."""
    found: List[str] = []
    depth = 0
    start = -1
    in_string = False
    escaped = False
    for i, ch in enumerate(raw):
        if in_string:
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == '{':
            if depth == 0:
                start = i
            depth += 1
        elif ch == '}' and depth:
            depth -= 1
            if depth == 0 and start >= 0:
                found.append(raw[start:i + 1])
    found.sort(key=len, reverse=True)
    return found


def parse_json_contract(text: str) -> Dict[str, Any]:
    """Extract the child's JSON contract from its final message."""
    if not text or not text.strip():
        raise SubagentError('subagent returned an empty report')

    blocks = re.findall(r'```(?:json)?\s*\n?(.*?)```', text, re.S)
    candidates = list(reversed(blocks)) + [text.strip()]

    for candidate in candidates:
        data = _loads_dict(candidate)
        if data is not None:
            return data
    for candidate in candidates:
        for obj in _balanced_objects(candidate):
            data = _loads_dict(obj)
            if data is not None:
                return data

    raise SubagentError('subagent did not return a valid JSON contract')


async def call_subagent(agent_name: str, prompt: str, work_dir: Optional[str] = None,
                        timeout: int = 3600) -> Dict[str, Any]:
    """Call an OpenCode subagent and return its parsed JSON contract."""
    agent_def = load_agent_definitions().get(agent_name)
    if agent_def is None:
        raise SubagentError(f'No skill.yaml definition for subagent role {agent_name!r}')

    target = AGENT_MAP.get(agent_name)
    if not target:
        raise SubagentError(f'No OpenCode subagent mapped for role {agent_name!r}')

    system_prompt = (agent_def.get('system_prompt') or '').strip()
    full_prompt = f'{system_prompt}\n\n{prompt}' if system_prompt else prompt

    cmd = resolve_command('opencode') + ['run', '--format', 'json', '--auto', '--agent', target]
    model = agent_def.get('model')
    if model:
        cmd += ['--model', str(model)]
    cmd.append(full_prompt)

    cwd = str(work_dir) if work_dir else os.getcwd()
    result = await asyncio.to_thread(run_cli, cmd, timeout, cwd)
    if result.returncode != 0:
        raise SubagentError(
            f'{agent_name} failed: {result.stderr.strip() or result.stdout.strip()}')

    contract = parse_json_contract(extract_agent_text(result.stdout))
    return contract


async def call_subagent_with_retry(agent_name: str, prompt: str,
                                   required_fields: List[str],
                                   max_retries: int = 2,
                                   work_dir: Optional[str] = None) -> Dict[str, Any]:
    """Call a subagent and retry until it returns the required contract fields."""
    problems: List[str] = []
    for attempt in range(max_retries + 1):
        try:
            report = await call_subagent(agent_name, prompt, work_dir=work_dir)
        except SubagentError as e:
            problems = [str(e)]
        else:
            missing = [f for f in required_fields if f not in report]
            if not missing:
                return report
            problems = [f'missing contract field(s): {", ".join(missing)}']
        if attempt >= max_retries:
            break
        prompt = (f'{prompt}\n\nYour previous answer was rejected: '
                  f'{"; ".join(problems)}\nReturn the JSON contract again, with every '
                  f'required field present: {", ".join(required_fields)}.')
    raise PipelineBlocked(
        f'subagent {agent_name!r} did not satisfy its contract after {max_retries + 1} '
        f'attempt(s): {"; ".join(problems)}')


# ============================================================================
# Wave guardrails
# ============================================================================

def write_json_report(path: Path, report: Dict[str, Any]) -> Path:
    """Persist a wave report so the guard can validate it from disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    return path


def collect_reported_files(report: Dict[str, Any], work_dir: Optional[Path]) -> Dict[str, str]:
    """Return {relative_path: content} for every file a subagent reported."""
    files: Dict[str, str] = {}
    reported = (report or {}).get('files')
    if isinstance(reported, dict):
        for path, content in reported.items():
            if isinstance(content, str):
                files[path] = content
    elif isinstance(reported, list):
        for path in reported:
            if not isinstance(path, str):
                continue
            full = (work_dir / path) if work_dir else Path(path)
            if full.is_file():
                try:
                    files[path] = full.read_text(encoding='utf-8')
                except OSError:
                    continue
    return files


def aggregate_research(reports: List[Dict[str, Any]], problems: List[str]) -> Dict[str, Any]:
    """Aggregate researcher reports into the `research` wave contract."""
    out: Dict[str, Any] = {'reports': reports, 'problems': problems}
    if any('findings' in r for r in reports):
        findings: List[Any] = []
        for r in reports:
            value = r.get('findings')
            if isinstance(value, list):
                findings.extend(value)
            elif value is not None:
                findings.append(value)
        out['findings'] = findings
    return out


def aggregate_implement(reports: List[Dict[str, Any]], problems: List[str],
                        work_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Aggregate worker reports into the `implement` wave contract."""
    files: Dict[str, str] = {}
    for r in reports:
        files.update(collect_reported_files(r, work_dir))
    out: Dict[str, Any] = {'reports': reports, 'problems': problems}
    if files:
        out['files'] = files
    return out


def aggregate_optimize(reports: List[Dict[str, Any]], problems: List[str],
                       work_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Aggregate optimizer reports into the `optimize` wave contract."""
    files: Dict[str, str] = {}
    optimizations: List[Any] = []
    for r in reports:
        files.update(collect_reported_files(r, work_dir))
        value = r.get('optimizations')
        if isinstance(value, list):
            optimizations.extend(value)
        elif isinstance(value, str):
            optimizations.append(value)
    out: Dict[str, Any] = {'reports': reports, 'problems': problems}
    if any('optimizations' in r for r in reports):
        out['optimizations'] = optimizations
    if files:
        out['files'] = files
    return out


def aggregate_verify(reports: List[Dict[str, Any]], problems: List[str]) -> Dict[str, Any]:
    """Aggregate tester reports into the `verify` wave contract."""
    out: Dict[str, Any] = dict(reports[0]) if reports else {}
    out['problems'] = problems
    return out


async def run_wave(phase: str, agent_name: str, prompts: List[str],
                   aggregate: Callable[[List[Dict[str, Any]], List[str]], Dict[str, Any]],
                   guard: WaveGuard, report_path: Path,
                   work_dir: Optional[str] = None) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Run one agent per prompt, aggregate the reports and validate the wave.

    The wave is retried up to `guard.max_retries` times; after that the
    pipeline escalates with a clear error instead of advancing.
    """
    last_problems: List[str] = []
    for attempt in range(guard.max_retries + 1):
        reports: List[Dict[str, Any]] = []
        problems: List[str] = []
        for prompt in prompts:
            try:
                reports.append(await call_subagent(agent_name, prompt, work_dir=work_dir))
            except SubagentError as e:
                problems.append(str(e))

        report = aggregate(reports, problems)
        write_json_report(report_path, report)

        result = guard.validate_wave(phase, str(report_path), attempt, str(SKILL_DIR))
        wave_problems = list(result.problems)
        if not wave_problems and phase in guard.CODE_PHASES:
            wave_problems = guard.validate_file_changes(phase, report, str(work_dir or '.'))
        if not wave_problems:
            return report, reports

        last_problems = wave_problems
        if attempt >= guard.max_retries:
            break

        # RETRY - sharpen the prompt with the guard's complaints.
        retry_note = ('\n\nThe wave guard rejected the previous attempt:\n'
                      + '\n'.join(f'- {p}' for p in wave_problems)
                      + '\nFix these problems and return the JSON contract again.')
        prompts = [p + retry_note for p in prompts]

    raise PipelineBlocked(
        f'wave {phase!r} failed after {guard.max_retries + 1} attempt(s): '
        f'{"; ".join(last_problems)}')


# ============================================================================
# Repository helpers
# ============================================================================

TEST_SETUP_MARKERS = ('pytest.ini', 'tox.ini', 'setup.cfg', 'pyproject.toml',
                      'package.json', 'go.mod', 'Cargo.toml', 'pom.xml',
                      'build.gradle', 'Makefile', 'Gemfile')
TEST_SETUP_DIRS = ('tests', 'test', 'spec', '__tests__')
MAX_CHANGED_FILES = 15


def detect_test_setup(work_dir: Path) -> Optional[str]:
    """Return the test-setup marker of the repository, or None when there is none."""
    for marker in TEST_SETUP_MARKERS:
        if (work_dir / marker).exists():
            return marker
    for directory in TEST_SETUP_DIRS:
        if (work_dir / directory).is_dir():
            return directory
    return None


def resolve_work_dir(owner: str, repo: str, explicit: Optional[str],
                     output_dir: Path, task_id: str) -> Path:
    """Return the local working tree used to implement the issue."""
    if explicit:
        work_dir = Path(explicit).resolve()
        if not work_dir.is_dir():
            raise PipelineBlocked(f'work dir does not exist: {work_dir}')
        return work_dir

    cwd = Path.cwd()
    remote = run_cli(['git', 'remote', 'get-url', 'origin'], cwd=str(cwd))
    if remote.returncode == 0 and owner.lower() in remote.stdout.lower() \
            and repo.lower() in remote.stdout.lower():
        return cwd.resolve()

    target = (output_dir / task_id / 'repo').resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if not (target / '.git').exists():
        clone = run_cli(['git', 'clone', f'https://github.com/{owner}/{repo}.git', str(target)],
                        timeout=900, cwd=str(cwd))
        if clone.returncode != 0:
            raise PipelineBlocked(
                f'could not clone {owner}/{repo}: {clone.stderr.strip() or clone.stdout.strip()}')
    return target


def changed_file_paths(work_dir: Path) -> List[str]:
    """Return the repository paths that differ from HEAD."""
    result = run_cli(['git', 'status', '--porcelain'], cwd=str(work_dir))
    if result.returncode != 0:
        return []
    paths = []
    for line in result.stdout.splitlines():
        if len(line) > 3:
            paths.append(line[3:].strip().strip('"'))
    return paths


# ============================================================================
# Command Handlers
# ============================================================================

async def handle_fetch_issues(args: List[str], emit: bool = True) -> Dict[str, Any]:
    p = argparse.ArgumentParser(prog='fetch-issues')
    p.add_argument('repo')
    p.add_argument('--state', default='open', choices=['open', 'closed', 'all'])
    p.add_argument('--labels', default=None)
    p.add_argument('--limit', type=int, default=50)
    p.add_argument('--dry-run', action='store_true')
    ns = p.parse_args(args)

    if '/' not in ns.repo:
        raise ValueError(f'repo must be owner/name, got {ns.repo!r}')
    owner, name = ns.repo.split('/', 1)

    cmd = ['gh', 'issue', 'list', '--repo', f'{owner}/{name}',
           '--state', ns.state, '--limit', str(ns.limit),
           '--json', 'number,title,state,labels,assignees,author,url,createdAt,updatedAt,body,comments']
    if ns.labels:
        labels = [x for x in ns.labels.split(',') if x.strip()]
        if labels:
            cmd += ['--label', ','.join(labels)]

    r = run_cli(cmd)
    if r.returncode != 0:
        raise RuntimeError(f'gh issue list failed: {r.stderr.strip()}')

    issues = [{
        'number': i['number'],
        'title': i['title'],
        'state': i['state'].lower(),
        'labels': [l['name'] for l in i.get('labels', [])],
        'assignees': [a['login'] for a in i.get('assignees', [])],
        'author': i['author']['login'],
        'url': i['url'],
        'created_at': i['createdAt'],
        'updated_at': i['updatedAt'],
        'body': (i.get('body') or '')[:2000],
        'comments': comment_count(i.get('comments')),
    } for i in json.loads(r.stdout)]

    out = {'repository': ns.repo, 'total': len(issues), 'issues': issues}
    if emit:
        print(json.dumps(out, indent=2))
    return out


def comment_count(value: Any) -> int:
    """`gh --json comments` returns an array; the skill always reports a count."""
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, (list, tuple)):
        return len(value)
    if isinstance(value, dict):
        return 1
    return 0


async def handle_analyze_issue(args: List[str], emit: bool = True) -> Dict[str, Any]:
    p = argparse.ArgumentParser(prog='analyze-issue')
    p.add_argument('repo')
    p.add_argument('issue_number', type=int)
    p.add_argument('--dry-run', action='store_true')
    ns = p.parse_args(args)

    if '/' not in ns.repo:
        raise ValueError(f'repo must be owner/name, got {ns.repo!r}')
    owner, name = ns.repo.split('/', 1)

    cmd = ['gh', 'issue', 'view', str(ns.issue_number), '--repo', f'{owner}/{name}',
           '--json', 'number,title,body,state,labels,assignees,createdAt,updatedAt,url,author,comments,reactionGroups']
    r = run_cli(cmd)
    if r.returncode != 0:
        raise RuntimeError(f'gh issue view failed: {r.stderr.strip()}')

    issue_data = json.loads(r.stdout)
    issue_data['comments'] = comment_count(issue_data.get('comments'))

    # Fetch repo structure
    repo_cmd = ['gh', 'api', f'/repos/{owner}/{name}/contents', '--jq', '.[] | select(.type=="dir") | .path']
    repo_result = run_cli(repo_cmd)
    dirs = repo_result.stdout.strip().split('\n') if repo_result.returncode == 0 else []

    # Create analysis prompt for planner subagent
    prompt = f"""Analyze this GitHub issue and create an implementation plan:

ISSUE:
- Number: #{issue_data['number']}
- Title: {issue_data['title']}
- Body: {issue_data['body']}
- Labels: {[l['name'] for l in issue_data.get('labels', [])]}
- Repository: {owner}/{name}
- Directories: {dirs}

Create a detailed implementation plan with subtasks, dependencies, and files to modify.
Output as JSON with:
- subtasks: array of {{id, description, type, dependencies[], parallel, assigned_role, files_affected[]}}
- interfaces: key interfaces and data structures
- approach: implementation approach
- complexity: low/medium/high
"""

    plan_result = await call_subagent('issue_planner', prompt)

    output = {
        'issue': issue_data,
        'plan': plan_result,
        'repository': f'{owner}/{name}',
    }

    if emit:
        print(json.dumps(output, indent=2))
    return output


async def handle_implement_issue(args: List[str]) -> Dict[str, Any]:
    p = argparse.ArgumentParser(prog='implement-issue')
    p.add_argument('repo')
    p.add_argument('issue_number', type=int)
    p.add_argument('--base-branch', default=None)
    p.add_argument('--work-dir', default=None)
    p.add_argument('--dry-run', action='store_true')
    ns = p.parse_args(args)

    owner, repo = ns.repo.split('/', 1)
    task_id = str(uuid.uuid4())[:8]

    cfg = load_skill_config()
    delivery_mode = cfg.get('delivery', {}).get('mode', 'pull-request')
    base_branch = ns.base_branch or cfg.get('delivery', {}).get('base_branch', 'main')
    output_dir = Path(cfg.get('checkpoint', {}).get('output_dir', '.opencode/github_issue_output'))
    state_manager = StateManager(output_dir=str(output_dir))
    wave_guard = WaveGuard(
        max_retries=cfg.get('guardrails', {}).get('max_agent_retries', 2),
        require_file_changes=cfg.get('guardrails', {}).get('require_file_changes', True)
    )
    acceptance_guard = AcceptanceGuard(
        max_rounds=cfg.get('acceptance', {}).get('max_rounds', 2)
    )
    compliance_checker = ComplianceChecker(cfg)

    request = f'Implement issue #{ns.issue_number} in {owner}/{repo}'
    state_manager.init(task_id, request)

    reports_dir = output_dir / task_id / 'reports'
    work_dir = resolve_work_dir(owner, repo, ns.work_dir, output_dir, task_id)

    try:
        # The test setup of the incoming repository decides whether the change
        # can be verified at all - it is checked again before the delivery.
        repo_test_setup = detect_test_setup(work_dir)

        # Phase 1: Fetch issue
        state_manager.checkpoint(task_id, Phase.FETCH, PhaseStatus.RUNNING)
        issue_result = await handle_analyze_issue(
            [f'{owner}/{repo}', str(ns.issue_number), '--dry-run'], emit=False)
        issue = issue_result['issue']
        state_manager.checkpoint(task_id, Phase.FETCH, PhaseStatus.DONE, artifact='issue.json')

        if str(issue.get('state', '')).lower() == 'closed':
            raise PipelineBlocked(
                f'issue #{ns.issue_number} is already closed - nothing to implement')

        # Phase 2: Plan
        state_manager.checkpoint(task_id, Phase.PLAN, PhaseStatus.RUNNING)
        plan = issue_result.get('plan', {})
        subtasks = plan.get('subtasks', []) if isinstance(plan, dict) else []
        if not subtasks:
            raise PipelineBlocked('the planner returned no subtasks - nothing to implement')
        state_manager.checkpoint(task_id, Phase.PLAN, PhaseStatus.DONE, artifact='plan.json')

        # Phase 3: Research
        state_manager.checkpoint(task_id, Phase.RESEARCH, PhaseStatus.RUNNING)
        research_targets = [st for st in subtasks if st.get('parallel', True)]
        research_prompts = [f"""Research best practices for this subtask:

SUBTASK: {st['description']}
TYPE: {st.get('type', 'implementation')}
ISSUE: #{ns.issue_number} - {issue['title']}
REPO: {owner}/{repo}

Return your findings, patterns, libraries and considerations as JSON with a
"findings" array.""" for st in research_targets]
        research_report, research_reports = await run_wave(
            'research', 'issue_researcher', research_prompts, aggregate_research,
            wave_guard, reports_dir / 'research.json', work_dir)
        research_results = {st['id']: report
                            for st, report in zip(research_targets, research_reports)}
        state_manager.checkpoint(task_id, Phase.RESEARCH, PhaseStatus.DONE,
                                 artifact='research.json')

        # Phase 4: Implementation with critic refinement
        state_manager.checkpoint(task_id, Phase.IMPLEMENT, PhaseStatus.RUNNING)
        max_iterations = cfg.get('refinement', {}).get('max_iterations', 2)
        approval_threshold = cfg.get('refinement', {}).get('approval_threshold', 8.0)
        worker_outputs: Dict[str, Any] = {}
        critic_reviews: Dict[str, Any] = {}
        iteration = 0

        while True:
            worker_prompts = [worker_prompt(st, ns.issue_number, issue['title'],
                                            research_results.get(st['id'], {}),
                                            iteration, critic_reviews.get(st['id'], {}))
                              for st in subtasks]
            implement_report, reports = await run_wave(
                'implement', 'issue_worker', worker_prompts,
                lambda reps, probs: aggregate_implement(reps, probs, work_dir),
                wave_guard, reports_dir / 'implement.json', work_dir)
            worker_outputs = {st['id']: report for st, report in zip(subtasks, reports)}

            if iteration >= max_iterations:
                break

            # Critic review
            state_manager.checkpoint(task_id, Phase.REVIEW, PhaseStatus.RUNNING)
            critic_prompts = [f"""Review this implementation:

CODE: {json.dumps(worker_outputs.get(st['id'], {}))}
SUBTASK: {st['description']}
ISSUE: #{ns.issue_number}
ITERATION: {iteration}

Check for: correctness, security, performance, maintainability, AI compliance
(issue refs, working-on comments, tests).
Output scores (1-10), issues, suggestions, and approval as JSON with
"approved" and "overall_score".""" for st in subtasks]
            reviews = []
            for prompt in critic_prompts:
                reviews.append(await call_subagent_with_retry(
                    'issue_critic', prompt, ['approved', 'overall_score'],
                    max_retries=wave_guard.max_retries, work_dir=work_dir))
            critic_reviews = {st['id']: review for st, review in zip(subtasks, reviews)}

            approved = [bool(r.get('approved')) and float(r.get('overall_score', 0)) >= approval_threshold
                        for r in reviews]
            if all(approved):
                state_manager.checkpoint(task_id, Phase.REVIEW, PhaseStatus.DONE,
                                         artifact='reviews.json')
                break

            state_manager.checkpoint(task_id, Phase.REVIEW, PhaseStatus.FAILED,
                                     note='critic requested refinement')
            iteration += 1

        state_manager.checkpoint(task_id, Phase.IMPLEMENT, PhaseStatus.DONE,
                                 artifact='implementation.json')

        # Phase 5: Optimization
        state_manager.checkpoint(task_id, Phase.OPTIMIZE, PhaseStatus.RUNNING)
        optimize_prompts = [f"""Optimize this implementation:

CODE: {json.dumps(worker_outputs.get(st['id'], {}))}
FOCUS: performance, memory, scalability, maintainability
ISSUE: #{ns.issue_number}

Edit the real files in the repository and return the optimized files plus the
list of optimizations as JSON with "optimizations" and "files"."""
                            for st in subtasks]
        optimize_report, optimized = await run_wave(
            'optimize', 'issue_optimizer', optimize_prompts,
            lambda reps, probs: aggregate_optimize(reps, probs, work_dir),
            wave_guard, reports_dir / 'optimize.json', work_dir)
        state_manager.checkpoint(task_id, Phase.OPTIMIZE, PhaseStatus.DONE,
                                 artifact='optimized.json')

        # Phase 6: Verification (failures route back to the worker)
        verification = await verify_phase(
            state_manager, task_id, subtasks, worker_outputs, issue, ns.issue_number,
            optimized, work_dir, reports_dir, wave_guard, cfg)
        state_manager.checkpoint(task_id, Phase.VERIFY, PhaseStatus.DONE,
                                 artifact='verification.json')

        # Phase 7: Aggregation
        state_manager.checkpoint(task_id, Phase.AGGREGATE, PhaseStatus.RUNNING)
        aggregate_prompt = f"""Combine all optimized components into final deliverable:

OPTIMIZED: {json.dumps(optimize_report.get('files', {}))}
ISSUE: #{ns.issue_number} - {issue['title']}
REPO: {owner}/{repo}

Make sure the repository is coherent, the tests pass and the documentation is
updated. Return the project structure, tests, docs, commit message and PR
title/body as JSON with "project_structure"."""
        final = await call_subagent_with_retry(
            'issue_aggregator', aggregate_prompt, ['project_structure'],
            max_retries=wave_guard.max_retries, work_dir=work_dir)
        write_json_report(reports_dir / 'aggregate.json', final)
        state_manager.checkpoint(task_id, Phase.AGGREGATE, PhaseStatus.DONE,
                                 artifact='final.json')

        # Phase 8: Acceptance
        acceptance = await acceptance_phase(
            state_manager, task_id, issue, ns.issue_number, plan, final,
            subtasks, worker_outputs, optimized, verification, work_dir,
            reports_dir, wave_guard, acceptance_guard, cfg)

        # Phase 9: PR creation
        state_manager.checkpoint(task_id, Phase.PR_CREATION, PhaseStatus.RUNNING)
        pr_result = await deliver(
            pr_creator=PRCreator(owner, repo, base_branch, work_dir=str(work_dir)),
            issue_number=ns.issue_number,
            issue_title=issue['title'],
            base_branch=base_branch,
            delivery_mode=delivery_mode,
            work_dir=work_dir,
            implement_report=implement_report,
            optimize_report=optimize_report,
            verification=verification,
            compliance_checker=compliance_checker,
            repo_test_setup=repo_test_setup,
            dry_run=ns.dry_run,
        )
        state_manager.checkpoint(task_id, Phase.PR_CREATION, PhaseStatus.DONE,
                                 artifact='pr.json')

        output = {
            'task_id': task_id,
            'issue': issue,
            'plan': plan,
            'research': research_results,
            'implementation': worker_outputs,
            'optimized': optimize_report.get('reports', optimized),
            'verification': verification,
            'final': final,
            'acceptance': acceptance,
            'compliance': pr_result.get('compliance', {}),
            'pr': pr_result.get('pr'),
            'branch': pr_result.get('branch'),
            'delivery_mode': pr_result.get('delivery_mode', delivery_mode),
            'changed_files': pr_result.get('files_changed', []),
        }
        print(json.dumps(output, indent=2, default=str))
        return output

    except Exception as e:
        state_manager.checkpoint(task_id, Phase.PR_CREATION, PhaseStatus.FAILED, note=str(e))
        raise


def worker_prompt(subtask: Dict[str, Any], issue_number: int, issue_title: str,
                  research: Dict[str, Any], iteration: int,
                  review: Dict[str, Any]) -> str:
    """Build the worker prompt for one subtask."""
    feedback = ''
    if review:
        feedback = (f'\nCRITIC FEEDBACK:\n{json.dumps(review)}\n'
                    'Address every point the critic raises.\n')
    return f"""Implement this subtask:

SUBTASK: {subtask.get('description', '')}
TYPE: {subtask.get('type', 'implementation')}
ISSUE: #{issue_number} - {issue_title}
RESEARCH: {json.dumps(research)}
ITERATION: {iteration}
{feedback}
Edit the real files in the repository with the edit and write tools and write
unit tests for them. Add an AI compliance comment to every changed source
file, for example "# Working on: #{issue_number} - Implementing {subtask.get('description', 'the fix')[:60]}"
(use the comment syntax of the file's language).

Return the changed files and a short summary as JSON with "files" (a list of
the paths you created or edited) and "summary"."""


async def verify_phase(state_manager: StateManager, task_id: str, subtasks: List[Dict[str, Any]],
                       worker_outputs: Dict[str, Any], issue: Dict[str, Any], issue_number: int,
                       optimized: List[Dict[str, Any]], work_dir: Path, reports_dir: Path,
                       wave_guard: WaveGuard, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Run the tester wave; route failures back to the worker."""
    max_fix_rounds = cfg.get('verification', {}).get('max_fix_rounds', 2)
    fix_round = 0

    while True:
        state_manager.checkpoint(task_id, Phase.VERIFY, PhaseStatus.RUNNING)
        verify_prompt = f"""Verify the implementation. Run build, tests and lint.

PROJECT: {json.dumps([r.get('files', []) for r in optimized])}
ORIGINAL REQUEST: Implement issue #{issue_number} - {issue['title']}

Run the project's real test command. Return a pass/fail report as JSON with
"status" ("pass" or "fail"), "commands" (the commands you ran with their exit
codes), "failures" (each naming the file that owns the failure) and
"log_excerpt"."""
        _, reports = await run_wave(
            'verify', 'issue_tester', [verify_prompt], aggregate_verify,
            wave_guard, reports_dir / 'verify.json', work_dir)
        verification = reports[0] if reports else {}
        status = str(verification.get('status', '')).lower()

        if status in ('pass', 'passed', 'ok', 'success'):
            state_manager.checkpoint(task_id, Phase.VERIFY, PhaseStatus.DONE,
                                     artifact='verification.json')
            return verification

        log = verification.get('log_excerpt', '')
        failures = verification.get('failures', [])
        note = f'verification failed: {log}' if log else 'verification failed'
        state_manager.checkpoint(task_id, Phase.VERIFY, PhaseStatus.FAILED, note=note)

        if fix_round >= max_fix_rounds:
            raise PipelineBlocked(
                f'verification failed after {fix_round} fix round(s): {note}; '
                f'failures: {json.dumps(failures, default=str)}')

        fix_round += 1
        fix_prompts = [worker_prompt(st, issue_number, issue['title'],
                                      {}, fix_round,
                                      {'failures': failures, 'log_excerpt': log})
                       for st in subtasks]
        await run_wave(
            'implement', 'issue_worker', fix_prompts,
            lambda reps, probs: aggregate_implement(reps, probs, work_dir),
            wave_guard, reports_dir / 'implement.json', work_dir)


async def acceptance_phase(state_manager: StateManager, task_id: str, issue: Dict[str, Any],
                           issue_number: int, plan: Dict[str, Any], final: Dict[str, Any],
                           subtasks: List[Dict[str, Any]], worker_outputs: Dict[str, Any],
                           optimized: List[Dict[str, Any]], verification: Dict[str, Any],
                           work_dir: Path, reports_dir: Path, wave_guard: WaveGuard,
                           acceptance_guard: AcceptanceGuard,
                           cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Run the acceptance gate; loop back to the worker when the work is incomplete."""
    request = f'Implement issue #{issue_number} - {issue["title"]}'
    acceptance_path = reports_dir / 'acceptance.json'
    round_num = 0

    while True:
        state_manager.checkpoint(task_id, Phase.ACCEPTANCE, PhaseStatus.RUNNING)
        acceptance_prompt = f"""Check the deliverable against the original request.

REQUEST: {request}
PLAN: {json.dumps(plan)}
IMPLEMENTATION: {json.dumps(worker_outputs)}
VERIFICATION: {json.dumps(verification)}
DELIVERABLE: {json.dumps(final)}

Report the deliverable as JSON with "done" (true only when every requested
capability is present and tested), "missing" (a list of concrete gaps) and
"route" (the phase that should fix them)."""
        report = await call_subagent_with_retry(
            'issue_acceptor', acceptance_prompt, ['done'],
            max_retries=wave_guard.max_retries, work_dir=work_dir)
        write_json_report(acceptance_path, report)

        result = acceptance_guard.validate_acceptance(
            str(acceptance_path), round_num, request, plan)

        if result.decision == AcceptanceDecision.PROCEED:
            state_manager.checkpoint(task_id, Phase.ACCEPTANCE, PhaseStatus.DONE,
                                     artifact='acceptance.json')
            return report

        note = f'acceptance not satisfied: {"; ".join(result.missing) or result.notes}'
        state_manager.checkpoint(task_id, Phase.ACCEPTANCE, PhaseStatus.FAILED, note=note)

        if result.decision == AcceptanceDecision.ESCALATE:
            raise PipelineBlocked(note)

        # LOOP - re-run the routed phase with the acceptance feedback.
        round_num += 1
        route = result.route or 'implement'
        if route not in ('implement', 'optimize', 'aggregate'):
            route = 'implement'
        fix_prompts = [worker_prompt(st, issue_number, issue['title'], {}, round_num,
                                      {'acceptance_missing': result.missing,
                                       'route': route})
                       for st in subtasks]
        await run_wave(
            'implement', 'issue_worker', fix_prompts,
            lambda reps, probs: aggregate_implement(reps, probs, work_dir),
            wave_guard, reports_dir / 'implement.json', work_dir)


async def deliver(pr_creator: PRCreator, issue_number: int, issue_title: str,
                  base_branch: str, delivery_mode: str, work_dir: Path,
                  implement_report: Dict[str, Any], optimize_report: Dict[str, Any],
                  verification: Dict[str, Any], compliance_checker: ComplianceChecker,
                  repo_test_setup: Optional[str] = None,
                  dry_run: bool = False) -> Dict[str, Any]:
    """Create the branch, commit the changes and deliver the pull request."""
    files: Dict[str, str] = {}
    for report in (implement_report, optimize_report):
        for path, content in (report.get('files') or {}).items():
            if isinstance(content, str):
                files[path] = content

    # Refresh from disk: the agents work on the real repository.
    for path in list(files):
        full = work_dir / path
        if full.is_file():
            try:
                files[path] = full.read_text(encoding='utf-8')
            except OSError:
                continue

    changed = changed_file_paths(work_dir) or sorted(files)
    if not files and not changed:
        raise PipelineBlocked(
            f'issue #{issue_number} appears to be already fixed - no files changed')

    if len(changed) > MAX_CHANGED_FILES:
        raise PipelineBlocked(
            f'refusing to deliver: the change touches {len(changed)} files '
            f'(limit {MAX_CHANGED_FILES})')

    if not repo_test_setup:
        raise PipelineBlocked(
            'refusing to deliver: the repository has no test setup, so the change '
            'cannot be verified')

    branch_name = pr_creator.generate_branch_name(issue_number, issue_title)
    commit_message = pr_creator.generate_commit_message(
        issue_number, issue_title,
        description=f'Implemented #{issue_number} with the github_issue_automation pipeline.')
    pr_body = pr_creator.generate_pr_body(
        issue_number, issue_title,
        changes_summary='\n'.join(f'- `{path}`' for path in sorted(changed)),
        test_summary=json.dumps(verification.get('commands', []), default=str))

    files = inject_working_on(files, issue_number, f'Implementing {issue_title}')
    compliance = compliance_checker.check(
        issue_number, files, commit_message,
        changed_docs=[p for p in changed if p.lower().endswith('.md')],
        tests_run=[str(c.get('cmd', c)) for c in verification.get('commands', [])
                   if isinstance(c, dict)])

    pr_info = PRInfo(
        issue_number=issue_number,
        issue_title=issue_title,
        branch_name=branch_name,
        base_branch=base_branch,
        title=f'fix: {issue_title} (#{issue_number})',
        body=pr_body,
    )
    commits = [CommitInfo(message=commit_message, files=files)]

    if dry_run:
        return {
            'branch': branch_name,
            'delivery_mode': delivery_mode,
            'dry_run': True,
            'pr': None,
            'files_changed': changed,
            'compliance': {'passed': compliance.passed, 'violations': compliance.violations},
        }

    result = pr_creator.full_workflow(pr_info, commits, delivery_mode=delivery_mode)
    result['files_changed'] = changed
    result['compliance'] = {'passed': compliance.passed, 'violations': compliance.violations}
    return result


async def handle_create_pr(args: List[str]) -> Dict[str, Any]:
    p = argparse.ArgumentParser(prog='create-pr')
    p.add_argument('repo')
    p.add_argument('branch')
    p.add_argument('issue_number', type=int)
    p.add_argument('--base-branch', default='main')
    p.add_argument('--title')
    p.add_argument('--body-file')
    p.add_argument('--dry-run', action='store_true')
    ns = p.parse_args(args)

    owner, repo = ns.repo.split('/', 1)

    cmd = ['gh', 'issue', 'view', str(ns.issue_number), '--repo', f'{owner}/{repo}', '--json', 'title']
    r = run_cli(cmd)
    issue_title = json.loads(r.stdout)['title'] if r.returncode == 0 else f'Issue #{ns.issue_number}'

    pr_creator = PRCreator(owner, repo, ns.base_branch)

    pr_info = PRInfo(
        issue_number=ns.issue_number,
        issue_title=issue_title,
        branch_name=ns.branch,
        base_branch=ns.base_branch,
        title=ns.title or f'fix: {issue_title} (#{ns.issue_number})',
        body='',
    )

    if ns.body_file:
        with open(ns.body_file) as f:
            pr_info.body = f.read()
    else:
        pr_info.body = pr_creator.generate_pr_body(ns.issue_number, issue_title, 'See commits for details')

    result = pr_creator.create_pr(pr_info)

    print(json.dumps(result, indent=2))
    return result


async def handle_auto_resolve(args: List[str]) -> Dict[str, Any]:
    p = argparse.ArgumentParser(prog='auto-resolve')
    p.add_argument('repo')
    p.add_argument('--labels', default=None)
    p.add_argument('--max-issues', type=int, default=5)
    p.add_argument('--base-branch', default='main')
    p.add_argument('--dry-run', action='store_true')
    ns = p.parse_args(args)

    labels_str = ','.join([x for x in ns.labels.split(',') if x.strip()]) if ns.labels else None
    issues_result = await handle_fetch_issues([
        ns.repo,
        '--labels', labels_str or '',
        '--limit', str(ns.max_issues),
    ], emit=False)

    results = []
    for issue in issues_result['issues'][:ns.max_issues]:
        try:
            result = await handle_implement_issue([
                ns.repo,
                str(issue['number']),
                '--base-branch', ns.base_branch,
                '--dry-run' if ns.dry_run else '',
            ])
            results.append({'issue': issue['number'], 'status': 'success', 'result': result})
        except Exception as e:
            results.append({'issue': issue['number'], 'status': 'failed', 'error': str(e)})

    output = {
        'repository': ns.repo,
        'processed': len(results),
        'results': results,
    }

    print(json.dumps(output, indent=2, default=str))
    return output


async def handle_status(args: List[str]) -> Dict[str, Any]:
    p = argparse.ArgumentParser(prog='status')
    p.add_argument('task_id', nargs='?')
    ns = p.parse_args(args)

    state_manager = StateManager()

    if ns.task_id:
        result = state_manager.show(ns.task_id)
        if result:
            print(json.dumps(result, indent=2))
            return result
        else:
            print(f'Task {ns.task_id} not found')
            return {'error': 'Task not found'}
    else:
        tasks = state_manager.list_tasks()
        print(json.dumps(tasks, indent=2))
        return {'tasks': tasks}


async def handle_doctor(args: List[str]) -> Dict[str, Any]:
    checks = []

    def add(name, ok, detail='', warn=False):
        checks.append({'check': name,
                       'status': 'ok' if ok else ('warn' if warn else 'fail'),
                       **({'detail': detail} if detail else {})})

    def check_tool(cmd):
        """Run a tool and report its outcome without raising."""
        try:
            r = run_cli(cmd)
        except RuntimeError as e:
            return 1, str(e)
        if r.returncode == 0:
            return 0, r.stdout.strip().splitlines()[0] if r.stdout.strip() else 'ok'
        return r.returncode, r.stderr.strip() or 'not installed'

    for tool in ('gh', 'git'):
        code, detail = check_tool(resolve_command(tool) + ['--version'])
        add(f'{tool} CLI', code == 0, detail)

    code, detail = check_tool(['gh', 'auth', 'status'])
    add('gh auth', code == 0, 'authenticated' if code == 0 else 'run: gh auth login', warn=code != 0)

    for key in ('user.name', 'user.email'):
        try:
            r = run_cli(['git', 'config', key])
            val = r.stdout.strip()
        except RuntimeError:
            val = ''
        add(f'git config {key}', bool(val), val, warn=not val)

    add('GITHUB_TOKEN', bool(os.environ.get('GITHUB_TOKEN')),
        'set (API path available)' if os.environ.get('GITHUB_TOKEN') else 'unset - using gh CLI auth',
        warn=not os.environ.get('GITHUB_TOKEN'))

    code, detail = check_tool(resolve_command('opencode') + ['--version'])
    add('opencode CLI', code == 0,
        detail if code == 0 else 'not installed (subagents cannot run)')

    # Files AND handler-name resolution
    import yaml
    cfg = yaml.safe_load((SKILL_DIR / 'skill.yaml').read_text(encoding='utf-8'))
    for f in ('skill.yaml', 'SKILL.md', 'handlers.py', 'README.md',
              'scripts/__init__.py', 'scripts/state.py', 'scripts/guard.py',
              'scripts/config.py', 'scripts/github_api.py', 'scripts/pr_creator.py'):
        add(f'file: {f}', (SKILL_DIR / f).exists())

    for c in cfg.get('commands', []):
        fn = c.get('handler', '')
        found = fn if hasattr(sys.modules[__name__], fn) else ('handle_' + fn if hasattr(sys.modules[__name__], 'handle_' + fn) else None)
        add(f"handler: {c['name']} -> {fn}", found is not None,
            found or 'NOT RESOLVABLE (skill.yaml/handlers.py name mismatch)')

    for role in cfg.get('subagents', []):
        name = role.get('name')
        mapped = AGENT_MAP.get(name)
        add(f'agent: {name} -> {mapped}', bool(mapped),
            mapped or 'NO OPENCODE SUBAGENT MAPPED')

    failures = [c for c in checks if c['status'] == 'fail']
    warnings = [c for c in checks if c['status'] == 'warn']
    out = {'healthy': not failures,
           'summary': {'ok': sum(c['status'] == 'ok' for c in checks),
                       'warn': len(warnings), 'fail': len(failures)},
           'checks': checks}
    print(json.dumps(out, indent=2))
    return out


# Main command router
COMMANDS = {
    'fetch-issues': handle_fetch_issues,
    'analyze-issue': handle_analyze_issue,
    'implement-issue': handle_implement_issue,
    'create-pr': handle_create_pr,
    'auto-resolve': handle_auto_resolve,
    'status': handle_status,
    'doctor': handle_doctor,
}


def main():
    if len(sys.argv) < 2:
        print('Usage: python handlers.py <command> [args...]', file=sys.stderr)
        print(f'Available commands: {", ".join(COMMANDS.keys())}', file=sys.stderr)
        sys.exit(1)

    command = sys.argv[1]
    args = sys.argv[2:]

    if command not in COMMANDS:
        print(f'Unknown command: {command}', file=sys.stderr)
        sys.exit(1)

    try:
        asyncio.run(COMMANDS[command](args))
    except Exception as e:
        print(f'Error: {e}', file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
