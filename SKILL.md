---
name: github_issue_automation
description: Automates fetching GitHub issues, implementing fixes/features with AI code compliance, and creating PRs
---

# GitHub Issue Automation

A skill for OpenCode that automates the full lifecycle of GitHub issue resolution:
fetching issues, analyzing them, implementing fixes with full AI code compliance,
running verification, and creating pull requests.

Every specialist is a real OpenCode subagent with its own **agent window**.

## Agents

| Role | Agent id | Model | Job |
|------|----------|-------|-----|
| Issue Fetcher | `issue_fetcher` | nemotron-3-ultra | Fetches and categorizes GitHub issues |
| Issue Planner | `issue_planner` | nemotron-3-ultra | Creates implementation plans |
| Issue Researcher | `issue_researcher` | step-5 | Researches best practices and patterns |
| Issue Worker | `issue_worker` | nemotron-3.5-bolt | Implements code changes |
| Issue Critic | `issue_critic` | mistral-large-4 | Reviews for correctness and compliance |
| Issue Optimizer | `issue_optimizer` | nemotron-3.5-super-vl | Optimizes for performance |
| Issue Tester | `issue_tester` | mistral-large-4 | Runs build, tests, and lint |
| Issue Aggregator | `issue_aggregator` | deepseek-v4.1-flash-free | Integrates and prepares deliverable |
| Issue Acceptor | `issue_acceptor` | nemotron-3-ultra | Checks the deliverable against the request |
| PR Creator | `pr_creator` | nemotron-3-ultra | Creates GitHub pull requests |

Every role is mapped to an OpenCode subagent (`planner`, `researcher`,
`worker`, `critic`, `optimizer`, `tester`, `aggregator`, `acceptor`,
`general`). `handlers.py` sends the `skill.yaml` `system_prompt` plus the task
prompt through `opencode run --format json --agent <agent>` and parses the
child's JSON contract.

## Commands

The slash commands live in `~/.opencode/command/github_issue_automation/`, one
markdown file per command. Each file runs
`python <skill>/handlers.py <command> $ARGUMENTS`.

### `/github_issue_automation/fetch-issues <owner/repo> [options]`

Fetch and list issues from a GitHub repository.

**Options:**
- `--state` - Issue state: `open`, `closed`, `all` (default: `open`)
- `--labels` - Comma-separated labels to filter (e.g., `bug,enhancement`)
- `--limit` - Maximum number of issues to fetch (default: 50)

**Example:**
```
/github_issue_automation/fetch-issues octocat/Hello-World --state open --labels bug,enhancement --limit 20
```

### `/github_issue_automation/analyze-issue <owner/repo> <issue_number>`

Analyze a specific issue and create a detailed implementation plan.

**Example:**
```
/github_issue_automation/analyze-issue octocat/Hello-World 42
```

### `/github_issue_automation/implement-issue <owner/repo> <issue_number> [options]`

Run the full pipeline to implement a fix/feature for a GitHub issue.

**Options:**
- `--base-branch` - Base branch for the PR (default: `main`)

**Example:**
```
/github_issue_automation/implement-issue octocat/Hello-World 42 --base-branch main
```

### `/github_issue_automation/create-pr <owner/repo> <branch_name> <issue_number>`

Create a PR for already implemented changes on a branch.

**Example:**
```
/github_issue_automation/create-pr octocat/Hello-World fix-issue-42 42
```

### `/github_issue_automation/auto-resolve <owner/repo> [options]`

Automatically fetch issues matching criteria, implement them, and create PRs.

**Options:**
- `--labels` - Comma-separated labels to filter issues
- `--max-issues` - Maximum number of issues to process (default: 5)
- `--base-branch` - Base branch for PRs (default: `main`)

**Example:**
```
/github_issue_automation/auto-resolve octocat/Hello-World --labels bug --max-issues 3 --base-branch main
```

### `/github_issue_automation/status [task_id]`

Check the status of issue implementations. If no task_id provided, shows all recent tasks.

**Example:**
```
/github_issue_automation/status abc12345
```

### `/github_issue_automation/doctor`

Check that the installation is complete, GitHub CLI is authenticated, and configuration is valid.

## Pipeline

