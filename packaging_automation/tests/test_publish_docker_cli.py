from pathlib import Path
import subprocess
from unittest.mock import call, patch

import pytest

from .. import publish_docker
from ..publish_docker import find_versioned_tag_drift, main


def _git(repo_dir: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _dockerfile_content(
    version: str, package_revision: int = 1, pg_version: str = "18.7"
) -> str:
    return (
        f"FROM postgres:{pg_version}\n"
        f"ARG VERSION={version}\n"
        f"ENV CITUS_VERSION=${{VERSION}}.citus-{package_revision}\n"
    )


def _alpine_dockerfile_content(version: str, pg_version: str = "18.7") -> str:
    return (
        f"FROM postgres:{pg_version}-alpine\n"
        f"ARG VERSION={version}\n"
        'LABEL org.label-schema.version="${VERSION}-alpine"\n'
    )


def _write_all_dockerfiles(
    repo_dir: Path,
    version: str,
    package_revision: int = 1,
    pg_minor: str = "7",
) -> None:
    (repo_dir / "Dockerfile").write_text(
        _dockerfile_content(version, package_revision, f"18.{pg_minor}"),
        encoding="utf-8",
    )
    (repo_dir / "alpine").mkdir(exist_ok=True)
    (repo_dir / "alpine" / "Dockerfile").write_text(
        _alpine_dockerfile_content(version, f"18.{pg_minor}"), encoding="utf-8"
    )
    for pg_major in ("17", "18", "19"):
        variant_dir = repo_dir / f"postgres-{pg_major}"
        variant_dir.mkdir(exist_ok=True)
        (variant_dir / "Dockerfile").write_text(
            _dockerfile_content(version, package_revision, f"{pg_major}.{pg_minor}"),
            encoding="utf-8",
        )


def _create_docker_repo_with_history(tmp_path: Path) -> Path:
    """Create a bare origin and clone with a 2-commit master and a side branch.

    Commit 1 (tagged v15.1.0): Citus 15.1.0, package revision 2.
    Commit 2 (master tip):     Citus 15.1.0, package revision 3.
    Side branch (v15.1.1):     Citus 15.1.1, package revision 1 (not on master).
    """
    origin_dir = tmp_path / "origin.git"
    seed_dir = tmp_path / "seed"
    checkout_dir = tmp_path / "checkout"

    _git(tmp_path, "init", "--bare", "-b", "master", str(origin_dir))
    seed_dir.mkdir()
    _git(seed_dir, "init", "-b", "master")
    _git(seed_dir, "config", "user.name", "Test User")
    _git(seed_dir, "config", "user.email", "test@example.com")
    _write_all_dockerfiles(seed_dir, "15.1.0", 2)
    _git(seed_dir, "add", ".")
    _git(seed_dir, "commit", "-m", "release 15.1.0-2")
    _git(seed_dir, "tag", "v15.1.0")
    _git(seed_dir, "remote", "add", "origin", str(origin_dir))
    _git(seed_dir, "push", "origin", "master", "--tags")

    _write_all_dockerfiles(seed_dir, "15.1.0", 3)
    _git(seed_dir, "add", ".")
    _git(seed_dir, "commit", "-m", "bump 15.1.0 to package revision 3")
    _git(seed_dir, "push", "origin", "master")

    _git(seed_dir, "checkout", "-b", "side-branch", "refs/tags/v15.1.0")
    _write_all_dockerfiles(seed_dir, "15.1.1", 1)
    _git(seed_dir, "add", ".")
    _git(seed_dir, "commit", "-m", "side commit")
    _git(seed_dir, "tag", "v15.1.1")
    _git(seed_dir, "push", "origin", "side-branch", "--tags")

    _git(tmp_path, "clone", str(origin_dir), str(checkout_dir))
    return checkout_dir


def _simulate_stale_rerun_checkout(
    checkout_dir: Path, ref: str, keep_master_branch: bool
) -> None:
    """Reset checkout and local origin/master to an older commit, like actions/checkout."""
    target_sha = _git(checkout_dir, "rev-parse", f"{ref}^{{commit}}")
    if keep_master_branch:
        _git(checkout_dir, "checkout", "-B", "master", target_sha)
    else:
        _git(checkout_dir, "checkout", "--detach", target_sha)
        _git(checkout_dir, "branch", "-D", "master")
    _git(checkout_dir, "update-ref", "refs/remotes/origin/master", target_sha)


@pytest.mark.parametrize(
    "dockerfile_revision,default_debian_revision,overrides,expected_drift",
    [
        # Dockerfiles bumped to PG 18.7 while Docker Hub holds 15.1.0 citus-2 (no PG minor check).
        (2, 2, {}, False),
        # Repackage bumped master to citus-2 while Docker Hub still holds citus-1.
        (2, 1, {}, True),
        # Rollback from 15.1.1 to 15.1.0: exact 15.1.0 matches, 15 and 15.1 still hold 15.1.1.
        (
            1,
            1,
            {
                "citusdata/citus:15": ("15.1.1", 1),
                "citusdata/citus:15.1": ("15.1.1", 1),
            },
            True,
        ),
        # Missing alpine tag on Docker Hub.
        (1, 1, {"citusdata/citus:15.1.0-alpine": None}, True),
    ],
    ids=[
        "all-match-despite-pg-minor-bump",
        "lost-repackage",
        "rollback-only-major-and-minor-differ",
        "missing-alpine-tag",
    ],
)
def test_find_versioned_tag_drift_scenarios(
    tmp_path, dockerfile_revision, default_debian_revision, overrides, expected_drift
):
    _write_all_dockerfiles(
        tmp_path, "15.1.0", package_revision=dockerfile_revision, pg_minor="7"
    )

    def fake_inspect(image_ref: str):
        if image_ref in overrides:
            return overrides[image_ref]
        if image_ref.endswith("-alpine"):
            return ("15.1.0", None)
        return ("15.1.0", default_debian_revision)

    with patch.object(
        publish_docker, "inspect_published_release", side_effect=fake_inspect
    ):
        assert find_versioned_tag_drift(tmp_path, "v15.1.0") is expected_drift


def test_find_versioned_tag_drift_fails_closed_on_errors_and_mismatches(tmp_path):
    _write_all_dockerfiles(tmp_path, "15.1.0", package_revision=1)
    with patch.object(
        publish_docker,
        "inspect_published_release",
        side_effect=RuntimeError("Failed to inspect published image"),
    ):
        with pytest.raises(RuntimeError, match="Failed to inspect"):
            find_versioned_tag_drift(tmp_path, "v15.1.0")

    with patch.object(publish_docker, "inspect_published_release") as inspect_mock:
        with pytest.raises(ValueError, match="stable release tag"):
            find_versioned_tag_drift(tmp_path, "v15.1.0_beta1")
    inspect_mock.assert_not_called()

    (tmp_path / "postgres-18" / "Dockerfile").write_text(
        _dockerfile_content("15.0.0", 1, "18.7"), encoding="utf-8"
    )
    with patch.object(publish_docker, "inspect_published_release") as inspect_mock:
        with pytest.raises(ValueError, match="postgres-18/Dockerfile.*15.0.0.*v15.1.0"):
            find_versioned_tag_drift(tmp_path, "v15.1.0")
    inspect_mock.assert_not_called()


@pytest.mark.parametrize(
    "argv",
    [
        [
            "--pipeline_trigger_type",
            "push",
            "--github_ref",
            "refs/heads/master",
            "--image_type",
            "latest",
        ],
        [
            "--pipeline_trigger_type",
            "schedule",
            "--github_ref",
            "refs/heads/master",
            "--image_type",
            "latest",
        ],
        [
            "--pipeline_trigger_type",
            "schedule",
            "--github_ref",
            "refs/heads/master",
            "--image_type",
            "nightly",
        ],
        [
            "--pipeline_trigger_type",
            "workflow_dispatch",
            "--github_ref",
            "refs/heads/master",
            "--manual_trigger_type",
            "main",
            "--image_type",
            "latest",
        ],
        [
            "--pipeline_trigger_type",
            "workflow_dispatch",
            "--github_ref",
            "refs/heads/master",
            "--manual_trigger_type",
            "nightly",
        ],
    ],
    ids=[
        "branch-push",
        "schedule-latest",
        "schedule-nightly",
        "manual-main",
        "manual-nightly",
    ],
)
def test_stale_branch_reruns_skip_without_building(tmp_path, monkeypatch, capsys, argv):
    checkout_dir = _create_docker_repo_with_history(tmp_path)
    _simulate_stale_rerun_checkout(
        checkout_dir, "refs/tags/v15.1.0", keep_master_branch=True
    )
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        main(argv)

    build_mock.assert_not_called()
    assert "not the live origin/master tip" in capsys.readouterr().out


def test_branch_push_at_master_tip_publishes(tmp_path, monkeypatch):
    checkout_dir = _create_docker_repo_with_history(tmp_path)
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock:
        main(
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/heads/master",
                "--image_type",
                "latest",
            ]
        )

    build_mock.assert_called_once_with(
        dockerfile="Dockerfile",
        platforms="linux/amd64",
        image_tags=["citusdata/citus:latest"],
        will_image_be_published=True,
    )


