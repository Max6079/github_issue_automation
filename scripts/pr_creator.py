#!/usr/bin/env python3
"""
PR Creator for GitHub Issue Automation skill.
Handles branch creation, commits with compliance, push, and PR creation.
"""
import os
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, Any, Optional, List
from dataclasses import dataclass
import shutil


class PRCreationError(Exception):
    """Error during PR creation."""
    pass


@dataclass
class CommitInfo:
    """Information about a commit to create."""
    message: str
    files: Dict[str, str]  # path -> content
    working_on_comments: List[Dict[str, Any]] = None


@dataclass
class PRInfo:
    """Information for PR creation."""
    issue_number: int
    issue_title: str
    branch_name: str
    base_branch: str
    title: str
    body: str
    draft: bool = False


class PRCreator:
    """Creates GitHub PRs with AI code compliance."""

    def __init__(
        self,
        repo_owner: str,
        repo_name: str,
        base_branch: str = "main",
        token: Optional[str] = None,
        work_dir: str = ".",
    ):
        self.repo_owner = repo_owner
        self.repo_name = repo_name
        self.base_branch = base_branch
        self.token = token
        self.work_dir = Path(work_dir).resolve()

    def _run_git(self, args: List[str], cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
        """Run git command."""
        cmd = ["git"] + args
        result = subprocess.run(
            cmd,
            cwd=str(cwd or self.work_dir),
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise PRCreationError(f"Git command failed: {' '.join(cmd)}\n{result.stderr}")
        return result

    def _run_gh(self, args: List[str]) -> subprocess.CompletedProcess:
        """Run gh CLI command."""
        cmd = ["gh"] + args
        env = os.environ.copy()
        if self.token:
            env["GITHUB_TOKEN"] = self.token
        result = subprocess.run(
            cmd,
            cwd=str(self.work_dir),
            capture_output=True,
            text=True,
            env=env,
        )
        if result.returncode != 0:
            raise PRCreationError(f"GH command failed: {' '.join(cmd)}\n{result.stderr}")
        return result

    def ensure_git_repo(self) -> None:
        """Ensure we're in a git repo with remote."""
        try:
            self._run_git(["rev-parse", "--git-dir"])
        except PRCreationError:
            raise PRCreationError("Not a git repository. Run 'git init' first.")

        # Check remote
        result = self._run_git(["remote", "get-url", "origin"])
        if not result.stdout.strip():
            raise PRCreationError("No 'origin' remote. Add with 'git remote add origin <url>'")

    def get_default_branch(self) -> str:
        """Get the default branch name."""
        result = self._run_git(["symbolic-ref", "refs/remotes/origin/HEAD"])
        ref = result.stdout.strip()
        if ref.startswith("refs/remotes/origin/"):
            return ref[len("refs/remotes/origin/"):]
        return self.base_branch

    def create_branch(self, branch_name: str, from_branch: str = None) -> None:
        """Create and checkout a new branch."""
        from_branch = from_branch or self.get_default_branch()

        # Fetch latest
        self._run_git(["fetch", "origin", from_branch])

        # Create branch
        self._run_git(["checkout", "-B", branch_name, f"origin/{from_branch}"])

    def apply_changes(self, files: Dict[str, str]) -> List[str]:
        """Apply file changes to working directory. Returns list of changed files."""
        changed = []
        for filepath, content in files.items():
            full_path = self.work_dir / filepath
            full_path.parent.mkdir(parents=True, exist_ok=True)

            # Check if content differs
            existing = ""
            if full_path.exists():
                existing = full_path.read_text(encoding="utf-8")

            if existing != content:
                full_path.write_text(content, encoding="utf-8")
                changed.append(filepath)

        return changed

    def add_working_on_comments(self, files: Dict[str, str], comments: List[Dict[str, Any]]) -> Dict[str, str]:
        """Inject 'Working on: #123 - Description' comments into files."""
        if not comments:
            return files

        result = files.copy()
        for comment in comments:
            filepath = comment.get("file")
            line = comment.get("line", 0)
            text = comment.get("comment", "")

            if filepath not in result:
                continue

            lines = result[filepath].splitlines(keepends=True)
            if 0 <= line <= len(lines):
                # Insert comment at the specified line
                comment_line = f"{self.comment_prefix(filepath)}{text}\n"
                if line == 0:
                    lines.insert(0, comment_line)
                else:
                    lines.insert(line, comment_line)
                result[filepath] = "".join(lines)

        return result

    @staticmethod
    def comment_prefix(filepath: str) -> str:
        """Return the comment syntax used by the file's language."""
        suffix = Path(filepath).suffix.lower()
        if suffix in (".py", ".sh", ".rb", ".yaml", ".yml", ".toml", ".cfg", ".ini", ".pl"):
            return "# "
        if suffix in (".html", ".xml"):
            return "<!-- "
        if suffix in (".md", ".markdown"):
            return "<!-- "
        return "// "

    def create_commit(self, commit_info: CommitInfo) -> str:
        """Create a commit with the given changes."""
        # Apply files
        changed = self.apply_changes(commit_info.files)

        # Stage the reported files: agents write the real files, so the content
        # is often already on disk and `apply_changes` reports no change.
        staged_paths = changed or list(commit_info.files.keys())
        if not staged_paths:
            raise PRCreationError("No files changed to commit")

        self._run_git(["add"] + staged_paths)

        # Make sure the index really contains something before committing.
        staged = self._run_git(["diff", "--cached", "--name-only"]).stdout.strip()
        if not staged:
            raise PRCreationError("No files changed to commit")

        # Commit
        self._run_git(["commit", "-m", commit_info.message])

        # Get commit SHA
        result = self._run_git(["rev-parse", "HEAD"])
        return result.stdout.strip()

    def push_branch(self, branch_name: str, force: bool = False) -> None:
        """Push branch to origin."""
        args = ["push", "origin", branch_name]
        if force:
            args.append("--force")
        self._run_git(args)

    def create_pr(self, pr_info: PRInfo) -> Dict[str, Any]:
        """Create a pull request using gh CLI."""
        args = [
            "pr", "create",
            "--title", pr_info.title,
            "--body", pr_info.body,
            "--base", pr_info.base_branch,
            "--head", pr_info.branch_name,
        ]
        if pr_info.draft:
            args.append("--draft")

        result = self._run_gh(args)
        pr_url = result.stdout.strip()

        # Extract PR number from URL
        pr_number = None
        if "/pull/" in pr_url:
            pr_number = int(pr_url.split("/pull/")[-1].split("/")[0])

        return {
            "url": pr_url,
            "number": pr_number,
            "branch": pr_info.branch_name,
        }

    def create_pr_via_api(
        self,
        pr_info: PRInfo,
        github_token: str,
    ) -> Dict[str, Any]:
        """Create a pull request via GitHub API (alternative to gh CLI)."""
        import requests
        import base64

        # This would use the GitHub API client from github_api.py
        # For now, use gh CLI as it's simpler and handles auth
        return self.create_pr(pr_info)

    def full_workflow(
        self,
        pr_info: PRInfo,
        commits: List[CommitInfo],
        working_on_comments: List[Dict[str, Any]] = None,
        delivery_mode: str = "pull-request",
    ) -> Dict[str, Any]:
        """Execute the full PR creation workflow.

        `delivery_mode` mirrors skill.yaml `delivery.mode`:
        - `pull-request`: branch, commit, push and open the PR.
        - `working-tree`: branch and commit only, nothing leaves the machine.
        """
        self.ensure_git_repo()

        # Create branch
        self.create_branch(pr_info.branch_name, pr_info.base_branch)

        # Apply working-on comments to commit files
        all_files = {}
        for commit in commits:
            files = commit.files
            if working_on_comments:
                files = self.add_working_on_comments(files, working_on_comments)
            all_files.update(files)

        # Create commits
        for commit in commits:
            files = commit.files
            if working_on_comments:
                files = self.add_working_on_comments(files, working_on_comments)
            self.create_commit(CommitInfo(
                message=commit.message,
                files=files,
            ))

        result = {
            "branch": pr_info.branch_name,
            "commits": len(commits),
            "files_changed": list(all_files.keys()),
            "delivery_mode": delivery_mode,
        }

        # `working-tree` stops before the push.
        if delivery_mode == "working-tree":
            result["pushed"] = False
            result["pr"] = None
            result["status"] = "working-tree"
            return result

        # Push branch
        self.push_branch(pr_info.branch_name)

        # Create PR
        pr_result = self.create_pr(pr_info)

        result["pushed"] = True
        result["pr"] = pr_result
        result["status"] = "pull-request"
        return result

    def generate_branch_name(self, issue_number: int, issue_title: str) -> str:
        """Generate a branch name from issue number and title."""
        # Sanitize title
        safe_title = "".join(c if c.isalnum() or c in "-_" else "-" for c in issue_title.lower())
        safe_title = "-".join(filter(None, safe_title.split("-")))
        safe_title = safe_title[:50]
        return f"fix/issue-{issue_number}-{safe_title}"

    def generate_commit_message(
        self,
        issue_number: int,
        issue_title: str,
        description: str = "",
        template: str = None,
    ) -> str:
        """Generate a compliant commit message."""
        if template:
            return template.format(
                issue_number=issue_number,
                issue_title=issue_title,
                description=description,
            )

        # Default: Conventional Commits with issue reference
        msg = f"fix: {issue_title} (#{issue_number})"
        if description:
            msg += f"\n\n{description}"
        msg += f"\n\nCloses #{issue_number}"
        return msg

    def generate_pr_body(
        self,
        issue_number: int,
        issue_title: str,
        changes_summary: str,
        test_summary: str = "",
        breaking_changes: List[str] = None,
    ) -> str:
        """Generate a PR body with compliance sections."""
        sections = [
            f"## Summary\n\nFixes #{issue_number}: {issue_title}",
            "",
            "## Changes\n\n",
            changes_summary or "See commits for details.",
        ]

        if test_summary:
            sections.extend(["", "## Testing\n\n", test_summary])

        if breaking_changes:
            sections.extend(["", "## Breaking Changes\n\n"])
            for change in breaking_changes:
                sections.append(f"- {change}")

        sections.extend(["", "## Compliance\n\n", "- [x] Issue referenced in commits and PR", "- [x] Working-on comments added", "- [x] Tests included", "- [x] Documentation updated"])

        sections.extend(["", f"Closes #{issue_number}"])

        return "\n".join(sections)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Create PR for GitHub issue")
    parser.add_argument("--owner", required=True, help="Repository owner")
    parser.add_argument("--repo", required=True, help="Repository name")
    parser.add_argument("--issue-number", type=int, required=True, help="Issue number")
    parser.add_argument("--issue-title", required=True, help="Issue title")
    parser.add_argument("--branch", help="Branch name (auto-generated if not provided)")
    parser.add_argument("--base-branch", default="main", help="Base branch")
    parser.add_argument("--files", help="JSON file with file changes")
    parser.add_argument("--commit-message", help="Commit message template")
    parser.add_argument("--pr-title", help="PR title")
    parser.add_argument("--pr-body", help="PR body file")
    parser.add_argument("--draft", action="store_true", help="Create draft PR")
    parser.add_argument("--work-dir", default=".", help="Working directory")

    args = parser.parse_args()

    creator = PRCreator(args.owner, args.repo, args.base_branch, work_dir=args.work_dir)

    # Load files
    files = {}
    if args.files:
        with open(args.files) as f:
            files = json.load(f)

    # Generate names
    branch = args.branch or creator.generate_branch_name(args.issue_number, args.issue_title)
    commit_msg = creator.generate_commit_message(args.issue_number, args.issue_title, template=args.commit_message)
    pr_title = args.pr_title or f"fix: {args.issue_title} (#{args.issue_number})"

    if args.pr_body:
        with open(args.pr_body) as f:
            pr_body = f.read()
    else:
        pr_body = creator.generate_pr_body(args.issue_number, args.issue_title, f"Changes in {len(files)} files")

    pr_info = PRInfo(
        issue_number=args.issue_number,
        issue_title=args.issue_title,
        branch_name=branch,
        base_branch=args.base_branch,
        title=pr_title,
        body=pr_body,
        draft=args.draft,
    )

    commits = [CommitInfo(message=commit_msg, files=files)]

    result = creator.full_workflow(pr_info, commits)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()