1. **Fetch** - `issue_fetcher` retrieves and categorizes issues from GitHub
2. **Analyze** - `issue_planner` creates implementation plan for selected issue(s)
3. **Research** - `issue_researcher` finds best practices for each subtask
4. **Implement** - `issue_worker` implements code changes with AI compliance comments
5. **Review** - `issue_critic` reviews for correctness, security, and compliance
6. **Refine** - If not approved, `issue_worker` refines based on feedback (max 2 rounds)
7. **Optimize** - `issue_optimizer` applies performance improvements
8. **Verify** - `issue_tester` runs build, tests, and lint; failures route back to worker
9. **Aggregate** - `issue_aggregator` integrates components and prepares deliverable
10. **Accept** - `issue_acceptor` checks the deliverable against the request (max 2 rounds)
11. **PR Creation** - `pr_creator` creates branch, commits, pushes, and opens PR

The pipeline stops and reports instead of opening a PR when the issue is
already fixed, when the repository has no test setup, or when the change would
touch more than 15 files. `delivery.mode` in `skill.yaml` selects the
delivery: `pull-request` pushes and opens the PR, `working-tree` stops before
the push.

## AI Code Compliance

The skill enforces these compliance requirements:

- **Issue References**: Every commit and PR references the GitHub issue number
- **Working-on Comments**: Code includes comments like `// Working on: #123 - Implementing feature X`
- **Descriptive Commits**: Commit messages follow conventional commits with issue context
- **Tests Required**: Implementation must include unit and integration tests
- **Docs Update**: Documentation must be updated for user-facing changes

**Commit Message Template:**
```
fix: {issue_title} (#{issue_number})

{description}

Closes #{issue_number}
```

## Agent Windows

Each specialist runs through the `subagent` tool with its own window.

| Action | How |
|--------|-----|
| Live dashboard of every window | `/agent-windows` |
| Step to next/previous agent window | `right` / `left` |
| Pick a window from composer picker | `up` in composer, then `enter` |
| Back to orchestrator | `up` |

## Guardrails

Every wave is validated before the pipeline advances:
- Child must return its JSON contract (non-empty)
- `implement` and `optimize` must actually change files
- `tester` must have run commands

`WaveGuard.validate_wave()` runs after research, implement, optimize and
verify; `AcceptanceGuard.validate_acceptance()` gates the PR creation. The
wave reports are written to
`.opencode/github_issue_output/<task_id>/reports/<phase>.json`.

Failed waves retry up to 2 times before escalating with a clear error.

## Tests

```bash
pytest -q
```

Unit tests cover `scripts/state.py`, `scripts/guard.py`, `scripts/config.py`
and `scripts/pr_creator.py` (git and gh mocked), plus an end-to-end
`implement-issue` run with the subagents and git/gh mocked.

## Checkpoints and Resume

Every run writes a checkpoint to `.opencode/github_issue_output/<task_id>/state.json` after each phase.

```bash
python scripts/state.py init       --task-id <id> --request "<request>"
python scripts/state.py checkpoint --task-id <id> --phase verify --status failed --note "pytest: 2 failed"
python scripts/state.py show       --task-id <id>
python scripts/state.py list
```

## Configuration

Key configuration options in `skill.yaml`:

- `github.api_base_url` - GitHub API endpoint
- `parallel.max_concurrent_agents` - Max parallel agents (default: 6)
- `refinement.max_iterations` - Critic refinement rounds (default: 2)
- `refinement.approval_threshold` - Minimum score to approve (default: 8.0)
- `verification.max_fix_rounds` - Test fix attempts (default: 2)
- `delivery.mode` - `working-tree` or `pull-request` (default: `pull-request`)
- `compliance.*` - AI code compliance requirements

## Prerequisites

1. **GitHub CLI (`gh`)** installed and authenticated:
   ```bash
   gh auth login
   ```

2. **GitHub Token** with `repo` scope (or use `gh` auth):
   ```bash
   export GITHUB_TOKEN="your_token_here"
   ```

3. **Git** configured with user name and email:
   ```bash
   git config --global user.name "Your Name"
   git config --global user.email "you@example.com"
   ```

## Supporting Files

- `skill.yaml` - Agent definitions, models, and pipeline configuration
- `scripts/state.py` - Checkpoint and resume helper
- `scripts/guard.py` - Wave validation, retry loop, acceptance loop
- `scripts/github_api.py` - GitHub API client wrapper
- `scripts/pr_creator.py` - PR creation logic
- `handlers.py` - Command handlers
- `README.md` - Full documentation
