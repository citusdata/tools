import pytest

from ..citus_package import (
    BuildType,
    InputOutputParameters,
    SigningCredentials,
    build_packages,
    decode_os_and_release,
    get_build_platform,
    get_docker_image_name,
    get_postgres_versions,
)


def _write_packaging_inputs(input_dir, postgres_versions):
    (input_dir / "pkgvars").write_text(
        "pkgname=citus\npkglatest=15.0.0.citus-2\n", encoding="utf8"
    )
    versions_yaml = ", ".join(str(v) for v in postgres_versions)
    (input_dir / "postgres-matrix.yml").write_text(
        f"version_matrix:\n  - '15.0':\n      postgres_versions: [{versions_yaml}]\n",
        encoding="utf8",
    )


def test_almalinux_10_build_platform():
    platform = get_build_platform(None, "almalinux,10")
    assert decode_os_and_release(platform) == ("almalinux", "10")
    assert get_docker_image_name(platform) == "almalinux-10"
    with pytest.raises(ValueError):
        decode_os_and_release("ol/10")


def test_almalinux_10_selects_only_pg19(tmp_path):
    _write_packaging_inputs(tmp_path, [17, 18, 19])
    assert get_postgres_versions("almalinux/10", str(tmp_path)) == (["19"], ["19"])
    assert get_postgres_versions("almalinux/9", str(tmp_path)) == (
        ["17", "18", "19"],
        ["17", "18", "19"],
    )


@pytest.mark.parametrize("build_type", [BuildType.release, BuildType.nightly])
def test_almalinux_10_rejects_matrix_without_pg19_before_signing(
    tmp_path, monkeypatch, build_type
):
    _write_packaging_inputs(tmp_path, [17, 18])

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("side effect should not run for an incompatible matrix")

    monkeypatch.setattr(
        "packaging_automation.citus_package.get_signing_credentials", fail_if_called
    )
    monkeypatch.setattr(
        "packaging_automation.citus_package.write_postgres_versions_into_file",
        fail_if_called,
    )
    monkeypatch.setattr(
        "packaging_automation.citus_package.build_package", fail_if_called
    )
    monkeypatch.setattr(
        "packaging_automation.citus_package.sign_packages", fail_if_called
    )

    with pytest.raises(ValueError, match="requires PostgreSQL 19"):
        build_packages(
            "unused",
            "almalinux/10",
            build_type,
            SigningCredentials("unused", "unused"),
            InputOutputParameters.build(str(tmp_path), str(tmp_path / "packages")),
        )

    assert not (tmp_path / "supported-postgres").exists()


def test_pgxn_builds_when_matrix_has_no_entry_for_the_citus_major(
    tmp_path, monkeypatch
):
    _write_packaging_inputs(tmp_path, [17, 18, 19])
    (tmp_path / "pkgvars").write_text(
        "pkgname=citus\npkglatest=16.0.0\n", encoding="utf8"
    )
    built_images = []
    monkeypatch.setattr(
        "packaging_automation.citus_package.build_package",
        lambda *args: built_images.append(args[2:4]),
    )
    monkeypatch.setattr(
        "packaging_automation.citus_package.sign_packages", lambda *_args: None
    )

    build_packages(
        "unused",
        "pgxn",
        BuildType.release,
        SigningCredentials("unused", "unused"),
        InputOutputParameters.build(str(tmp_path), str(tmp_path / "packages")),
    )

    assert built_images == [("pgxn", "all")]
