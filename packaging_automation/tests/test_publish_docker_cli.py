from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

from .. import publish_docker
from ..publish_docker import main


def _git(repo_dir: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _dockerfile_content(version: str, package_revision: int = 1) -> str:
    return (
        "FROM postgres:18.7\n"
        f"ARG VERSION={version}\n"
        f"ENV CITUS_VERSION=${{VERSION}}.citus-{package_revision}\n"
    )


def _create_detached_tag_checkout(tmp_path: Path) -> Path:
    """Create a bare origin and a detached tag checkout with no local master."""
    origin_dir = tmp_path / "origin.git"
    seed_dir = tmp_path / "seed"
    checkout_dir = tmp_path / "checkout"

    _git(tmp_path, "init", "--bare", "-b", "master", str(origin_dir))
    seed_dir.mkdir()
    _git(seed_dir, "init", "-b", "master")
    _git(seed_dir, "config", "user.name", "Test User")
    _git(seed_dir, "config", "user.email", "test@example.com")
    (seed_dir / "Dockerfile").write_text(
        _dockerfile_content("15.1.0", 1), encoding="utf-8"
    )
    _git(seed_dir, "add", ".")
    _git(seed_dir, "commit", "-m", "release 15.1.0-1")
    _git(seed_dir, "tag", "v15.1.0")
    _git(seed_dir, "remote", "add", "origin", str(origin_dir))
    _git(seed_dir, "push", "origin", "master", "--tags")

    (seed_dir / "Dockerfile").write_text(
        _dockerfile_content("15.1.0", 2), encoding="utf-8"
    )
    _git(seed_dir, "add", ".")
    _git(seed_dir, "commit", "-m", "bump 15.1.0 to package revision 2")
    _git(seed_dir, "push", "origin", "master")

    _git(seed_dir, "checkout", "-b", "side-branch", "refs/tags/v15.1.0")
    (seed_dir / "Dockerfile").write_text(
        _dockerfile_content("15.1.1", 1), encoding="utf-8"
    )
    _git(seed_dir, "add", ".")
    _git(seed_dir, "commit", "-m", "side commit")
    _git(seed_dir, "tag", "v15.1.1")
    _git(seed_dir, "push", "origin", "side-branch", "--tags")

    _git(tmp_path, "clone", str(origin_dir), str(checkout_dir))
    _git(checkout_dir, "checkout", "--detach", "refs/tags/v15.1.0")
    _git(checkout_dir, "branch", "-D", "master")
    return checkout_dir


def test_workflow_call_publishes_tag_from_detached_checkout(tmp_path, monkeypatch):
    checkout_dir = _create_detached_tag_checkout(tmp_path)
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        main(
            [
                "--pipeline_trigger_type",
                "workflow_call",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--image_type",
                "postgres_18",
            ]
        )

    build_mock.assert_called_once_with(
        dockerfile="postgres-18/Dockerfile",
        platforms="linux/amd64",
        image_tags=[
            "citusdata/citus:15-pg18",
            "citusdata/citus:15.1-pg18",
            "citusdata/citus:15.1.0-pg18",
        ],
        will_image_be_published=True,
    )


def test_workflow_call_publishes_revision_bump_from_newer_commit(tmp_path, monkeypatch):
    checkout_dir = _create_detached_tag_checkout(tmp_path)
    _git(checkout_dir, "checkout", "--detach", "refs/remotes/origin/master")
    assert _git(checkout_dir, "rev-parse", "HEAD") != _git(
        checkout_dir, "rev-parse", "refs/tags/v15.1.0^{commit}"
    )
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        main(
            [
                "--pipeline_trigger_type",
                "workflow_call",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--image_type",
                "latest",
            ]
        )

    build_mock.assert_called_once_with(
        dockerfile="Dockerfile",
        platforms="linux/amd64",
        image_tags=[
            "citusdata/citus:15",
            "citusdata/citus:15.1",
            "citusdata/citus:15.1.0",
        ],
        will_image_be_published=True,
    )


def test_workflow_call_refuses_mismatched_dockerfile_version(tmp_path, monkeypatch):
    checkout_dir = _create_detached_tag_checkout(tmp_path)
    (checkout_dir / "Dockerfile").write_text(
        _dockerfile_content("15.0.0", 1), encoding="utf-8"
    )
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        with pytest.raises(ValueError, match="ARG VERSION=15.0.0.*v15.1.0"):
            main(
                [
                    "--pipeline_trigger_type",
                    "workflow_call",
                    "--github_ref",
                    "refs/tags/v15.1.0",
                    "--image_type",
                    "latest",
                ]
            )

    build_mock.assert_not_called()


def test_workflow_call_does_not_publish_tag_outside_master(tmp_path, monkeypatch):
    checkout_dir = _create_detached_tag_checkout(tmp_path)
    _git(checkout_dir, "checkout", "--detach", "refs/tags/v15.1.1")
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        main(
            [
                "--pipeline_trigger_type",
                "workflow_call",
                "--github_ref",
                "refs/tags/v15.1.1",
                "--image_type",
                "latest",
            ]
        )

    build_mock.assert_called_once_with(
        dockerfile="Dockerfile",
        platforms="linux/amd64",
        image_tags=[
            "citusdata/citus:15",
            "citusdata/citus:15.1",
            "citusdata/citus:15.1.1",
        ],
        will_image_be_published=False,
    )

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        with pytest.raises(ValueError, match="refs/tags/"):
            main(
                [
                    "--pipeline_trigger_type",
                    "workflow_call",
                    "--github_ref",
                    "refs/heads/master",
                    "--image_type",
                    "latest",
                ]
            )
    build_mock.assert_not_called()


def test_manual_tags_trigger_publishes_matching_version(tmp_path, monkeypatch):
    (tmp_path / "Dockerfile").write_text(
        _dockerfile_content("15.1.0", 2), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        main(
            [
                "--pipeline_trigger_type",
                "workflow_dispatch",
                "--github_ref",
                "refs/heads/master",
                "--manual_trigger_type",
                "tags",
                "--tag_name",
                "v15.1.0",
                "--image_type",
                "latest",
                "--is_test",
            ]
        )

    build_mock.assert_called_once_with(
        dockerfile="Dockerfile",
        platforms="linux/amd64",
        image_tags=[
            "citusdata/citus:15",
            "citusdata/citus:15.1",
            "citusdata/citus:15.1.0",
        ],
        will_image_be_published=False,
    )


def test_manual_tags_trigger_refuses_mismatched_dockerfile_version(
    tmp_path, monkeypatch
):
    (tmp_path / "Dockerfile").write_text(
        _dockerfile_content("15.0.0", 1), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        with pytest.raises(ValueError, match="ARG VERSION=15.0.0.*v15.1.0"):
            main(
                [
                    "--pipeline_trigger_type",
                    "workflow_dispatch",
                    "--github_ref",
                    "refs/heads/master",
                    "--manual_trigger_type",
                    "tags",
                    "--tag_name",
                    "v15.1.0",
                    "--image_type",
                    "latest",
                    "--is_test",
                ]
            )
    build_mock.assert_not_called()


def test_tag_push_publishes_matching_version(tmp_path, monkeypatch):
    checkout_dir = _create_detached_tag_checkout(tmp_path)
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        main(
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--image_type",
                "latest",
            ]
        )

    build_mock.assert_called_once_with(
        dockerfile="Dockerfile",
        platforms="linux/amd64",
        image_tags=[
            "citusdata/citus:15",
            "citusdata/citus:15.1",
            "citusdata/citus:15.1.0",
        ],
        will_image_be_published=True,
    )


def test_tag_push_refuses_mismatched_dockerfile_version(tmp_path, monkeypatch):
    (tmp_path / "Dockerfile").write_text(
        _dockerfile_content("15.0.0", 1), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        with pytest.raises(ValueError, match="ARG VERSION=15.0.0.*v15.0.1"):
            main(
                [
                    "--pipeline_trigger_type",
                    "push",
                    "--github_ref",
                    "refs/tags/v15.0.1",
                    "--is_test",
                ]
            )

    build_mock.assert_not_called()


def test_tag_push_refuses_prerelease_tag(tmp_path, monkeypatch):
    (tmp_path / "Dockerfile").write_text(
        _dockerfile_content("15.1.0_beta1", 1), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        with pytest.raises(ValueError, match="stable release tag"):
            main(
                [
                    "--pipeline_trigger_type",
                    "push",
                    "--github_ref",
                    "refs/tags/v15.1.0_beta1",
                    "--image_type",
                    "latest",
                    "--is_test",
                ]
            )

    build_mock.assert_not_called()


def test_branch_push_builds_main_image_without_tag_check(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-b", "master")
    monkeypatch.chdir(tmp_path)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        main(
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/heads/master",
                "--image_type",
                "latest",
                "--is_test",
            ]
        )

    build_mock.assert_called_once_with(
        dockerfile="Dockerfile",
        platforms="linux/amd64",
        image_tags=["citusdata/citus:latest"],
        will_image_be_published=False,
    )


def test_manual_tags_trigger_rejects_invalid_inputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        with pytest.raises(ValueError, match="stable release tag"):
            main(
                [
                    "--pipeline_trigger_type",
                    "workflow_dispatch",
                    "--github_ref",
                    "refs/heads/master",
                    "--manual_trigger_type",
                    "tags",
                    "--tag_name",
                    "v15.1.0_beta1",
                    "--image_type",
                    "latest",
                ]
            )

        with pytest.raises(ValueError, match="tag_name"):
            main(
                [
                    "--pipeline_trigger_type",
                    "workflow_dispatch",
                    "--github_ref",
                    "refs/heads/master",
                    "--manual_trigger_type",
                    "tags",
                    "--image_type",
                    "latest",
                ]
            )

        with pytest.raises(ValueError, match="tag_name"):
            main(
                [
                    "--pipeline_trigger_type",
                    "workflow_dispatch",
                    "--github_ref",
                    "refs/heads/master",
                    "--manual_trigger_type",
                    "main",
                    "--tag_name",
                    "v15.1.0",
                    "--image_type",
                    "latest",
                ]
            )
    build_mock.assert_not_called()