def test_stale_workflow_call_rerun_skips_without_building(
    tmp_path, monkeypatch, capsys
):
    checkout_dir = _create_docker_repo_with_history(tmp_path)
    _simulate_stale_rerun_checkout(
        checkout_dir, "refs/tags/v15.1.0", keep_master_branch=False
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
                "postgres_18",
            ]
        )

    build_mock.assert_not_called()
    assert "skipping workflow_call publish" in capsys.readouterr().out


def test_workflow_call_at_master_tip_publishes_all_versioned_tags(
    tmp_path, monkeypatch
):
    checkout_dir = _create_docker_repo_with_history(tmp_path)
    _git(checkout_dir, "checkout", "--detach", "refs/remotes/origin/master")
    _git(checkout_dir, "branch", "-D", "master")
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


@pytest.mark.parametrize(
    "mismatched_path,argv,match",
    [
        (
            "Dockerfile",
            [
                "--pipeline_trigger_type",
                "workflow_call",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--image_type",
                "latest",
            ],
            "Dockerfile.*ARG VERSION=15.0.0.*v15.1.0",
        ),
        (
            "Dockerfile",
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--is_test",
            ],
            "Dockerfile.*ARG VERSION=15.0.0.*v15.1.0",
        ),
        (
            "Dockerfile",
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
            ],
            "Dockerfile.*ARG VERSION=15.0.0.*v15.1.0",
        ),
        (
            "postgres-18/Dockerfile",
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--image_type",
                "postgres_18",
            ],
            "postgres-18/Dockerfile.*15.0.0.*v15.1.0",
        ),
    ],
    ids=[
        "root-dockerfile-workflow-call",
        "root-dockerfile-tag-push",
        "root-dockerfile-manual-tags",
        "variant-dockerfile-tag-push",
    ],
)
def test_tag_publish_refuses_mismatched_dockerfile_version(
    tmp_path, monkeypatch, mismatched_path, argv, match
):
    checkout_dir = _create_docker_repo_with_history(tmp_path)
    (checkout_dir / mismatched_path).write_text(
        _dockerfile_content("15.0.0", 2, "18.7"), encoding="utf-8"
    )
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock, patch.object(
        publish_docker, "inspect_published_release"
    ) as inspect_mock:
        with pytest.raises(ValueError, match=match):
            main(argv)

    build_mock.assert_not_called()
    inspect_mock.assert_not_called()


