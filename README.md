# GitHub Issue Automation Skill

An OpenCode skill that automates the full lifecycle of GitHub issue resolution:
fetching issues, analyzing them, implementing fixes with AI code compliance,
running verification, and creating pull requests.

## Features

- 🔍 **Fetch Issues** - List and filter GitHub issues from any repository
- 📋 **Analyze Issues** - Create detailed implementation plans with subtasks and dependencies
- 🔬 **Research** - Find best practices, patterns, and libraries for each subtask
- 💻 **Implement** - Write clean, compliant code with working-on comments
- 👁️ **Review** - Automated code review for correctness, security, and compliance
- ⚡ **Optimize** - Performance and scalability improvements
- ✅ **Verify** - Run build, tests, and lint with automatic fix rounds
- 📦 **Aggregate** - Integrate all components into a cohesive solution
- 🚀 **Create PRs** - Branch, commit, push, and open pull requests with full compliance

## AI Code Compliance

The skill enforces these compliance requirements automatically:

| Requirement | Description |
|-------------|-------------|
| **Issue References** | Every commit and PR references the GitHub issue number (`Closes #123`) |
| **Working-on Comments** | Code includes comments like `// Working on: #123 - Implementing feature X` |
| **Descriptive Commits** | Commit messages follow Conventional Commits with issue context |
| **Tests Required** | Implementation must include unit and integration tests |
| **Docs Update** | Documentation updated for user-facing changes |

**Commit Message Template:**
```
fix: {issue_title} (#{issue_number})

{description}

Closes #{issue_number}
```

## Installation

### Prerequisites

1. **GitHub CLI (`gh`)** installed and authenticated:
   ```bash
   gh auth login
   ```

2. **Git** configured:
   ```bash
   git config --global user.name "Your Name"
   git config --global user.email "you@example.com"
   ```

3. **OpenCode** with the skill installed:
   ```bash
   # The skill should be in ~/.opencode/skill/github_issue_automation/
   # or ~/.config/opencode/skills/github_issue_automation/
   ```

### Verify Installation

```bash
/github_issue_automation:doctor
```

## Commands

The slash commands live in `~/.opencode/command/github_issue_automation/`, one
markdown file per command. Each file runs the matching Python handler:

```bash
python <skill>/handlers.py <command> $ARGUMENTS
```

| Command | File | Handler |
|---------|------|---------|
| `fetch-issues` | `fetch-issues.md` | `handle_fetch_issues` |
| `analyze-issue` | `analyze-issue.md` | `handle_analyze_issue` |
| `implement-issue` | `implement-issue.md` | `handle_implement_issue` |
| `create-pr` | `create-pr.md` | `handle_create_pr` |
| `auto-resolve` | `auto-resolve.md` | `handle_auto_resolve` |
| `status` | `status.md` | `handle_status` |
| `doctor` | `doctor.md` | `handle_doctor` |

Every handler prints a single JSON document on stdout.

### Fetch Issues
```bash
# Fetch open issues with bug/enhancement labels
/github_issue_automation:fetch-issues octocat/Hello-World --state open --labels bug,enhancement --limit 20

# Fetch all issues
/github_issue_automation:fetch-issues owner/repo --state all --limit 100
```

### Analyze Issue
```bash
# Create implementation plan for issue #42
/github_issue_automation:analyze-issue octocat/Hello-World 42
```

### Implement Issue (Full Pipeline)
```bash
# Implement fix for issue #42 and create PR
/github_issue_automation:implement-issue octocat/Hello-World 42 --base-branch main
```

### Create PR
```bash
# Create PR for existing branch
/github_issue_automation:create-pr octocat/Hello-World fix-issue-42 42
```

### Auto Resolve
```bash
# Automatically fetch, implement, and PR up to 3 bug issues
/github_issue_automation:auto-resolve octocat/Hello-World --labels bug --max-issues 3 --base-branch main
```

### Check Status
```bash
# Check all recent tasks
/github_issue_automation:status

# Check specific task
/github_issue_automation:status abc12345
```

## Pipeline Overview

