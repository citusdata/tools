import json
from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

from .. import docker_registry
from ..docker_registry import (
    inspect_published_release,
    is_published_release_newer,
    resolve_head_commit,
    resolve_remote_branch_head,
)


def _debian_image_json(
    version: str, package_revision: int, pg_version: str = "18.6-1.pgdg13+1"
) -> str:
    payload = {
        "architecture": "amd64",
        "os": "linux",
        "config": {
            "Env": [
                f"PG_VERSION={pg_version}",
                f"CITUS_VERSION={version}.citus-{package_revision}",
            ],
            "Labels": {"org.label-schema.version": version},
        },
    }
    return json.dumps(payload)


def _alpine_multi_arch_json(version: str, pg_version: str = "18.6") -> str:
    payload = {
        "linux/amd64": {
            "architecture": "amd64",
            "os": "linux",
            "config": {
                "Env": [f"PG_VERSION={pg_version}"],
                "Labels": {"org.label-schema.version": f"{version}-alpine"},
            },
        },
        "linux/arm64": {
            "architecture": "arm64",
            "os": "linux",
            "config": {
                "Env": [f"PG_VERSION={pg_version}"],
                "Labels": {"org.label-schema.version": f"{version}-alpine"},
            },
        },
        "unknown/unknown": {
            "architecture": "unknown",
            "os": "unknown",
            "config": {},
        },
    }
    return json.dumps(payload)


