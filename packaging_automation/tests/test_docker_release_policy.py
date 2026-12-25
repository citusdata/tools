from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from .. import docker_release_policy, update_docker
from ..common_validations import parse_citus_source_tag
from ..docker_release_policy import (
    parse_dockerfile_release,
    required_apt_packages,
    verify_apt_packages_published,
)


def _create_docker_dir(
    tmp_path: Path,
    version: str = "15.0.0",
    revision: int = 2,
    pkgvars: str = (
        "postgres_17_version=17.12\n"
        "postgres_18_version=18.7\n"
        "postgres_19_version=19.0\n"
    ),
) -> Path:
    repo_dir = tmp_path / "docker"
    repo_dir.mkdir()
    (repo_dir / "Dockerfile").write_text(
        "FROM postgres:18.7\n"
        f"ARG VERSION={version}\n"
        f"ENV CITUS_VERSION=${{VERSION}}.citus-{revision}\n",
        encoding="utf-8",
    )
    (repo_dir / "pkgvars").write_text(pkgvars, encoding="utf-8")
    (repo_dir / "CHANGELOG.md").write_text(
        f"### citus-docker v{version}.docker (December 09,2026) ###\n\n"
        f"* Bump Citus version to {version}\n",
        encoding="utf-8",
    )
    (repo_dir / "alpine").mkdir()
    return repo_dir


def _run_update(repo_dir: Path, source_tag: str, revision: int = 1, force: str = ""):
    argv = [
        "--source_tag",
        source_tag,
        "--package-revision",
        str(revision),
        "--exec_path",
        str(repo_dir),
    ]
    if force:
        argv.extend(["--force_docker", force])
    update_docker.main(argv)


def test_new_minor_release_on_current_line_updates_docker(tmp_path):
    repo_dir = _create_docker_dir(tmp_path, version="15.0.0", revision=2)
    with patch.object(update_docker, "verify_apt_packages_published") as apt_check:
        _run_update(repo_dir, "v15.1.0", revision=1)

    apt_check.assert_called_once()
    dockerfile = (repo_dir / "Dockerfile").read_text(encoding="utf-8")
    assert "ARG VERSION=15.1.0\n" in dockerfile
    assert "ENV CITUS_VERSION=${VERSION}.citus-1\n" in dockerfile


def test_patch_release_on_current_line_skips_unless_forced(tmp_path):
    repo_dir = _create_docker_dir(tmp_path, version="15.0.0", revision=2)
    original = (repo_dir / "Dockerfile").read_text(encoding="utf-8")

    with patch.object(update_docker, "verify_apt_packages_published") as apt_check:
        _run_update(repo_dir, "v15.0.1", revision=1, force="false")
    apt_check.assert_not_called()
    assert (repo_dir / "Dockerfile").read_text(encoding="utf-8") == original

    with patch.object(update_docker, "verify_apt_packages_published") as apt_check:
        _run_update(repo_dir, "v15.0.1", revision=1, force="true")
    apt_check.assert_called_once()
    assert "ARG VERSION=15.0.1\n" in (repo_dir / "Dockerfile").read_text(
        encoding="utf-8"
    )


def test_revision_bump_on_current_version_updates_and_same_revision_skips(tmp_path):
    repo_dir = _create_docker_dir(tmp_path, version="15.0.0", revision=2)
    original = (repo_dir / "Dockerfile").read_text(encoding="utf-8")

    with patch.object(update_docker, "verify_apt_packages_published") as apt_check:
        _run_update(repo_dir, "v15.0.0", revision=2)
    apt_check.assert_not_called()
    assert (repo_dir / "Dockerfile").read_text(encoding="utf-8") == original

    with patch.object(update_docker, "verify_apt_packages_published") as apt_check:
        _run_update(repo_dir, "v15.0.0", revision=3)
    apt_check.assert_called_once()
    assert "ENV CITUS_VERSION=${VERSION}.citus-3\n" in (
        repo_dir / "Dockerfile"
    ).read_text(encoding="utf-8")


def test_older_line_and_prerelease_skip_normally_and_fail_when_forced(tmp_path):
    repo_dir = _create_docker_dir(tmp_path, version="15.0.0", revision=2)
    original = (repo_dir / "Dockerfile").read_text(encoding="utf-8")

    for tag in ("v14.4.1", "v15.1.0_beta1"):
        with patch.object(update_docker, "verify_apt_packages_published") as apt_check:
            _run_update(repo_dir, tag, revision=1)
        apt_check.assert_not_called()
        assert (repo_dir / "Dockerfile").read_text(encoding="utf-8") == original

        with pytest.raises(ValueError, match="Cannot force"):
            _run_update(repo_dir, tag, revision=1, force="true")


def test_newer_major_line_fails_and_leaves_files_unchanged(tmp_path):
    repo_dir = _create_docker_dir(tmp_path, version="15.0.0", revision=2)
    original = (repo_dir / "Dockerfile").read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="manual PR first"):
        _run_update(repo_dir, "v16.0.0", revision=1)
    assert (repo_dir / "Dockerfile").read_text(encoding="utf-8") == original


