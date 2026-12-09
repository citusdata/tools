import os
from pathlib import Path
import subprocess

import pytest

from ..update_docker import update_all_docker_files


@pytest.mark.parametrize("default_major,revision", [(17, 1), (18, 2), (19, 2)])
def test_docker_release_preserves_default_and_package_revision(
    tmp_path, default_major, revision
):
    (tmp_path / "Dockerfile").write_text(f"FROM postgres:{default_major}.0\n")
    (tmp_path / "pkgvars").write_text(
        "postgres_17_version=17.12\npostgres_18_version=18.7\npostgres_19_version=19.0\n"
    )
    (tmp_path / "CHANGELOG.md").write_text("")
    (tmp_path / "alpine").mkdir()

    update_all_docker_files("15.0.0", str(tmp_path), revision)

    default_version = {17: "17.12", 18: "18.7", 19: "19.0"}[default_major]
    assert f"FROM postgres:{default_version}\n" in (tmp_path / "Dockerfile").read_text()
    for path in ["Dockerfile", *(f"postgres-{pg}/Dockerfile" for pg in (17, 18, 19))]:
        assert (
            f"ENV CITUS_VERSION ${{VERSION}}.citus-{revision}\n"
            in (tmp_path / path).read_text()
        )
    alpine = (tmp_path / "alpine/Dockerfile").read_text()
    assert f"FROM postgres:{default_version}-alpine\n" in alpine
    assert "make install-all &&" in alpine


@pytest.mark.parametrize("revision", [0, -1, "2"])
def test_invalid_package_revision_fails_before_writing(tmp_path, revision):
    with pytest.raises(ValueError, match="positive integer"):
        update_all_docker_files("15.0.0", str(tmp_path), revision)
    assert not list(tmp_path.iterdir())


def test_unconfigured_default_fails_before_writing(tmp_path):
    original = "FROM postgres:16.0\n"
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
        ["sh", "-ec", selection + 'printf "%s" "$llvm_major"'],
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