def _completed(
    returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=["docker", "buildx", "imagetools", "inspect"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def test_resolve_remote_branch_head_reads_live_origin_and_fails_closed(tmp_path):
    def run_git(repo_dir: Path, *args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=repo_dir,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    origin_dir = tmp_path / "origin.git"
    seed_dir = tmp_path / "seed"
    checkout_dir = tmp_path / "checkout"

    run_git(tmp_path, "init", "--bare", "-b", "master", str(origin_dir))
    seed_dir.mkdir()
    run_git(seed_dir, "init", "-b", "master")
    run_git(seed_dir, "config", "user.name", "Test User")
    run_git(seed_dir, "config", "user.email", "test@example.com")
    (seed_dir / "README").write_text("commit 1\n", encoding="utf-8")
    run_git(seed_dir, "add", ".")
    run_git(seed_dir, "commit", "-m", "first commit")
    first_sha = run_git(seed_dir, "rev-parse", "HEAD")
    run_git(seed_dir, "remote", "add", "origin", str(origin_dir))
    run_git(seed_dir, "push", "origin", "master")

    run_git(tmp_path, "clone", str(origin_dir), str(checkout_dir))

    (seed_dir / "README").write_text("commit 2\n", encoding="utf-8")
    run_git(seed_dir, "add", ".")
    run_git(seed_dir, "commit", "-m", "second commit")
    second_sha = run_git(seed_dir, "rev-parse", "HEAD")
    run_git(seed_dir, "push", "origin", "master")

    # Simulate actions/checkout on a workflow re-run: local origin/master still
    # points at the older checked-out commit while the live remote moved ahead.
    assert resolve_head_commit(checkout_dir) == first_sha
    assert run_git(checkout_dir, "rev-parse", "refs/remotes/origin/master") == first_sha
    assert resolve_remote_branch_head(checkout_dir, "master") == second_sha

    with pytest.raises(RuntimeError, match="Could not resolve live remote branch"):
        resolve_remote_branch_head(checkout_dir, "no-such-branch")

    with patch.object(
        docker_registry.subprocess,
        "run",
        return_value=_completed(128, stderr="fatal: repository not found"),
    ):
        with pytest.raises(RuntimeError, match="repository not found"):
            resolve_remote_branch_head(checkout_dir, "master")
        with pytest.raises(RuntimeError, match="repository not found"):
            resolve_head_commit(checkout_dir)

    with patch.object(
        docker_registry.subprocess,
        "run",
        return_value=_completed(0, stdout=""),
    ):
        with pytest.raises(RuntimeError, match="Could not resolve live remote branch"):
            resolve_remote_branch_head(checkout_dir, "master")


@pytest.mark.parametrize(
    "image_ref,result,expected",
    [
        (
            "citusdata/citus:15.0.0",
            _completed(0, stdout=_debian_image_json("15.0.0", 2)),
            ("15.0.0", 2),
        ),
        (
            "citusdata/citus:15.0.0-alpine",
            _completed(0, stdout=_alpine_multi_arch_json("15.0.0")),
            ("15.0.0", None),
        ),
        (
            "citusdata/citus:99.0.0",
            _completed(1, stderr="ERROR: docker.io/citusdata/citus:99.0.0: not found"),
            None,
        ),
        (
            "citusdata/citus:99.0.0",
            _completed(1, stderr="ERROR: manifest unknown: manifest unknown"),
            None,
        ),
    ],
    ids=[
        "debian-flat-json",
        "alpine-multi-arch-with-attestation",
        "exact-tag-not-found",
        "manifest-unknown",
    ],
)
def test_inspect_published_release_parses_images_and_missing_tags(
    image_ref, result, expected
):
    with patch.object(
        docker_registry.subprocess, "run", return_value=result
    ) as run_mock:
        assert inspect_published_release(image_ref) == expected

    run_mock.assert_called_once_with(
        [
            "docker",
            "buildx",
            "imagetools",
            "inspect",
            image_ref,
            "--format",
            "{{json .Image}}",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=docker_registry.INSPECT_TIMEOUT_SECONDS,
    )


def test_inspect_published_release_retries_503_then_succeeds():
    calls = [
        _completed(1, stderr="ERROR: 503 Service Unavailable"),
        _completed(0, stdout=_debian_image_json("15.1.0", 1)),
    ]
    with patch.object(
        docker_registry.subprocess, "run", side_effect=calls
    ) as run_mock, patch.object(docker_registry.time, "sleep") as sleep_mock:
        assert inspect_published_release("citusdata/citus:15.1.0") == ("15.1.0", 1)
    assert run_mock.call_count == 2
    assert sleep_mock.call_count == 1


@pytest.mark.parametrize(
    "result,expected_exc,match,expected_attempts",
    [
        (
            _completed(1, stderr="ERROR: 503 Service Unavailable"),
            RuntimeError,
            "503",
            3,
        ),
        (
            _completed(1, stderr='ERROR: builder "foo" not found'),
            RuntimeError,
            'builder "foo" not found',
            3,
        ),
        (
            _completed(1, stderr="credentials not found in native keychain"),
            RuntimeError,
            "credentials not found",
            3,
        ),
        (
            _completed(1, stderr="ERROR: docker.io/citusdata/citus:other: not found"),
            RuntimeError,
            "other: not found",
            3,
        ),
        (
            _completed(
                1,
                stderr="ERROR: toomanyrequests: You have reached your pull rate limit (429)",
            ),
            RuntimeError,
            "Failed to inspect",
            1,
        ),
        (
            _completed(1, stderr="ERROR: failed to authorize: 401 Unauthorized"),
            RuntimeError,
            "Failed to inspect",
            1,
        ),
        (
            _completed(1, stderr="ERROR: requested access to the resource is denied"),
            RuntimeError,
            "Failed to inspect",
            1,
        ),
        (
            _completed(1, stderr="ERROR: 403 Forbidden"),
            RuntimeError,
            "Failed to inspect",
            1,
        ),
        (
            _completed(
                1,
                stderr="ERROR: unauthorized: docker.io/citusdata/citus:15.1.0: not found",
            ),
            RuntimeError,
            "Failed to inspect",
            1,
        ),
        (
            _completed(0, stdout="{not json"),
            ValueError,
            "Invalid JSON",
            1,
        ),
        (
            _completed(0, stdout=json.dumps({"config": {"Env": []}})),
            ValueError,
            "Could not parse Citus release",
            1,
        ),
    ],
    ids=[
        "persistent-503",
        "non-tag-builder-not-found",
        "non-tag-keychain-not-found",
        "different-tag-not-found",
        "rate-limit-429",
        "unauthorized-401",
        "access-denied",
        "forbidden-403",
        "fatal-marker-with-not-found",
        "invalid-json",
        "missing-metadata",
    ],
)
def test_inspect_published_release_fails_closed_on_errors(
    result, expected_exc, match, expected_attempts
):
    with patch.object(
        docker_registry.subprocess, "run", return_value=result
    ) as run_mock, patch.object(docker_registry.time, "sleep"):
        with pytest.raises(expected_exc, match=match):
            inspect_published_release("citusdata/citus:15.1.0")
    assert run_mock.call_count == expected_attempts


def test_is_published_release_newer_orders_versions_and_revisions():
    assert is_published_release_newer(("15.1.1", 1), ("15.1.0", 2)) is True
    assert is_published_release_newer(("15.1.0", 2), ("15.1.0", 1)) is True
    assert is_published_release_newer(("15.1.0", 2), ("15.1.0", 2)) is False
    assert is_published_release_newer(("15.1.0", 1), ("15.1.0", 2)) is False
    assert is_published_release_newer(("15.1.0", None), ("15.1.0", None)) is False
    assert is_published_release_newer(("15.1.1", None), ("15.1.0", None)) is True

    with pytest.raises(ValueError, match="Cannot compare"):
        is_published_release_newer(("15.1.0", 1), ("15.1.0", None))
