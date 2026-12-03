#!/usr/bin/env python3
"""
GitHub API client wrapper for GitHub Issue Automation skill.
Supports REST API and GraphQL with authentication, pagination, rate limiting.
"""
import os
import json
import time
import base64
from typing import Dict, Any, Optional, List, Iterator, Union
from dataclasses import dataclass, asdict
from enum import Enum
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


class GitHubAPIError(Exception):
    """GitHub API error with status code and response."""
    def __init__(self, message: str, status_code: int = None, response: Dict = None):
        super().__init__(message)
        self.status_code = status_code
        self.response = response


class AuthMethod(str, Enum):
    TOKEN = "token"
    GH_CLI = "gh_cli"
    APP = "github_app"


@dataclass
class GitHubIssue:
    """Structured GitHub issue representation."""
    number: int
    title: str
    body: str
    state: str
    labels: List[str]
    assignees: List[str]
    created_at: str
    updated_at: str
    url: str
    repository: Dict[str, str]  # {owner, name}
    author: str
    comments: int = 0
    reactions: Dict[str, int] = None

    @classmethod
    def from_api(cls, data: Dict[str, Any], repo_owner: str, repo_name: str) -> "GitHubIssue":
        return cls(
            number=data["number"],
            title=data["title"],
            body=data["body"] or "",
            state=data["state"],
            labels=[l["name"] for l in data.get("labels", [])],
            assignees=[a["login"] for a in data.get("assignees", [])],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            url=data["html_url"],
            repository={"owner": repo_owner, "name": repo_name},
            author=data["user"]["login"],
            comments=data.get("comments", 0),
            reactions=data.get("reactions", {}),
        )


@dataclass
class GitHubPR:
    """Pull request representation."""
    number: int
    title: str
    body: str
    state: str
    head_ref: str
    base_ref: str
    url: str
    draft: bool
    created_at: str
    updated_at: str
    mergeable: Optional[bool] = None