```mermaid
flowchart TD
    subgraph PIPELINE["github_issue_automation Pipeline"]
        direction TB
        
        %% Phase nodes
        FETCH["Fetch Issues\n(issue_fetcher)"]
        PLAN["Analyze & Plan\n(issue_planner)"]
        RESEARCH["Research Best Practices\n(issue_researcher)"]
        IMPLEMENT["Implement Changes\n(issue_worker)"]
        REVIEW["Code Review\n(issue_critic)"]
        REFINER["Refine (max 2 rounds)\n(issue_worker)"]
        OPTIMIZE["Optimize Performance\n(issue_optimizer)"]
        VERIFY["Verify (build/test/lint)\n(issue_tester)"]
        FIX["Fix Failures (max 2 rounds)\n(issue_worker)"]
        AGGREGATE["Aggregate & Test\n(issue_aggregator)"]
        ACCEPT["Acceptance Check\n(issue_acceptor)"]
        PR["Create PR\n(pr_creator)"]
        
        %% Decision nodes
        REVIEW_OK{"Score >= 8.0?"}
        VERIFY_OK{"Tests pass?"}
        ACCEPT_OK{"Deliverable OK?"}
        DELIVERY{"delivery.mode"}
        
        %% Stop rules
        STOP_FIXED["Stop: Issue already fixed"]
        STOP_NOTEST["Stop: No test setup"]
        STOP_WIDE["Stop: >15 files changed"]
        
        %% Flow
        FETCH --> PLAN
        PLAN --> RESEARCH
        RESEARCH --> IMPLEMENT
        IMPLEMENT --> REVIEW
        REVIEW --> REVIEW_OK
        REVIEW_OK -- "No" --> REFINER
        REFINER --> IMPLEMENT
        REVIEW_OK -- "Yes" --> OPTIMIZE
        OPTIMIZE --> VERIFY
        VERIFY --> VERIFY_OK
        VERIFY_OK -- "No" --> FIX
        FIX --> VERIFY
        VERIFY_OK -- "Yes" --> AGGREGATE
        AGGREGATE --> ACCEPT
        ACCEPT --> ACCEPT_OK
        ACCEPT_OK -- "No" --> REFINER
        ACCEPT_OK -- "Yes" --> DELIVERY
        DELIVERY -- "pull-request" --> PR
        DELIVERY -- "working-tree" --> STOP_WORKING["Commit to working tree\n(stop before push)"]
        
        %% Stop rules from verification
        FETCH -->|already closed| STOP_FIXED
        AGGREGATE -->|no test setup| STOP_NOTEST
        AGGREGATE -->|>15 files| STOP_WIDE
        
        %% Guard validation after each wave
        RESEARCH -.->|WaveGuard| RESEARCH
        IMPLEMENT -.->|WaveGuard| IMPLEMENT
        OPTIMIZE -.->|WaveGuard| OPTIMIZE
        VERIFY -.->|WaveGuard| VERIFY
        ACCEPT -.->|AcceptanceGuard| ACCEPT
    end
    
    style FETCH fill:#e1f5fe
    style PLAN fill:#e8f5e9
    style RESEARCH fill:#fff3e0
    style IMPLEMENT fill:#fce4ec
    style REVIEW fill:#f3e5f5
    style OPTIMIZE fill:#e0f2f1
    style VERIFY fill:#fff8e1
    style AGGREGATE fill:#e8eaf6
    style ACCEPT fill:#f1f8e9
    style PR fill:#c8e6c9
    style STOP_FIXED fill:#ffcdd2
    style STOP_NOTEST fill:#ffcdd2
    style STOP_WIDE fill:#ffcdd2
    style STOP_WORKING fill:#ffe0b2
```

## Configuration

The skill is configured via `skill.yaml`. Key settings:

```yaml
config:
  github:
    api_base_url: "https://api.github.com"
    rate_limit_buffer: 100

  parallel:
    max_concurrent_agents: 6
    researcher_workers: 2
    worker_workers: 3
    critic_workers: 2
    optimizer_workers: 1

  refinement:
    enabled: true
    max_iterations: 2
    approval_threshold: 8.0

  verification:
    enabled: true
    max_fix_rounds: 2

  delivery:
    mode: "pull-request"  # working-tree | pull-request
    base_branch: "main"
    auto_merge: false

  compliance:
    require_issue_references: true
    require_working_on_comments: true
    require_descriptive_commits: true
    require_tests: true
    require_docs_update: true
```

## Agent Windows

Each specialist runs in its own OpenCode agent window. Use the dashboard to monitor:

| Action | How |
|--------|-----|
| Live dashboard | `/agent-windows` |
| Next/prev window | `right` / `left` |
| Pick window | `up` in composer, then `enter` |
| Back to orchestrator | `up` |

## Checkpoints & Resume

Every run creates checkpoints in `.opencode/github_issue_output/<task_id>/state.json`:

```bash
# List all tasks
python scripts/state.py list

# Show task details
python scripts/state.py show --task-id abc12345

# Resume interrupted run
/github_issue_automation:implement-issue owner/repo 42  # Resumes from last checkpoint
```

## Architecture

