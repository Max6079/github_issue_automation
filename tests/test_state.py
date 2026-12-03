"""Unit tests for scripts/state.py - checkpoint and resume helper."""
import json

import pytest

from scripts.state import PHASE_ORDER, Phase, PhaseStatus, StateManager


@pytest.fixture()
def manager(tmp_path):
    return StateManager(output_dir=str(tmp_path))


def test_init_writes_the_state_file(tmp_path, manager):
    state = manager.init('abc123', 'Implement issue #1')

    assert state.task_id == 'abc123'
    assert state.request == 'Implement issue #1'
    assert state.next_phase == Phase.PLAN
    assert (tmp_path / 'abc123_state.json').exists()


def test_load_returns_none_for_an_unknown_task(manager):
    assert manager.load('missing') is None
    assert manager.show('missing') is None


def test_checkpoint_advances_the_next_phase(manager):
    manager.init('abc123', 'request')

    manager.checkpoint('abc123', Phase.FETCH, PhaseStatus.DONE, artifact='issue.json')
    state = manager.load('abc123')

    assert state.next_phase == Phase.PLAN
    assert state.phases['fetch'].status == PhaseStatus.DONE
    assert state.phases['fetch'].artifacts == ['issue.json']
    assert state.phases['fetch'].completed_at is not None


def test_checkpoint_keeps_the_first_started_at(manager):
    manager.init('abc123', 'request')

    manager.checkpoint('abc123', Phase.RESEARCH, PhaseStatus.RUNNING)
    first = manager.load('abc123').phases['research'].started_at
    manager.checkpoint('abc123', Phase.RESEARCH, PhaseStatus.FAILED, note='boom')

    state = manager.load('abc123')
    assert state.phases['research'].started_at == first
    assert state.phases['research'].status == PhaseStatus.FAILED
    assert state.phases['research'].note == 'boom'


def test_checkpoint_rejects_an_unknown_task(manager):
    with pytest.raises(ValueError):
        manager.checkpoint('nope', Phase.PLAN, PhaseStatus.RUNNING)


def test_list_tasks_is_sorted_by_update_time(manager):
    manager.init('first', 'one')
    manager.init('second', 'two')
    manager.checkpoint('second', Phase.FETCH, PhaseStatus.DONE)

    tasks = manager.list_tasks()

    assert {t['task_id'] for t in tasks} == {'first', 'second'}
    stamps = [t['updated_at'] for t in tasks]
    assert stamps == sorted(stamps, reverse=True)


def test_show_reports_the_pipeline_flags(manager):
    manager.init('abc123', 'request')
    manager.checkpoint('abc123', Phase.IMPLEMENT, PhaseStatus.DONE)

    shown = manager.show('abc123')
    assert shown['task_id'] == 'abc123'
    assert shown['phases']['implement']['status'] == 'done'
    assert shown['has_worker_outputs'] is False
    assert shown['has_final'] is False


def test_state_file_is_valid_json(tmp_path, manager):
    manager.init('abc123', 'request')
    data = json.loads((tmp_path / 'abc123_state.json').read_text(encoding='utf-8'))

    assert data['task_id'] == 'abc123'
    assert data['next_phase'] == 'plan'
    assert 'fetch' in data['phases']
    assert 'pr_creation' in data['phases']


def test_phase_order_covers_the_whole_pipeline():
    assert PHASE_ORDER == [
        Phase.FETCH,
        Phase.PLAN,
        Phase.RESEARCH,
        Phase.IMPLEMENT,
        Phase.REVIEW,
        Phase.OPTIMIZE,
        Phase.VERIFY,
        Phase.AGGREGATE,
        Phase.ACCEPTANCE,
        Phase.PR_CREATION,
    ]