class GitHubAPIClient:
    """GitHub REST/GraphQL API client with rate limiting and pagination."""

    def __init__(
        self,
        token: Optional[str] = None,
        auth_method: AuthMethod = AuthMethod.TOKEN,
        api_base_url: str = "https://api.github.com",
        graphql_url: str = "https://api.github.com/graphql",
        rate_limit_buffer: int = 100,
    ):
        self.api_base_url = api_base_url.rstrip("/")
        self.graphql_url = graphql_url
        self.rate_limit_buffer = rate_limit_buffer
        self.auth_method = auth_method
        self._token = token or self._get_token_from_env()
        self._session = self._create_session()
        self._rate_limit_remaining = 5000
        self._rate_limit_reset = 0

    def _get_token_from_env(self) -> Optional[str]:
        """Get token from environment or gh CLI."""
        # Try GITHUB_TOKEN env var
        token = os.environ.get("GITHUB_TOKEN")
        if token:
            return token

        # Try gh CLI auth
        try:
            result = subprocess.run(
                ["gh", "auth", "token"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                return result.stdout.strip()
        except Exception:
            pass

        return None

    def _create_session(self) -> requests.Session:
        """Create requests session with retry strategy."""
        session = requests.Session()

        retry_strategy = Retry(
            total=3,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["HEAD", "GET", "PUT", "DELETE", "OPTIONS", "TRACE", "POST", "PATCH"],
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        session.mount("https://", adapter)
        session.mount("http://", adapter)

        return session

    def _get_headers(self) -> Dict[str, str]:
        """Get request headers with authentication."""
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _check_rate_limit(self, response: requests.Response) -> None:
        """Update rate limit tracking from response headers."""
        if "X-RateLimit-Remaining" in response.headers:
            self._rate_limit_remaining = int(response.headers["X-RateLimit-Remaining"])
        if "X-RateLimit-Reset" in response.headers:
            self._rate_limit_reset = int(response.headers["X-RateLimit-Reset"])

        # Handle rate limit exceeded
        if response.status_code == 403 and "rate limit" in response.text.lower():
            reset_time = self._rate_limit_reset - time.time()
            if reset_time > 0:
                sleep_time = min(reset_time + 1, 60)
                time.sleep(sleep_time)

    def _request(
        self,
        method: str,
        endpoint: str,
        params: Dict = None,
        json_data: Dict = None,
        headers: Dict = None,
    ) -> requests.Response:
        """Make HTTP request with rate limit handling."""
        url = f"{self.api_base_url}{endpoint}"
        request_headers = self._get_headers()
        if headers:
            request_headers.update(headers)

        response = self._session.request(
            method=method,
            url=url,
            params=params,
            json=json_data,
            headers=request_headers,
            timeout=30,
        )

        self._check_rate_limit(response)

        if response.status_code >= 400:
            raise GitHubAPIError(
                f"GitHub API error: {response.status_code} - {response.text}",
                status_code=response.status_code,
                response=response.json() if response.text else {},
            )

        return response

    def _graphql(self, query: str, variables: Dict = None) -> Dict[str, Any]:
        """Execute GraphQL query."""
        response = self._session.post(
            self.graphql_url,
            json={"query": query, "variables": variables or {}},
            headers=self._get_headers(),
            timeout=30,
        )
        self._check_rate_limit(response)

        if response.status_code >= 400:
            raise GitHubAPIError(
                f"GraphQL error: {response.status_code} - {response.text}",
                status_code=response.status_code,
                response=response.json() if response.text else {},
            )

        data = response.json()
        if "errors" in data:
            raise GitHubAPIError(
                f"GraphQL errors: {data['errors']}",
                status_code=response.status_code,
                response=data,
            )

        return data.get("data", {})

    # Issue fetching methods

    def get_repo_issues(
        self,
        owner: str,
        repo: str,
        state: str = "open",
        labels: List[str] = None,
        assignee: str = None,
        creator: str = None,
        mentioned: str = None,
        sort: str = "created",
        direction: str = "desc",
        since: str = None,
        per_page: int = 100,
        max_pages: int = 10,
    ) -> List[GitHubIssue]:
        """Fetch issues from a repository with pagination."""
        issues = []
        page = 1

        params = {
            "state": state,
            "sort": sort,
            "direction": direction,
            "per_page": min(per_page, 100),
        }
        if labels:
            params["labels"] = ",".join(labels)
        if assignee:
            params["assignee"] = assignee
        if creator:
            params["creator"] = creator
        if mentioned:
            params["mentioned"] = mentioned
        if since:
            params["since"] = since

        while page <= max_pages:
            params["page"] = page
            response = self._request("GET", f"/repos/{owner}/{repo}/issues", params=params)
            data = response.json()

            if not data:
                break

            for item in data:
                # Skip pull requests (they appear in issues endpoint)
                if "pull_request" in item:
                    continue
                issues.append(GitHubIssue.from_api(item, owner, repo))

            # Check for next page
            if "next" not in response.links:
                break
            page += 1

        return issues

    def get_issue(self, owner: str, repo: str, issue_number: int) -> GitHubIssue:
        """Get a single issue by number."""
        response = self._request("GET", f"/repos/{owner}/{repo}/issues/{issue_number}")
        return GitHubIssue.from_api(response.json(), owner, repo)

    def get_issue_comments(self, owner: str, repo: str, issue_number: int) -> List[Dict]:
        """Get comments on an issue."""
        response = self._request("GET", f"/repos/{owner}/{repo}/issues/{issue_number}/comments")
        return response.json()

    # Repository and branch methods

    def get_repo(self, owner: str, repo: str) -> Dict[str, Any]:
        """Get repository information."""
        response = self._request("GET", f"/repos/{owner}/{repo}")
        return response.json()

    def get_branch(self, owner: str, repo: str, branch: str) -> Dict[str, Any]:
        """Get branch information."""
        response = self._request("GET", f"/repos/{owner}/{repo}/branches/{branch}")
        return response.json()

    def create_ref(self, owner: str, repo: str, ref: str, sha: str) -> Dict[str, Any]:
        """Create a new branch reference."""
        response = self._request(
            "POST",
            f"/repos/{owner}/{repo}/git/refs",
            json_data={"ref": f"refs/heads/{ref}", "sha": sha},
        )
        return response.json()

    def get_file_content(self, owner: str, repo: str, path: str, ref: str = None) -> Dict[str, Any]:
        """Get file content from repository."""
        params = {}
        if ref:
            params["ref"] = ref
        response = self._request("GET", f"/repos/{owner}/{repo}/contents/{path}", params=params)
        return response.json()

    def create_or_update_file(
        self,
        owner: str,
        repo: str,
        path: str,
        content: str,
        message: str,
        branch: str,
        sha: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create or update a file in the repository."""
        encoded_content = base64.b64encode(content.encode()).decode()
        data = {
            "message": message,
            "content": encoded_content,
            "branch": branch,
        }
        if sha:
            data["sha"] = sha

        response = self._request(
            "PUT",
            f"/repos/{owner}/{repo}/contents/{path}",
            json_data=data,
        )
        return response.json()

    def create_commit(
        self,
        owner: str,
        repo: str,
        message: str,
        tree_sha: str,
        parents: List[str],
    ) -> Dict[str, Any]:
        """Create a commit."""
        response = self._request(
            "POST",
            f"/repos/{owner}/{repo}/git/commits",
            json_data={
                "message": message,
                "tree": tree_sha,
                "parents": parents,
            },
        )
        return response.json()

    def create_tree(
        self,
        owner: str,
        repo: str,
        tree: List[Dict[str, Any]],
        base_tree: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create a tree object."""
        data = {"tree": tree}
        if base_tree:
            data["base_tree"] = base_tree

        response = self._request(
            "POST",
            f"/repos/{owner}/{repo}/git/trees",
            json_data=data,
        )
        return response.json()

    def update_ref(self, owner: str, repo: str, ref: str, sha: str, force: bool = False) -> Dict[str, Any]:
        """Update a reference (branch)."""
        response = self._request(
            "PATCH",
            f"/repos/{owner}/{repo}/git/refs/heads/{ref}",
            json_data={"sha": sha, "force": force},
        )
        return response.json()

    # Pull request methods

    def create_pull_request(
        self,
        owner: str,
        repo: str,
        title: str,
        body: str,
        head: str,
        base: str,
        draft: bool = False,
    ) -> GitHubPR:
        """Create a pull request."""
        response = self._request(
            "POST",
            f"/repos/{owner}/{repo}/pulls",
            json_data={
                "title": title,
                "body": body,
                "head": head,
                "base": base,
                "draft": draft,
            },
        )
        data = response.json()
        return GitHubPR(
            number=data["number"],
            title=data["title"],
            body=data["body"] or "",
            state=data["state"],
            head_ref=data["head"]["ref"],
            base_ref=data["base"]["ref"],
            url=data["html_url"],
            draft=data["draft"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            mergeable=data.get("mergeable"),
        )

    def get_pull_request(self, owner: str, repo: str, pr_number: int) -> GitHubPR:
        """Get a pull request."""
        response = self._request("GET", f"/repos/{owner}/{repo}/pulls/{pr_number}")
        data = response.json()
        return GitHubPR(
            number=data["number"],
            title=data["title"],
            body=data["body"] or "",
            state=data["state"],
            head_ref=data["head"]["ref"],
            base_ref=data["base"]["ref"],
            url=data["html_url"],
            draft=data["draft"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            mergeable=data.get("mergeable"),
        )

    def merge_pull_request(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        commit_title: str = None,
        commit_message: str = None,
        merge_method: str = "merge",
    ) -> Dict[str, Any]:
        """Merge a pull request."""
        data = {"merge_method": merge_method}
        if commit_title:
            data["commit_title"] = commit_title
        if commit_message:
            data["commit_message"] = commit_message

        response = self._request(
            "PUT",
            f"/repos/{owner}/{repo}/pulls/{pr_number}/merge",
            json_data=data,
        )
        return response.json()

    def delete_branch(self, owner: str, repo: str, branch: str) -> bool:
        """Delete a branch."""
        try:
            self._request("DELETE", f"/repos/{owner}/{repo}/git/refs/heads/{branch}")
            return True
        except GitHubAPIError:
            return False

    # GraphQL methods for complex queries

    def search_issues(
        self,
        query: str,
        first: int = 50,
    ) -> List[GitHubIssue]:
        """Search issues using GraphQL."""
        gql_query = """
        query SearchIssues($query: String!, $first: Int!) {
            search(query: $query, type: ISSUE, first: $first) {
                nodes {
                    ... on Issue {
                        number
                        title
                        body
                        state
                        labels(first: 20) { nodes { name } }
                        assignees(first: 10) { nodes { login } }
                        createdAt
                        updatedAt
                        url
                        repository { owner { login } name }
                        author { login }
                        comments { totalCount }
                        reactionGroups { content reactors { totalCount } }
                    }
                }
            }
        }
        """
        data = self._graphql(gql_query, {"query": query, "first": first})
        issues = []
        for node in data.get("search", {}).get("nodes", []):
            labels = [l["name"] for l in node["labels"]["nodes"]]
            assignees = [a["login"] for a in node["assignees"]["nodes"]]
            reactions = {}
            for rg in node["reactionGroups"]:
                reactions[rg["content"]] = rg["reactors"]["totalCount"]

            issues.append(GitHubIssue(
                number=node["number"],
                title=node["title"],
                body=node["body"] or "",
                state=node["state"].lower(),
                labels=labels,
                assignees=assignees,
                created_at=node["createdAt"],
                updated_at=node["updatedAt"],
                url=node["url"],
                repository={
                    "owner": node["repository"]["owner"]["login"],
                    "name": node["repository"]["name"],
                },
                author=node["author"]["login"],
                comments=node["comments"]["totalCount"],
                reactions=reactions,
            ))
        return issues


import subprocess  # For gh CLI token retrieval