```
github_issue_automation/
├── skill.yaml          # Skill manifest (agents, commands, config)
├── SKILL.md            # This documentation
├── handlers.py         # Command handlers, subagent bridge and pipeline
├── scripts/
│   ├── __init__.py     # Package exports
│   ├── state.py        # Checkpoint/resume manager
│   ├── guard.py        # Wave validation & acceptance loop
│   ├── github_api.py   # GitHub REST/GraphQL client
│   └── pr_creator.py   # PR creation workflow
├── tests/              # pytest suite
│   ├── conftest.py
│   ├── test_state.py
│   ├── test_guard.py
│   ├── test_config.py
│   ├── test_pr_creator.py
│   └── test_handlers.py
└── README.md           # This file
```

## Subagents

Every specialist is a real OpenCode subagent. `handlers.py` maps the
`skill.yaml` role to the OpenCode agent that implements it and sends the
`skill.yaml` `system_prompt` plus the task prompt through
`opencode run --format json --agent <agent>`. The child's JSON contract is
parsed from the event stream; an empty or invalid contract raises an error.

| Agent | OpenCode subagent | Role | Model |
|-------|-------------------|------|-------|
| `issue_fetcher` | `general` | Fetches and categorizes GitHub issues | nemotron-3-ultra |
| `issue_planner` | `planner` | Creates implementation plans | nemotron-3-ultra |
| `issue_researcher` | `researcher` | Researches best practices | step-5 |
| `issue_worker` | `worker` | Implements code changes | nemotron-3.5-bolt |
| `issue_critic` | `critic` | Reviews for correctness/compliance | mistral-large-4 |
| `issue_optimizer` | `optimizer` | Optimizes performance | nemotron-3.5-super-vl |
| `issue_tester` | `tester` | Runs build/tests/lint | mistral-large-4 |
| `issue_aggregator` | `aggregator` | Integrates components | deepseek-v4.1-flash-free |
| `issue_acceptor` | `acceptor` | Checks the deliverable against the request | nemotron-3-ultra |
| `pr_creator` | `general` | Creates GitHub PRs | nemotron-3-ultra |

## Guardrails

Every pipeline wave is validated:

- **Contract Validation** - Each phase must return required JSON fields
- **File Changes** - Implementation phases must actually modify files
- **Test Execution** - Verification phase must run commands
- **Approval Threshold** - Code review must score >= 8.0
- **Bounded Retries** - Max 2 retries per wave, then escalate

The wave reports are written to
`.opencode/github_issue_output/<task_id>/reports/<phase>.json` and validated
with `WaveGuard.validate_wave()` after research, implement, optimize and
verify. `AcceptanceGuard.validate_acceptance()` gates the PR creation.

## Stop Rules

The pipeline stops and reports instead of opening a pull request when:

- the issue is already closed or the implementation changes nothing
- the repository has no test setup, so the change cannot be verified
- the change would touch more than 15 files

## Delivery

`config.delivery.mode` in `skill.yaml` decides how the result is delivered:

| Mode | Behaviour |
|------|-----------|
| `pull-request` | branch, commit, push and open the PR against the base branch |
| `working-tree` | branch and commit only - the run stops before the push |

## Tests

```bash
pytest -q
```

The suite covers `state.py`, `guard.py`, `config.py` and `pr_creator.py`
(git and gh are mocked) plus an end-to-end `implement-issue` run with the
subagents and git/gh mocked.

## Examples

### Fix a Bug
```bash
# 1. Find the bug issue
/github_issue_automation:fetch-issues myorg/myapp --labels bug --state open

# 2. Analyze and implement
/github_issue_automation:implement-issue myorg/myapp 123

# 3. Check status
/github_issue_automation:status
```

### Implement a Feature
```bash
# Auto-resolve all enhancement issues
/github_issue_automation:auto-resolve myorg/myapp --labels enhancement --max-issues 5
```

### Manual PR Creation
```bash
# After implementing on a branch
/github_issue_automation:create-pr myorg/myapp feature-issue-456 456
```

## Troubleshooting

### "gh: command not found"
Install GitHub CLI: https://cli.github.com/

### "Not authenticated"
Run `gh auth login` or set `GITHUB_TOKEN` environment variable.

### "Not a git repository"
Run `git init` and add a remote: `git remote add origin <url>`

### "No files changed"
Ensure the implementation actually modifies files in the working tree.

### Pipeline stuck on "review"
Check critic scores - may need to adjust `approval_threshold` in config.

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make changes with compliance comments
4. Run tests: `/github_issue_automation:doctor`
5. Submit a PR

## License

MIT License - see LICENSE file for details.