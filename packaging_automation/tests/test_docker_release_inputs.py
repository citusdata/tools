import os
from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

from .. import update_docker
from ..update_docker import main, update_all_docker_files, update_changelog


@pytest.mark.parametrize("revision", [1, 2])
def test_duplicate_changelog_update_leaves_file_unchanged(tmp_path, revision):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("")
    update_changelog("15.0.0", str(tmp_path), revision)
    original = changelog.read_bytes()
    with pytest.raises(ValueError, match="Already using version"):
        update_changelog("15.0.0", str(tmp_path), revision)
    assert changelog.read_bytes() == original


def test_new_package_revision_reuses_version_section_and_preserves_notes(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    original = (
        "### citus-docker v15.0.0.docker (December 01,2026) ###\n\n"
        "* Bump Citus version to 15.0.0\n"
        "* Preserve PostgreSQL release notes\n\n"
        "### citus-docker v14.4.1.docker (December 01,2026) ###\n\n"
        "* Older release\n"
    )
    changelog.write_text(original)
    update_changelog("15.0.0", str(tmp_path), 2)
    updated = changelog.read_text()
    assert updated.count("### citus-docker v15.0.0.docker (") == 1
    assert updated == original.replace(
        "\n\n", "\n\n* Use Citus 15.0.0 package revision 2\n", 1
    )
    with pytest.raises(ValueError, match="Already using version"):
        update_changelog("15.0.0", str(tmp_path), 2)
    assert changelog.read_text() == updated


def test_new_product_prepends_section_without_matching_version_prefix(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    original = "### citus-docker v15.0.0.docker (December 01,2026) ###\n\n* Notes\n"
    changelog.write_text(original)
    update_changelog("15.0.0_beta1", str(tmp_path))
    assert changelog.read_text().startswith("### citus-docker v15.0.0_beta1.docker (")
    assert changelog.read_text().endswith(original)


@pytest.mark.parametrize(
    "default_major,postgres_19_version,revision",
    [
        (17, "19.0", 1),
        (18, "19beta3", 2),
        (19, "19.0", 2),
        (19, "19beta3", 2),
        (19, "19rc1", 2),
    ],
)
def test_docker_release_preserves_default_and_package_revision(
    tmp_path, default_major, postgres_19_version, revision
):
    default_version = {17: "17.12", 18: "18.7", 19: postgres_19_version}[default_major]
    (tmp_path / "Dockerfile").write_text(f"FROM postgres:{default_version}\n")
    (tmp_path / "pkgvars").write_text(
        "postgres_17_version=17.12\npostgres_18_version=18.7\n"
        f"postgres_19_version={postgres_19_version}\n"
    )
    (tmp_path / "CHANGELOG.md").write_text("")
    (tmp_path / "alpine").mkdir()

    update_all_docker_files("15.0.0", str(tmp_path), revision)

    assert f"FROM postgres:{default_version}\n" in (tmp_path / "Dockerfile").read_text()
    assert (
        f"FROM postgres:{postgres_19_version}\n"
        in (tmp_path / "postgres-19/Dockerfile").read_text()
    )
    for path in ["Dockerfile", *(f"postgres-{pg}/Dockerfile" for pg in (17, 18, 19))]:
        assert (
            f"ENV CITUS_VERSION=${{VERSION}}.citus-{revision}\n"
            in (tmp_path / path).read_text()
        )
    alpine = (tmp_path / "alpine/Dockerfile").read_text()
    assert f"FROM postgres:{default_version}-alpine\n" in alpine
    assert "make install-all &&" in alpine
    changelog = (tmp_path / "CHANGELOG.md").read_text()
    if revision == 1:
        assert "* Bump Citus version to 15.0.0\n" in changelog
    else:
        assert f"* Use Citus 15.0.0 package revision {revision}\n" in changelog


@pytest.mark.parametrize("revision", [0, -1, "2", True, False])
def test_invalid_package_revision_fails_before_writing(tmp_path, revision):
    with pytest.raises(ValueError, match="positive integer"):
        update_all_docker_files("15.0.0", str(tmp_path), revision)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("default", ["16.0", "190beta3", "latest"])
def test_unconfigured_default_fails_before_writing(tmp_path, default):
    original = f"FROM postgres:{default}\n"
    (tmp_path / "Dockerfile").write_text(original)
    (tmp_path / "pkgvars").write_text(
        "postgres_17_version=17.12\npostgres_18_version=18.7\npostgres_19_version=19.0\n"
    )
    with pytest.raises(ValueError, match="configured PostgreSQL major"):
        update_all_docker_files("15.0.0", str(tmp_path))
    assert (tmp_path / "Dockerfile").read_text() == original
    assert not (tmp_path / "docker-compose.yml").exists()


@pytest.mark.parametrize("compiler", ["clang-21", "clang-22", "clang"])
def test_alpine_compiler_selection_uses_pgxs(tmp_path, compiler):
    pgxs = tmp_path / "src/makefiles"
    pgxs.mkdir(parents=True)
    (pgxs.parent / "Makefile.global").write_text(f"CLANG = {compiler}\n")
    pg_config = tmp_path / "pg_config"
    pg_config.write_text(f"#!/bin/sh\nprintf '%s\\n' '{pgxs}/pgxs.mk'\n")
    pg_config.chmod(0o755)
    template = (
        Path(__file__).parents[1] / "templates/docker/alpine/alpine.tmpl.dockerfile"
    ).read_text()
    selection = template.split("RUN ", 1)[1].split("    apk add", 1)[0]
    result = subprocess.run(
        ["sh", "-ec", selection + 'printf "%s" "$LLVM_MAJOR"'],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    if compiler == "clang":
        assert result.returncode != 0
    else:
        assert result.returncode == 0, result.stderr
        assert result.stdout == compiler.split("-")[1]


def test_templates_reproduce_docker_master_dockerfiles(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM postgres:18.7\n", encoding="utf-8")
    (tmp_path / "pkgvars").write_text(
        "postgres_19_version=19.0\n"
        "postgres_18_version=18.7\n"
        "postgres_17_version=17.12\n",
        encoding="utf-8",
    )
    (tmp_path / "CHANGELOG.md").write_text("", encoding="utf-8")
    (tmp_path / "alpine").mkdir()

    update_all_docker_files("15.0.0", str(tmp_path), package_revision=2)

    verify_dir = Path(__file__).parent / "files/verify"
    assert (tmp_path / "Dockerfile").read_text(encoding="utf-8") == (
        verify_dir / "expected_docker_master_15.0.0_latest.txt"
    ).read_text(encoding="utf-8")
    assert (tmp_path / "alpine/Dockerfile").read_text(encoding="utf-8") == (
        verify_dir / "expected_docker_master_15.0.0_alpine.txt"
    ).read_text(encoding="utf-8")
    pg17_expected = (
        verify_dir / "expected_docker_master_15.0.0_postgres_17.txt"
    ).read_text(encoding="utf-8")
    for pg_major, pg_version in (("17", "17.12"), ("18", "18.7"), ("19", "19.0")):
        expected = pg17_expected.replace(
            "FROM postgres:17.12", f"FROM postgres:{pg_version}"
        )
        assert (tmp_path / f"postgres-{pg_major}/Dockerfile").read_text(
            encoding="utf-8"
        ) == expected


def _git(repo_dir: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo_dir, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _create_docker_checkout(tmp_path: Path, pkgvars_text: str, default_from: str):
    repo_dir = tmp_path / "docker"
    repo_dir.mkdir()
    (repo_dir / "Dockerfile").write_text(
        f"FROM postgres:{default_from}\n"
        "ARG VERSION=15.0.0\n"
        "ENV CITUS_VERSION=${VERSION}.citus-2\n",
        encoding="utf-8",
    )
    (repo_dir / "pkgvars").write_text(pkgvars_text, encoding="utf-8")
    (repo_dir / "CHANGELOG.md").write_text(
        "### citus-docker v15.0.0.docker (December 09, 2026) ###\n\n"
        "* Bump Citus version to 15.0.0 with binary package revision 2\n",
        encoding="utf-8",
    )
    (repo_dir / "alpine").mkdir()

    _git(repo_dir, "init", "-b", "master")
    _git(repo_dir, "config", "user.name", "Test User")
    _git(repo_dir, "config", "user.email", "test@example.com")
    _git(repo_dir, "add", ".")
    _git(repo_dir, "commit", "-m", "initial")
    return repo_dir


def test_updates_docker_files_in_place_without_git_or_token(tmp_path):
    repo_dir = _create_docker_checkout(
        tmp_path,
        "postgres_17_version=17.12\n"
        "postgres_18_version=18.7\n"
        "postgres_19_version=19.0\n",
        "18.7",
    )
    initial_head = _git(repo_dir, "rev-parse", "HEAD")
    cwd_before = os.getcwd()

    with patch.object(update_docker, "verify_apt_packages_published"):
        main(
            [
                "--source_tag",
                "v15.1.0",
                "--package-revision",
                "2",
                "--exec_path",
                str(repo_dir),
            ]
        )

    assert os.getcwd() == cwd_before
    assert _git(repo_dir, "rev-parse", "--abbrev-ref", "HEAD") == "master"
    assert _git(repo_dir, "rev-parse", "HEAD") == initial_head
    assert "ARG VERSION=15.1.0\n" in (repo_dir / "Dockerfile").read_text(
        encoding="utf-8"
    )
    assert "ENV CITUS_VERSION=${VERSION}.citus-2\n" in (
        repo_dir / "postgres-18/Dockerfile"
    ).read_text(encoding="utf-8")
    assert 'image: "citusdata/citus:15.1.0"' in (
        repo_dir / "docker-compose.yml"
    ).read_text(encoding="utf-8")


def test_dynamic_pkgvars_generates_only_configured_postgres_majors(tmp_path):
    repo_dir = _create_docker_checkout(
        tmp_path,
        "postgres_18_version=18.7\npostgres_20_version=20.0\n",
        "18.7",
    )

    main(
        [
            "--prj_ver",
            "15.1.0",
            "--exec_path",
            str(repo_dir),
        ]
    )

    assert (repo_dir / "postgres-18/Dockerfile").exists()
    assert (repo_dir / "postgres-20/Dockerfile").exists()
    assert not (repo_dir / "postgres-17/Dockerfile").exists()
    assert "FROM postgres:18.7\n" in (repo_dir / "Dockerfile").read_text(
        encoding="utf-8"
    )
    assert "FROM postgres:18.7-alpine\n" in (repo_dir / "alpine/Dockerfile").read_text(
        encoding="utf-8"
    )


def _snapshot_docker_tree(repo_dir: Path):
    tracked = [
        "Dockerfile",
        "docker-compose.yml",
        "alpine/Dockerfile",
        "postgres-17/Dockerfile",
        "postgres-18/Dockerfile",
        "postgres-19/Dockerfile",
        "CHANGELOG.md",
    ]
    return {rel: (repo_dir / rel).read_text(encoding="utf-8") for rel in tracked}


def _create_rendered_docker_dir(
    tmp_path: Path, version: str = "15.0.0", revision: int = 2
) -> Path:
    repo_dir = tmp_path / "docker"
    repo_dir.mkdir()
    (repo_dir / "Dockerfile").write_text("FROM postgres:18.7\n", encoding="utf-8")
    (repo_dir / "pkgvars").write_text(
        "postgres_17_version=17.12\n"
        "postgres_18_version=18.7\n"
        "postgres_19_version=19.0\n",
        encoding="utf-8",
    )
    (repo_dir / "CHANGELOG.md").write_text("", encoding="utf-8")
    (repo_dir / "alpine").mkdir()
    main(
        [
            "--prj_ver",
            version,
            "--package-revision",
            str(revision),
            "--exec_path",
            str(repo_dir),
        ]
    )
    return repo_dir


@pytest.mark.parametrize(("version", "revision"), [("15.0.0", 2), ("15.0.0-rc.1", 1)])
def test_render_only_changes_nothing_on_up_to_date_tree(tmp_path, version, revision):
    repo_dir = _create_rendered_docker_dir(tmp_path, version=version, revision=revision)
    before = _snapshot_docker_tree(repo_dir)

    with patch.object(update_docker, "verify_apt_packages_published") as apt_check:
        main(["--exec_path", str(repo_dir), "--render_only"])

    apt_check.assert_not_called()
    assert _snapshot_docker_tree(repo_dir) == before


def test_render_only_updates_only_changed_postgres_dockerfile(tmp_path):
    repo_dir = _create_rendered_docker_dir(tmp_path)
    before = _snapshot_docker_tree(repo_dir)
    (repo_dir / "pkgvars").write_text(
        "postgres_17_version=17.13\n"
        "postgres_18_version=18.7\n"
        "postgres_19_version=19.0\n",
        encoding="utf-8",
    )

    with patch.object(update_docker, "verify_apt_packages_published") as apt_check:
        main(["--exec_path", str(repo_dir), "--render_only"])

    apt_check.assert_not_called()
    after = _snapshot_docker_tree(repo_dir)
    changed = [path for path in before if after[path] != before[path]]
    assert changed == ["postgres-17/Dockerfile"]
    assert "FROM postgres:17.13\n" in after["postgres-17/Dockerfile"]
    assert "ARG VERSION=15.0.0\n" in after["postgres-17/Dockerfile"]
    assert "ENV CITUS_VERSION=${VERSION}.citus-2\n" in after["postgres-17/Dockerfile"]
