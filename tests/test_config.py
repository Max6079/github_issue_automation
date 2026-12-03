"""Unit tests for scripts/config.py - the skill.yaml config reader."""
import pytest

from scripts.config import DEFAULTS, get_config, merged, read_config

SAMPLE = """
name: "sample"
config:
  github:
    api_base_url: "https://example.test/api"
    rate_limit_buffer: 50
  refinement:
    enabled: false
    max_iterations: 4
    approval_threshold: 9.5
  delivery:
    mode: "working-tree"
    base_branch: "develop"
"""


@pytest.fixture()
def sample_yaml(tmp_path):
    path = tmp_path / 'skill.yaml'
    path.write_text(SAMPLE, encoding='utf-8')
    return path


def test_read_config_parses_nested_groups(sample_yaml):
    cfg = read_config(sample_yaml)

    assert cfg['github']['api_base_url'] == 'https://example.test/api'
    assert cfg['github']['rate_limit_buffer'] == 50
    assert cfg['refinement']['enabled'] is False
    assert cfg['refinement']['approval_threshold'] == 9.5
    assert cfg['delivery']['mode'] == 'working-tree'


def test_read_config_ignores_sections_other_than_config(sample_yaml):
    cfg = read_config(sample_yaml)

    assert 'name' not in cfg
    assert 'sample' not in cfg


def test_read_config_returns_empty_for_a_missing_file(tmp_path):
    assert read_config(tmp_path / 'missing.yaml') == {}


def test_merged_keeps_the_defaults_for_absent_groups(sample_yaml):
    cfg = merged(sample_yaml)

    assert cfg['parallel']['max_concurrent_agents'] == DEFAULTS['parallel']['max_concurrent_agents']
    assert cfg['guardrails']['max_agent_retries'] == DEFAULTS['guardrails']['max_agent_retries']


def test_merged_overrides_the_defaults(sample_yaml):
    cfg = merged(sample_yaml)

    assert cfg['refinement']['max_iterations'] == 4
    assert cfg['delivery']['mode'] == 'working-tree'
    assert cfg['delivery']['base_branch'] == 'develop'


def test_merged_does_not_mutate_the_defaults(sample_yaml):
    merged(sample_yaml)

    assert DEFAULTS['refinement']['max_iterations'] == 2
    assert DEFAULTS['delivery']['mode'] == 'pull-request'


def test_get_config_returns_one_group(sample_yaml):
    assert get_config('delivery', sample_yaml)['mode'] == 'working-tree'
    assert get_config('nope', sample_yaml) == {}


def test_the_shipped_skill_yaml_is_valid():
    cfg = merged()

    assert cfg['delivery']['mode'] in ('pull-request', 'working-tree')
    assert cfg['guardrails']['max_agent_retries'] == 2
    assert cfg['acceptance']['max_rounds'] == 2
    assert cfg['refinement']['approval_threshold'] == 8.0
    assert cfg['verification']['max_fix_rounds'] == 2
