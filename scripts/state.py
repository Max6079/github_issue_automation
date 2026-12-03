#!/usr/bin/env python3
"""
Checkpoint and resume helper for GitHub Issue Automation skill.
Manages pipeline state persistence across interruptions.
"""
import json
import sys
import os
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List
from dataclasses import dataclass, asdict, field
from enum import Enum
import argparse


class PhaseStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class Phase(str, Enum):
    FETCH = "fetch"
    PLAN = "plan"
    RESEARCH = "research"
    IMPLEMENT = "implement"
    REVIEW = "review"
    OPTIMIZE = "optimize"
    VERIFY = "verify"
    AGGREGATE = "aggregate"
    ACCEPTANCE = "acceptance"
    PR_CREATION = "pr_creation"


PHASE_ORDER = [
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


@dataclass
class PhaseState:
    status: PhaseStatus = PhaseStatus.PENDING
    attempts: int = 0
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    note: Optional[str] = None
    artifacts: List[str] = field(default_factory=list)


@dataclass
class PipelineState:
    task_id: str
    request: str
    created_at: str
    updated_at: str
    next_phase: Phase = Phase.PLAN
    phases: Dict[str, PhaseState] = field(default_factory=lambda: {
        p.value: PhaseState() for p in PHASE_ORDER
    })
    issue_data: Dict[str, Any] = field(default_factory=dict)
    plan: Dict[str, Any] = field(default_factory=dict)
    research_results: Dict[str, Any] = field(default_factory=dict)
    worker_outputs: Dict[str, Any] = field(default_factory=dict)
    critic_reviews: Dict[str, Any] = field(default_factory=dict)
    optimized_outputs: Dict[str, Any] = field(default_factory=dict)
    verification: Dict[str, Any] = field(default_factory=dict)
    final_output: Dict[str, Any] = field(default_factory=dict)


class StateManager:
    """Manages pipeline state persistence."""

    def __init__(self, output_dir: str = ".opencode/github_issue_output"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def _state_file(self, task_id: str) -> Path:
        return self.output_dir / f"{task_id}_state.json"

    def init(self, task_id: str, request: str) -> PipelineState:
        """Initialize a new pipeline state."""
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        state = PipelineState(
            task_id=task_id,
            request=request,
            created_at=now,
            updated_at=now,
            next_phase=Phase.PLAN,
        )
        self.save(state)
        return state

    def load(self, task_id: str) -> Optional[PipelineState]:
        """Load pipeline state from file."""
        state_file = self._state_file(task_id)
        if not state_file.exists():
            return None

        with open(state_file) as f:
            data = json.load(f)

        # Convert dict back to dataclass
        phases = {}
        for k, v in data.get("phases", {}).items():
            if isinstance(v, dict):
                phases[k] = PhaseState(**v)
            else:
                phases[k] = v

        state = PipelineState(
            task_id=data["task_id"],
            request=data["request"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            next_phase=Phase(data["next_phase"]),
            phases=phases,
            issue_data=data.get("issue_data", {}),
            plan=data.get("plan", {}),
            research_results=data.get("research_results", {}),
            worker_outputs=data.get("worker_outputs", {}),
            critic_reviews=data.get("critic_reviews", {}),
            optimized_outputs=data.get("optimized_outputs", {}),
            verification=data.get("verification", {}),
            final_output=data.get("final_output", {}),
        )
        return state

    def save(self, state: PipelineState) -> None:
        """Save pipeline state to file."""
        state.updated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

        # Convert dataclass to dict for JSON serialization
        data = asdict(state)
        data["next_phase"] = state.next_phase.value
        data["phases"] = {k: asdict(v) for k, v in state.phases.items()}

        state_file = self._state_file(state.task_id)
        with open(state_file, "w") as f:
            json.dump(data, f, indent=2)

    def checkpoint(
        self,
        task_id: str,
        phase: Phase,
        status: PhaseStatus,
        artifact: Optional[str] = None,
        note: Optional[str] = None,
    ) -> PipelineState:
        """Update a phase checkpoint."""
        state = self.load(task_id)
        if not state:
            raise ValueError(f"Task {task_id} not found")

        phase_state = state.phases[phase.value]
        phase_state.status = status

        if status == PhaseStatus.RUNNING and not phase_state.started_at:
            phase_state.started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        elif status in (PhaseStatus.DONE, PhaseStatus.FAILED):
            phase_state.completed_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

        if artifact:
            phase_state.artifacts.append(artifact)
        if note:
            phase_state.note = note

        # Update next_phase if this phase is done
        if status == PhaseStatus.DONE:
            idx = PHASE_ORDER.index(phase)
            if idx + 1 < len(PHASE_ORDER):
                state.next_phase = PHASE_ORDER[idx + 1]

        self.save(state)
        return state

    def list_tasks(self) -> List[Dict[str, Any]]:
        """List all tracked tasks."""
        tasks = []
        for state_file in self.output_dir.glob("*_state.json"):
            with open(state_file) as f:
                data = json.load(f)
            tasks.append({
                "task_id": data["task_id"],
                "request": data["request"][:80] + "..." if len(data["request"]) > 80 else data["request"],
                "next_phase": data["next_phase"],
                "created_at": data["created_at"],
                "updated_at": data["updated_at"],
            })
        return sorted(tasks, key=lambda x: x["updated_at"], reverse=True)

    def show(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Show detailed state for a task."""
        state = self.load(task_id)
        if not state:
            return None

        return {
            "task_id": state.task_id,
            "request": state.request,
            "created_at": state.created_at,
            "updated_at": state.updated_at,
            "next_phase": state.next_phase.value,
            "phases": {k: asdict(v) for k, v in state.phases.items()},
            "issue_data": state.issue_data,
            "plan": state.plan,
            "has_research": bool(state.research_results),
            "has_worker_outputs": bool(state.worker_outputs),
            "has_critic_reviews": bool(state.critic_reviews),
            "has_verification": bool(state.verification),
            "has_final": bool(state.final_output),
        }


def main():
    parser = argparse.ArgumentParser(description="GitHub Issue Automation State Manager")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # init
    p_init = subparsers.add_parser("init", help="Initialize new task state")
    p_init.add_argument("--task-id", required=True, help="Task ID (8-char hex)")
    p_init.add_argument("--request", required=True, help="Original request")

    # checkpoint
    p_cp = subparsers.add_parser("checkpoint", help="Update phase checkpoint")
    p_cp.add_argument("--task-id", required=True)
    p_cp.add_argument("--phase", required=True, choices=[p.value for p in Phase])
    p_cp.add_argument("--status", required=True, choices=[s.value for s in PhaseStatus])
    p_cp.add_argument("--artifact", help="Artifact path")
    p_cp.add_argument("--note", help="Note about checkpoint")

    # show
    p_show = subparsers.add_parser("show", help="Show task state")
    p_show.add_argument("--task-id", required=True)

    # list
    subparsers.add_parser("list", help="List all tasks")

    args = parser.parse_args()
    manager = StateManager()

    if args.command == "init":
        state = manager.init(args.task_id, args.request)
        print(json.dumps({"task_id": state.task_id, "next_phase": state.next_phase.value}, indent=2))

    elif args.command == "checkpoint":
        state = manager.checkpoint(
            args.task_id,
            Phase(args.phase),
            PhaseStatus(args.status),
            args.artifact,
            args.note,
        )
        print(json.dumps({"task_id": state.task_id, "next_phase": state.next_phase.value}, indent=2))

    elif args.command == "show":
        result = manager.show(args.task_id)
        if result:
            print(json.dumps(result, indent=2, default=str))
        else:
            print(f"Task {args.task_id} not found", file=sys.stderr)
            sys.exit(1)

    elif args.command == "list":
        tasks = manager.list_tasks()
        print(json.dumps(tasks, indent=2))


if __name__ == "__main__":
    main()