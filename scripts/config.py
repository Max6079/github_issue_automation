#!/usr/bin/env python3
"""
Configuration reader for GitHub Issue Automation skill.
Reads the nested `config:` mapping from skill.yaml (stdlib-only).
"""
from __future__ import annotations
import re
from pathlib import Path
from typing import Any, Dict, Optional

# Default configuration (matches skill.yaml config block)
DEFAULTS: Dict[str, Any] = {
    "github": {
        "api_base_url": "https://api.github.com",
        "graphql_url": "https://api.github.com/graphql",
        "rate_limit_buffer": 100,
    },
    "parallel": {
        "max_concurrent_agents": 6,
        "researcher_workers": 2,
        "worker_workers": 3,
        "critic_workers": 2,
        "optimizer_workers": 1,
    },
    "refinement": {
        "enabled": True,
        "max_iterations": 2,
        "approval_threshold": 8.0,
    },
    "verification": {
        "enabled": True,
        "max_fix_rounds": 2,
        "run_related_tests": True,
    },
    "checkpoint": {
        "enabled": True,
        "output_dir": ".opencode/github_issue_output",
    },
    "delivery": {
        "mode": "pull-request",
        "base_branch": "main",
        "auto_merge": False,
        "delete_branch_after_merge": True,
    },
    "compliance": {
        "require_issue_references": True,
        "require_working_on_comments": True,
        "require_descriptive_commits": True,
        "require_tests": True,
        "require_docs_update": True,
        "commit_message_template": "fix: {issue_title} (#{issue_number})\n\n{description}\n\nCloses #{issue_number}",
    },
    "guardrails": {
        "enabled": True,
        "max_agent_retries": 2,
        "require_file_changes": True,
    },
    "acceptance": {
        "enabled": True,
        "max_rounds": 2,
    },
    "output": {
        "save_intermediate": True,
        "output_dir": ".opencode/github_issue_output",
    },
}


def _coerce(raw: str) -> Any:
    """Convert YAML scalar string to Python value."""
    value = raw.strip().strip('"').strip("'")
    if value.lower() in ("true", "false"):
        return value.lower() == "true"
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def read_config(path: Optional[Path] = None) -> Dict[str, Any]:
    """Read the nested `config:` mapping from skill.yaml (2-space indent, flat scalars)."""
    target = Path(path) if path else Path(__file__).resolve().parents[1] / "skill.yaml"
    if not target.exists():
        return {}

    section: Optional[str] = None
    out: Dict[str, Any] = {}
    for raw in target.read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if not raw.startswith((" ", "\t")):
            section = raw.strip().rstrip(":")
            continue
        if section != "config" or ":" not in raw:
            continue
        indent = len(raw) - len(raw.lstrip())
        key, _, value = raw.strip().partition(":")
        key = key.strip()
        if value.strip() == "" and indent <= 2:
            out.setdefault(key, {})
        elif value.strip():
            groups = [k for k, v in out.items() if isinstance(v, dict) and v is not None]
            if groups:
                out[groups[-1]][key] = _coerce(value)
    return out


def merged(path: Optional[Path] = None) -> Dict[str, Any]:
    """Return defaults deep-merged with skill.yaml config."""
    cfg = {k: dict(v) for k, v in DEFAULTS.items()}
    for group, values in read_config(path).items():
        cfg.setdefault(group, {}).update(values)
    return cfg


def get_config(group: str, path: Optional[Path] = None) -> Dict[str, Any]:
    """Get a specific config group."""
    return merged(path).get(group, {})


def main():
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description="Read GitHub Issue Automation config")
    parser.add_argument("--group", help="Config group to print (github, parallel, etc.)")
    parser.add_argument("--file", help="Path to skill.yaml (default: ../skill.yaml)")
    parser.add_argument("--json", action="store_true", help="Output as JSON")

    args = parser.parse_args()
    path = Path(args.file) if args.file else None
    cfg = merged(path)

    if args.group:
        cfg = cfg.get(args.group, {})

    if args.json:
        print(json.dumps(cfg, indent=2))
    else:
        for k, v in cfg.items():
            if isinstance(v, dict):
                print(f"{k}:")
                for k2, v2 in v.items():
                    print(f"  {k2}: {v2}")
            else:
                print(f"{k}: {v}")


if __name__ == "__main__":
    main()