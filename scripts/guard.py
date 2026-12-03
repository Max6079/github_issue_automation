#!/usr/bin/env python3
"""
Wave validation and acceptance loop guardrails for GitHub Issue Automation skill.
Ensures every phase produces valid output before pipeline advances.
"""
import json
import sys
import os
from pathlib import Path
from typing import Dict, Any, Optional, List
from dataclasses import dataclass
from enum import Enum
import argparse
import subprocess


class GuardDecision(str, Enum):
    PROCEED = "proceed"
    RETRY = "retry"
    ESCALATE = "escalate"


class AcceptanceDecision(str, Enum):
    PROCEED = "proceed"
    LOOP = "loop"
    ESCALATE = "escalate"


@dataclass
class WaveValidationResult:
    decision: GuardDecision
    phase: str
    attempt: int
    max_retries: int
    problems: List[str] = None
    report: Dict[str, Any] = None

    def __post_init__(self):
        if self.problems is None:
            self.problems = []


@dataclass
class AcceptanceResult:
    decision: AcceptanceDecision
    round_num: int
    max_rounds: int
    done: bool
    missing: List[str] = None
    route: Optional[str] = None
    notes: str = ""

    def __post_init__(self):
        if self.missing is None:
            self.missing = []


class WaveGuard:
    """Validates wave outputs before allowing pipeline to proceed."""

    REQUIRED_CONTRACTS = {
        "plan": ["subtasks"],
        "research": ["findings"],
        "implement": ["files"],
        "review": ["approved", "overall_score"],
        "optimize": ["optimizations", "files"],
        "verify": ["status", "commands"],
        "aggregate": ["project_structure"],
    }

    CODE_PHASES = {"implement", "optimize"}

    def __init__(self, max_retries: int = 2, require_file_changes: bool = True):
        self.max_retries = max_retries
        self.require_file_changes = require_file_changes

    def validate_wave(
        self,
        phase: str,
        report_file: str,
        attempt: int,
        skill_dir: str = ".",
    ) -> WaveValidationResult:
        """Validate a wave's report file."""
        problems = []

        # 1. Check report file exists and is valid JSON
        report_path = Path(report_file)
        if not report_path.exists():
            return WaveValidationResult(
                decision=GuardDecision.RETRY if attempt < self.max_retries else GuardDecision.ESCALATE,
                phase=phase,
                attempt=attempt,
                max_retries=self.max_retries,
                problems=[f"Report file not found: {report_file}"],
            )

        try:
            with open(report_path) as f:
                report = json.load(f)
        except json.JSONDecodeError as e:
            return WaveValidationResult(
                decision=GuardDecision.RETRY if attempt < self.max_retries else GuardDecision.ESCALATE,
                phase=phase,
                attempt=attempt,
                max_retries=self.max_retries,
                problems=[f"Invalid JSON in report: {e}"],
                report={},
            )

        # 2. Check required contract fields
        required = self.REQUIRED_CONTRACTS.get(phase, [])
        for field in required:
            if field not in report:
                problems.append(f"Missing required field '{field}' in report")

        # 3. For code phases, verify files were actually changed
        if phase in self.CODE_PHASES and self.require_file_changes:
            files = report.get("files", {})
            if not files:
                problems.append("No files changed in code phase")
            elif isinstance(files, dict):
                # Check if any file has actual content
                has_content = any(
                    isinstance(v, str) and len(v.strip()) > 0
                    for v in files.values()
                )
                if not has_content:
                    problems.append("Files reported but all are empty")

        # 4. For verify phase, check commands were run
        if phase == "verify":
            commands = report.get("commands", [])
            if not commands:
                problems.append("No verification commands executed")

        # 5. For review phase, check approval threshold
        if phase == "review":
            overall_score = report.get("overall_score", 0)
            approved = report.get("approved", False)
            if not approved or overall_score < 8.0:
                problems.append(f"Review not approved or score too low: {overall_score}")

        if problems:
            return WaveValidationResult(
                decision=GuardDecision.RETRY if attempt < self.max_retries else GuardDecision.ESCALATE,
                phase=phase,
                attempt=attempt,
                max_retries=self.max_retries,
                problems=problems,
                report=report,
            )

        return WaveValidationResult(
            decision=GuardDecision.PROCEED,
            phase=phase,
            attempt=attempt,
            max_retries=self.max_retries,
            report=report,
        )

    def validate_file_changes(self, phase: str, report: Dict[str, Any], repo_root: str = ".") -> List[str]:
        """Verify files in report actually exist and have content."""
        problems = []
        files = report.get("files", {})

        if not files:
            return ["No files reported"]

        for filepath, content in files.items():
            full_path = Path(repo_root) / filepath
            if not full_path.exists():
                problems.append(f"File not found: {filepath}")
            elif full_path.is_file():
                try:
                    actual_content = full_path.read_text()
                    if not actual_content.strip():
                        problems.append(f"File is empty: {filepath}")
                except Exception:
                    pass  # Binary file or read error

        return problems