@pytest.mark.parametrize(
    "detach_tip,argv,expected_dockerfile,expected_tags",
    [
        (
            True,
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--image_type",
                "latest",
            ],
            "Dockerfile",
            [
                "citusdata/citus:15",
                "citusdata/citus:15.1",
                "citusdata/citus:15.1.0",
            ],
        ),
        (
            False,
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
                "alpine",
            ],
            "alpine/Dockerfile",
            [
                "citusdata/citus:15-alpine",
                "citusdata/citus:15.1-alpine",
                "citusdata/citus:15.1.0-alpine",
            ],
        ),
    ],
    ids=["tag-push-at-tip", "manual-tags-at-tip"],
)
def test_tip_tag_runs_publish_all_three_tags(
    tmp_path, monkeypatch, detach_tip, argv, expected_dockerfile, expected_tags
):
    checkout_dir = _create_docker_repo_with_history(tmp_path)
    if detach_tip:
        _git(checkout_dir, "checkout", "--detach", "refs/remotes/origin/master")
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock, patch.object(
        publish_docker, "inspect_published_release"
    ) as inspect_mock:
        main(argv)

    build_mock.assert_called_once_with(
        dockerfile=expected_dockerfile,
        platforms="linux/amd64",
        image_tags=expected_tags,
        will_image_be_published=True,
    )
    inspect_mock.assert_not_called()