def test_backwards_version_or_revision_fails_and_leaves_files_unchanged(tmp_path):
    repo_dir = _create_docker_dir(tmp_path, version="15.1.0", revision=2)
    original = (repo_dir / "Dockerfile").read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="backwards"):
        _run_update(repo_dir, "v15.0.0", revision=1)
    with pytest.raises(ValueError, match="backwards"):
        _run_update(repo_dir, "v15.1.0", revision=1)
    assert (repo_dir / "Dockerfile").read_text(encoding="utf-8") == original


def _apt_response(body: str) -> MagicMock:
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.text = body
    return resp


def test_apt_index_check_handles_found_missing_and_wrong_revision(tmp_path):
    full_index = (
        "Package: postgresql-17-citus-15.1\n"
        "Version: 15.1.0.citus-1\n"
        "Architecture: amd64\n"
        "Filename: pool/trixie/main/p/postgresql-17-citus-15.1_15.1.0.citus-1.deb\n\n"
        "Package: postgresql-17-citus-15.1\n"
        "Version: 15.1.0.citus-2\n"
        "Architecture: amd64\n"
        "Filename: pool/trixie/main/p/postgresql-17-citus-15.1_15.1.0.citus-2.deb\n\n"
        "Package: postgresql-18-citus-15.1\n"
        "Version: 15.1.0.citus-2\n"
        "Architecture: amd64\n"
        "Filename: pool/trixie/main/p/postgresql-18-citus-15.1_15.1.0.citus-2.deb\n"
    )
    wrong_rev_index = full_index.replace(
        "Package: postgresql-18-citus-15.1\nVersion: 15.1.0.citus-2",
        "Package: postgresql-18-citus-15.1\nVersion: 15.1.0.citus-1",
    )
    required = required_apt_packages(
        parse_citus_source_tag("v15.1.0"),
        2,
        ["17", "18"],
    )

    with patch.object(
        docker_release_policy.requests,
        "get",
        return_value=_apt_response(full_index),
    ):
        verify_apt_packages_published(required, attempts=1, retry_interval_seconds=0)

    repo_dir = _create_docker_dir(
        tmp_path,
        version="15.0.0",
        revision=2,
        pkgvars="postgres_17_version=17.12\npostgres_18_version=18.7\n",
    )
    original = (repo_dir / "Dockerfile").read_text(encoding="utf-8")
    with patch.object(
        docker_release_policy.requests,
        "get",
        return_value=_apt_response(wrong_rev_index),
    ), patch.object(docker_release_policy.time, "sleep"):
        with pytest.raises(
            RuntimeError, match="postgresql-18-citus-15.1=15.1.0.citus-2"
        ):
            _run_update(repo_dir, "v15.1.0", revision=2)
    assert (repo_dir / "Dockerfile").read_text(encoding="utf-8") == original

    responses = iter([_apt_response(""), _apt_response(full_index)])
    with patch.object(
        docker_release_policy.requests,
        "get",
        side_effect=lambda *_args, **_kwargs: next(responses),
    ):
        verify_apt_packages_published(required, attempts=2, retry_interval_seconds=0)


def test_parse_dockerfile_release_reads_version_and_revision_and_rejects_other_formats():
    assert parse_dockerfile_release(
        "FROM postgres:18.7\n"
        "ARG VERSION=15.0.0\n"
        "ENV CITUS_VERSION=${VERSION}.citus-2\n"
    ) == ("15.0.0", 2)
    assert parse_dockerfile_release(
        "FROM postgres:18.7\r\n"
        "ARG VERSION=15.0.0-rc.1\r\n"
        "ENV CITUS_VERSION=${VERSION}.citus-1\r\n"
    ) == ("15.0.0-rc.1", 1)
    # Docker releases before v15.0.0 use a space instead of "=".
    assert parse_dockerfile_release(
        "ARG VERSION=14.2.0\nENV CITUS_VERSION ${VERSION}.citus-1\n"
    ) == ("14.2.0", 1)

    invalid_dockerfiles = [
        "FROM postgres:18.7\nENV CITUS_VERSION=${VERSION}.citus-1\n",
        "ARG VERSION=latest\nENV CITUS_VERSION=${VERSION}.citus-1\n",
        "ARG VERSION=15.0.0\nENV CITUS_VERSION = ${VERSION}.citus-2\n",
        "ARG VERSION=15.0.0\nENV CITUS_VERSION= ${VERSION}.citus-2\n",
        "ARG VERSION=15.0.0\nENV CITUS_VERSION=15.0.0.citus-2\n",
        "ARG VERSION=15.0.0\nENV CITUS_VERSION=${VERSION}.citus-0\n",
        "ARG VERSION=15.0.0\nENV CITUS_VERSION=${VERSION}.citus-01\n",
        "ARG VERSION=15.0.0\nARG VERSION=15.1.0\nENV CITUS_VERSION=${VERSION}.citus-1\n",
        (
            "ARG VERSION=15.0.0\n"
            "ENV CITUS_VERSION=${VERSION}.citus-1\n"
            "ENV CITUS_VERSION=${VERSION}.citus-2\n"
        ),
        (
            "ARG VERSION=15.0.0\nENV CITUS_VERSION=${VERSION}.citus-1\n"
            "ENV CITUS_VERSION ${VERSION}.citus-1\n"
        ),
        "ARG VERSION=15.0.0\n",
    ]
    for content in invalid_dockerfiles:
        with pytest.raises(ValueError):
            parse_dockerfile_release(content)