class AcceptanceGuard:
    """Validates final deliverable against original request."""

    def __init__(self, max_rounds: int = 2):
        self.max_rounds = max_rounds

    def validate_acceptance(
        self,
        report_file: str,
        round_num: int,
        original_request: str,
        plan: Dict[str, Any],
    ) -> AcceptanceResult:
        """Validate acceptance report."""
        report_path = Path(report_file)
        if not report_path.exists():
            return AcceptanceResult(
                decision=AcceptanceDecision.ESCALATE,
                round_num=round_num,
                max_rounds=self.max_rounds,
                done=False,
                missing=["Acceptance report not found"],
            )

        try:
            with open(report_path) as f:
                report = json.load(f)
        except json.JSONDecodeError:
            return AcceptanceResult(
                decision=AcceptanceDecision.ESCALATE,
                round_num=round_num,
                max_rounds=self.max_rounds,
                done=False,
                missing=["Invalid JSON in acceptance report"],
            )

        done = report.get("done", False)
        missing = report.get("missing", [])
        route = report.get("route")

        if done:
            return AcceptanceResult(
                decision=AcceptanceDecision.PROCEED,
                round_num=round_num,
                max_rounds=self.max_rounds,
                done=True,
                missing=[],
                route=None,
                notes=report.get("notes", ""),
            )

        if round_num >= self.max_rounds:
            return AcceptanceResult(
                decision=AcceptanceDecision.ESCALATE,
                round_num=round_num,
                max_rounds=self.max_rounds,
                done=False,
                missing=missing,
                route=route,
                notes=f"Max acceptance rounds ({self.max_rounds}) reached",
            )

        return AcceptanceResult(
            decision=AcceptanceDecision.LOOP,
            round_num=round_num,
            max_rounds=self.max_rounds,
            done=False,
            missing=missing,
            route=route,
            notes=report.get("notes", ""),
        )


def main():
    parser = argparse.ArgumentParser(description="Guardrails for GitHub Issue Automation")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # wave
    p_wave = subparsers.add_parser("wave", help="Validate a wave report")
    p_wave.add_argument("--phase", required=True, choices=[
        "plan", "research", "implement", "review", "optimize", "verify", "aggregate"
    ])
    p_wave.add_argument("--report-file", required=True, help="Path to report JSON")
    p_wave.add_argument("--attempt", type=int, default=0, help="Current attempt number")
    p_wave.add_argument("--max-retries", type=int, default=2, help="Max retries allowed")
    p_wave.add_argument("--skill-dir", default=".", help="Skill directory")

    # accept
    p_accept = subparsers.add_parser("accept", help="Validate acceptance report")
    p_accept.add_argument("--report-file", required=True)
    p_accept.add_argument("--round", type=int, default=0)
    p_accept.add_argument("--max-rounds", type=int, default=2)
    p_accept.add_argument("--request", required=True, help="Original request")
    p_accept.add_argument("--plan-file", help="Path to plan JSON")

    args = parser.parse_args()

    if args.command == "wave":
        guard = WaveGuard(max_retries=args.max_retries)
        result = guard.validate_wave(args.phase, args.report_file, args.attempt, args.skill_dir)
        print(json.dumps({
            "decision": result.decision.value,
            "phase": result.phase,
            "attempt": result.attempt,
            "max_retries": result.max_retries,
            "problems": result.problems,
        }, indent=2))

        if result.decision != GuardDecision.PROCEED:
            sys.exit(1)

    elif args.command == "accept":
        guard = AcceptanceGuard(max_rounds=args.max_rounds)
        plan = {}
        if args.plan_file and Path(args.plan_file).exists():
            with open(args.plan_file) as f:
                plan = json.load(f)
        result = guard.validate_acceptance(args.report_file, args.round, args.request, plan)
        print(json.dumps({
            "decision": result.decision.value,
            "round": result.round_num,
            "max_rounds": result.max_rounds,
            "done": result.done,
            "missing": result.missing,
            "route": result.route,
            "notes": result.notes,
        }, indent=2))

        if result.decision != AcceptanceDecision.PROCEED:
            sys.exit(1)


if __name__ == "__main__":
    main()