#!/usr/bin/env python3
"""
Doctor check for GitHub Issue Automation skill.
Validates installation, dependencies, and configuration.
"""
import json
import sys
import subprocess
import os
from pathlib import Path
from typing import Dict, Any, List

SKILL_DIR = Path(__file__).parent.parent


def check_command(cmd: List[str], name: str) -> Dict[str, Any]:
    """Run a command and return check result."""
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            return {"check": name, "status": "ok", "version": result.stdout.strip()}
        else:
            return {"check": name, "status": "fail", "error": result.stderr.strip()}
    except FileNotFoundError:
        return {"check": name, "status": "fail", "error": "Command not found"}
    except Exception as e:
        return {"check": name, "status": "fail", "error": str(e)}


def check_file(path: Path, name: str) -> Dict[str, Any]:
    """Check if a file exists."""
    if path.exists():
        return {"check": name, "status": "ok"}
    else:
        return {"check": name, "status": "fail", "error": "File not found"}


def check_git_config(key: str) -> Dict[str, Any]:
    """Check git config value."""
    try:
        result = subprocess.run(["git", "config", key], capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip():
            return {"check": f"git config {key}", "status": "ok", "value": result.stdout.strip()}
        else:
            return {"check": f"git config {key}", "status": "warn", "error": "Not set"}
    except Exception as e:
        return {"check": f"git config {key}", "status": "fail", "error": str(e)}


def check_env_var(name: str) -> Dict[str, Any]:
    """Check environment variable."""
    value = os.environ.get(name)
    if value:
        # Mask token for display
        masked = value[:4] + "*" * (len(value) - 8) + value[-4:] if len(value) > 8 else "***"
        return {"check": name, "status": "ok", "value": masked}
    else:
        return {"check": name, "status": "warn", "note": "Not set (optional if gh auth works)"}


def check_skill_yaml() -> Dict[str, Any]:
    """Validate skill.yaml syntax."""
    import re
    skill_path = SKILL_DIR / "skill.yaml"
    if not skill_path.exists():
        return {"check": "skill.yaml syntax", "status": "fail", "error": "File not found"}

    try:
        content = skill_path.read_text(encoding="utf-8")
        # Check required sections
        required = ["name:", "version:", "description:", "subagents:", "commands:", "config:"]
        missing = [r for r in required if r not in content]
        if missing:
            return {"check": "skill.yaml syntax", "status": "fail", "error": f"Missing sections: {missing}"}

        # Check subagents have required fields
        agent_names = []
        for match in re.finditer(r"name:\s*\"([^\"]+)\"", content):
            agent_names.append(match.group(1))

        expected_agents = [
            "issue_fetcher", "issue_planner", "issue_researcher", "issue_worker",
            "issue_critic", "issue_optimizer", "issue_tester", "issue_aggregator", "pr_creator"
        ]
        missing_agents = [a for a in expected_agents if a not in agent_names]
        if missing_agents:
            return {"check": "skill.yaml syntax", "status": "warn", "note": f"Missing agents: {missing_agents}"}

        return {"check": "skill.yaml syntax", "status": "ok", "agents": len(agent_names)}
    except Exception as e:
        return {"check": "skill.yaml syntax", "status": "fail", "error": str(e)}


def main():
    """Run all doctor checks."""
    checks = []

    # External tools
    checks.append(check_command(["gh", "--version"], "gh CLI"))
    checks.append(check_command(["gh", "auth", "status"], "gh auth"))
    checks.append(check_command(["git", "--version"], "git"))

    # Git config
    checks.append(check_git_config("user.name"))
    checks.append(check_git_config("user.email"))

    # Environment
    checks.append(check_env_var("GITHUB_TOKEN"))
    checks.append(check_env_var("GH_TOKEN"))

    # Skill files
    required_files = [
        ("skill.yaml", "skill file: skill.yaml"),
        ("SKILL.md", "skill file: SKILL.md"),
        ("handlers.py", "skill file: handlers.py"),
        ("scripts/__init__.py", "skill file: scripts/__init__.py"),
    ]
    for filename, label in required_files:
        checks.append(check_file(SKILL_DIR / filename, label))

    # Scripts
    script_files = [
        "state.py", "guard.py", "github_api.py", "pr_creator.py", "config.py"
    ]
    for f in script_files:
        checks.append(check_file(SKILL_DIR / "scripts" / f, f"script: {f}"))

    # Validate skill.yaml
    checks.append(check_skill_yaml())

    # Overall health - only fail on actual failures, warns are OK
    has_failures = any(c["status"] == "fail" for c in checks)
    healthy = not has_failures

    output = {"healthy": healthy, "checks": checks}
    print(json.dumps(output, indent=2))

    if not healthy:
        sys.exit(1)


if __name__ == "__main__":
    main()