"""Unit tests for scripts/guard.py - wave validation and the acceptance loop."""
import json

import pytest

from scripts.guard import (
    AcceptanceDecision,
    AcceptanceGuard,
    GuardDecision,
    WaveGuard,
)


def write_report(tmp_path, name, payload):
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding='utf-8')
    return str(path)


def test_valid_plan_report_proceeds(tmp_path):
    guard = WaveGuard()
    report = write_report(tmp_path, 'plan.json', {'subtasks': [{'id': 'a'}]})

    result = guard.validate_wave('plan', report, 0)

    assert result.decision == GuardDecision.PROCEED
    assert result.problems == []


def test_missing_report_file_is_a_retry(tmp_path):
    guard = WaveGuard(max_retries=2)

    result = guard.validate_wave('research', str(tmp_path / 'nope.json'), 0)

    assert result.decision == GuardDecision.RETRY
    assert 'not found' in result.problems[0]


def test_missing_report_file_escalates_on_the_last_attempt(tmp_path):
    guard = WaveGuard(max_retries=2)

    result = guard.validate_wave('research', str(tmp_path / 'nope.json'), 2)

    assert result.decision == GuardDecision.ESCALATE


def test_invalid_json_is_a_retry(tmp_path):
    guard = WaveGuard()
    path = tmp_path / 'broken.json'
    path.write_text('{not json', encoding='utf-8')

    result = guard.validate_wave('plan', str(path), 0)

    assert result.decision == GuardDecision.RETRY
    assert 'Invalid JSON' in result.problems[0]


def test_missing_contract_field_is_reported(tmp_path):
    guard = WaveGuard()
    report = write_report(tmp_path, 'research.json', {'patterns': []})

    result = guard.validate_wave('research', report, 0)

    assert result.decision == GuardDecision.RETRY
    assert any("Missing required field 'findings'" in p for p in result.problems)


def test_code_phase_without_files_is_a_retry(tmp_path):
    guard = WaveGuard()
    report = write_report(tmp_path, 'implement.json', {'files': {}})

    result = guard.validate_wave('implement', report, 0)

    assert result.decision == GuardDecision.RETRY
    assert 'No files changed in code phase' in result.problems


def test_code_phase_with_empty_files_is_a_retry(tmp_path):
    guard = WaveGuard()
    report = write_report(tmp_path, 'implement.json', {'files': {'a.py': '   '}})

    result = guard.validate_wave('implement', report, 0)

    assert result.decision == GuardDecision.RETRY
    assert 'Files reported but all are empty' in result.problems


def test_code_phase_with_content_proceeds(tmp_path):
    guard = WaveGuard()
    report = write_report(tmp_path, 'implement.json', {'files': {'a.py': 'print(1)'}})

    result = guard.validate_wave('implement', report, 0)

    assert result.decision == GuardDecision.PROCEED


def test_verify_phase_requires_commands(tmp_path):
    guard = WaveGuard()
    report = write_report(tmp_path, 'verify.json', {'status': 'pass', 'commands': []})

    result = guard.validate_wave('verify', report, 0)

    assert result.decision == GuardDecision.RETRY
    assert 'No verification commands executed' in result.problems


def test_verify_phase_with_commands_proceeds(tmp_path):
    guard = WaveGuard()
    report = write_report(tmp_path, 'verify.json',
                          {'status': 'pass', 'commands': [{'cmd': 'pytest -q'}]})

    result = guard.validate_wave('verify', report, 0)

    assert result.decision == GuardDecision.PROCEED


def test_review_phase_requires_approval_and_score(tmp_path):
    guard = WaveGuard()
    report = write_report(tmp_path, 'review.json',
                          {'approved': False, 'overall_score': 9.0})

    result = guard.validate_wave('review', report, 0)

    assert result.decision == GuardDecision.RETRY
    assert any('Review not approved' in p for p in result.problems)


def test_review_phase_with_low_score_is_a_retry(tmp_path):
    guard = WaveGuard()
    report = write_report(tmp_path, 'review.json',
                          {'approved': True, 'overall_score': 7.5})

    result = guard.validate_wave('review', report, 0)

    assert result.decision == GuardDecision.RETRY


def test_validate_file_changes_detects_missing_and_empty_files(tmp_path):
    guard = WaveGuard()
    (tmp_path / 'empty.py').write_text('   ', encoding='utf-8')
    report = {'files': {'empty.py': '   ', 'gone.py': 'x'}}

    problems = guard.validate_file_changes('implement', report, str(tmp_path))

    assert any('gone.py' in p for p in problems)
    assert any('empty.py' in p for p in problems)


def test_validate_file_changes_accepts_real_files(tmp_path):
    guard = WaveGuard()
    (tmp_path / 'a.py').write_text('print(1)', encoding='utf-8')

    problems = guard.validate_file_changes('implement', {'files': {'a.py': 'print(1)'}}, str(tmp_path))

    assert problems == []


def test_acceptance_proceeds_when_done(tmp_path):
    guard = AcceptanceGuard()
    report = write_report(tmp_path, 'acceptance.json', {'done': True, 'missing': []})

    result = guard.validate_acceptance(report, 0, 'request', {})

    assert result.decision == AcceptanceDecision.PROCEED
    assert result.done is True


def test_acceptance_loops_while_rounds_remain(tmp_path):
    guard = AcceptanceGuard(max_rounds=2)
    report = write_report(tmp_path, 'acceptance.json',
                          {'done': False, 'missing': ['src/api.py: no route'], 'route': 'implement'})

    result = guard.validate_acceptance(report, 0, 'request', {})

    assert result.decision == AcceptanceDecision.LOOP
    assert result.route == 'implement'
    assert result.missing == ['src/api.py: no route']


def test_acceptance_escalates_after_the_max_rounds(tmp_path):
    guard = AcceptanceGuard(max_rounds=2)
    report = write_report(tmp_path, 'acceptance.json', {'done': False, 'missing': ['gap']})

    result = guard.validate_acceptance(report, 2, 'request', {})

    assert result.decision == AcceptanceDecision.ESCALATE
    assert 'Max acceptance rounds' in result.notes


def test_acceptance_escalates_on_a_missing_report(tmp_path):
    guard = AcceptanceGuard()

    result = guard.validate_acceptance(str(tmp_path / 'nope.json'), 0, 'request', {})

    assert result.decision == AcceptanceDecision.ESCALATE
    assert result.missing == ['Acceptance report not found']