@pytest.mark.parametrize(
    "keep_master_branch,argv,docker_hub,expected_builds",
    [
        (
            False,
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--image_type",
                "latest",
            ],
            {"citusdata/citus:15.1.0": ("15.1.0", 1)},
            [("Dockerfile", "citusdata/citus:15.1.0")],
        ),
        (
            True,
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
                "postgres_18",
            ],
            {"citusdata/citus:15.1.0-pg18": None},
            [("postgres-18/Dockerfile", "citusdata/citus:15.1.0-pg18")],
        ),
        (
            False,
            [
                "--pipeline_trigger_type",
                "workflow_dispatch",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--manual_trigger_type",
                "tags",
                "--tag_name",
                "v15.1.0",
                "--image_type",
                "latest",
            ],
            {"citusdata/citus:15.1.0": ("15.1.0", 1)},
            [("Dockerfile", "citusdata/citus:15.1.0")],
        ),
        (
            False,
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--image_type",
                "latest",
            ],
            {"citusdata/citus:15.1.0": ("15.1.0", 2)},
            [],
        ),
        (
            True,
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
                "alpine",
            ],
            {"citusdata/citus:15.1.0-alpine": ("15.1.0", None)},
            [],
        ),
        (
            False,
            ["--pipeline_trigger_type", "push", "--github_ref", "refs/tags/v15.1.0"],
            {
                "citusdata/citus:15.1.0": ("15.1.0", 2),
                "citusdata/citus:15.1.0-alpine": ("15.1.0", None),
                "citusdata/citus:15.1.0-pg17": ("15.1.0", 2),
                "citusdata/citus:15.1.0-pg18": None,
                "citusdata/citus:15.1.0-pg19": ("15.1.0", 2),
            },
            [("postgres-18/Dockerfile", "citusdata/citus:15.1.0-pg18")],
        ),
    ],
    ids=[
        "tag-push-older-revision",
        "manual-tags-missing-tag",
        "manual-tags-detached-tag-ref",
        "same-debian-release-is-skipped",
        "same-alpine-release-is-skipped",
        "only-the-missing-image-is-published",
    ],
)
def test_non_tip_tag_runs_publish_only_missing_or_older_exact_tags(
    tmp_path,
    monkeypatch,
    keep_master_branch,
    argv,
    docker_hub,
    expected_builds,
):
    checkout_dir = _create_docker_repo_with_history(tmp_path)
    _simulate_stale_rerun_checkout(
        checkout_dir, "refs/tags/v15.1.0", keep_master_branch=keep_master_branch
    )
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock, patch.object(
        publish_docker, "inspect_published_release", side_effect=docker_hub.__getitem__
    ) as inspect_mock:
        main(argv)

    assert inspect_mock.mock_calls == [call(image_ref) for image_ref in docker_hub]
    assert build_mock.mock_calls == [
        call(
            dockerfile=dockerfile,
            platforms="linux/amd64",
            image_tags=[exact_tag],
            will_image_be_published=True,
        )
        for dockerfile, exact_tag in expected_builds
    ]


@pytest.mark.parametrize(
    "keep_master_branch,argv,inspect_kwargs,expected_error",
    [
        (
            False,
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--image_type",
                "latest",
            ],
            {"return_value": ("15.1.0", 3)},
            (ValueError, "newer release.*15.1.0.*3"),
        ),
        (
            True,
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
                "postgres_18",
            ],
            {"return_value": ("15.1.0", 3)},
            (ValueError, "newer release.*15.1.0.*3"),
        ),
        (
            False,
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/tags/v15.1.0",
                "--image_type",
                "latest",
            ],
            {"side_effect": RuntimeError("Failed to inspect published image")},
            (RuntimeError, "Failed to inspect"),
        ),
        (
            True,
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
                "postgres_18",
            ],
            {"side_effect": RuntimeError("Failed to inspect published image")},
            (RuntimeError, "Failed to inspect"),
        ),
    ],
    ids=[
        "tag-push-newer-revision",
        "manual-tags-newer-revision",
        "tag-push-docker-hub-error",
        "manual-tags-docker-hub-error",
    ],
)
def test_non_tip_tag_runs_refuse_newer_revision_or_registry_error(
    tmp_path,
    monkeypatch,
    keep_master_branch,
    argv,
    inspect_kwargs,
    expected_error,
):
    expected_exc, match = expected_error
    checkout_dir = _create_docker_repo_with_history(tmp_path)
    _simulate_stale_rerun_checkout(
        checkout_dir, "refs/tags/v15.1.0", keep_master_branch=keep_master_branch
    )
    monkeypatch.chdir(checkout_dir)

    with patch.object(publish_docker, "run_buildx_build") as build_mock, patch.object(
        publish_docker, "inspect_published_release", **inspect_kwargs
    ):
        with pytest.raises(expected_exc, match=match):
            main(argv)

    build_mock.assert_not_called()


def test_is_test_and_pr_branches_make_no_network_calls(tmp_path, monkeypatch):
    checkout_dir = _create_docker_repo_with_history(tmp_path)
    monkeypatch.chdir(checkout_dir)

    cases = [
        (
            ("checkout", "side-branch"),
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/heads/side-branch",
                "--image_type",
                "latest",
            ],
        ),
        (
            ("checkout", "--detach", "refs/tags/v15.1.1"),
            [
                "--pipeline_trigger_type",
                "workflow_call",
                "--github_ref",
                "refs/tags/v15.1.1",
                "--image_type",
                "latest",
            ],
        ),
        (
            ("checkout", "master"),
            [
                "--pipeline_trigger_type",
                "push",
                "--github_ref",
                "refs/heads/master",
                "--image_type",
                "latest",
                "--is_test",
            ],
        ),
        (
            ("checkout", "master"),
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
            ],
        ),
        (
            ("checkout", "master"),
            [
                "--pipeline_trigger_type",
                "schedule",
                "--github_ref",
                "refs/heads/master",
                "--image_type",
                "latest",
                "--is_test",
            ],
        ),
    ]

    with patch.object(publish_docker, "run_buildx_build") as build_mock, patch.object(
        publish_docker,
        "resolve_remote_branch_head",
        side_effect=AssertionError("ls-remote must not run"),
    ), patch.object(
        publish_docker,
        "inspect_published_release",
        side_effect=AssertionError("Docker Hub inspect must not run"),
    ):
        for checkout_args, argv in cases:
            _git(checkout_dir, *checkout_args)
            main(argv)

    assert build_mock.call_count == len(cases)
    assert all(
        call.kwargs["will_image_be_published"] is False
        for call in build_mock.call_args_list
    )


def test_workflow_call_rejects_non_tag_ref(tmp_path, monkeypatch):
    checkout_dir = _create_docker_repo_with_history(tmp_path)
    monkeypatch.chdir(checkout_dir)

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


def test_tag_push_refuses_prerelease_tag(tmp_path, monkeypatch):
    _write_all_dockerfiles(tmp_path, "15.1.0_beta1", 1)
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
