import importlib.util
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "test-images" / "scripts"


@pytest.fixture
def apt_installer(tmp_path):
    commands = {
        "apt-get": (
            'echo "$*" >> "$CALLS"; printf "%s\\n" "${APT_WARNING:-}"; '
            'exit "${APT_STATUS:-0}"'
        ),
        "apt-cache": 'printf "%s\\n" "$VERSIONS"; exit "${CACHE_STATUS:-0}"',
        "dpkg-query": 'printf "%s" "$INSTALLED"',
    }
    for name, body in commands.items():
        path = tmp_path / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
    calls = tmp_path / "calls"

    def install(versions, installed, revision="latest", **env):
        result = subprocess.run(
            [
                "bash",
                str(SCRIPTS / "install_citus_package.sh"),
                "apt",
                "postgresql-18-citus-15.0",
                "15.0.0",
                revision,
                "postgresql-18-hll=2.21.citus-1",
            ],
            env={
                **os.environ,
                "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
                "CALLS": str(calls),
                "VERSIONS": "\n".join(
                    "postgresql-18-citus-15.0 | " + v + " | repo" for v in versions
                ),
                "INSTALLED": installed,
                **env,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        return result, calls.read_text()

    return install


@pytest.mark.parametrize("latest", ["2", "10"])
def test_apt_latest_is_product_bound_and_natively_ordered(apt_installer, latest):
    version = "15.0.0.citus-" + latest
    result, calls = apt_installer(
        [
            "15.0.1.citus-99",
            version,
            "15.0.0.citus-1",
            "15.0.0.citus-2",
            "15.0.0.citus-999~beta",
        ],
        version,
    )
    assert result.returncode == 0, result.stderr
    assert "postgresql-18-citus-15.0=" + version in calls
    assert "postgresql-18-hll=2.21.citus-1" in calls
    assert "Resolved Citus package:" in result.stdout
    assert "Installed Citus package:" in result.stdout


def test_apt_explicit_revision_keeps_old_exact_pin(apt_installer):
    result, calls = apt_installer(["15.0.0.citus-2"], "15.0.0.citus-1", revision="1")
    assert result.returncode == 0, result.stderr
    assert "postgresql-18-citus-15.0=15.0.0.citus-1" in calls


@pytest.mark.parametrize(
    "versions,env",
    [
        (["15.0.1.citus-1"], {}),
        ([], {}),
        (["15.0.0.citus-2"], {"CACHE_STATUS": "1"}),
        (["15.0.0.citus-2"], {"APT_STATUS": "100"}),
        (
            ["15.0.0.citus-2"],
            {"APT_WARNING": "W: Failed to fetch repo; old indexes retained"},
        ),
    ],
)
def test_apt_missing_candidate_or_metadata_error_fails(apt_installer, versions, env):
    result, calls = apt_installer(versions, "15.0.0.citus-2", **env)
    assert result.returncode != 0
    assert "install" not in calls


def test_apt_installed_version_must_match_resolution(apt_installer):
    result, _ = apt_installer(["15.0.0.citus-2"], "15.0.0.citus-1")
    assert result.returncode != 0
    assert "Installed package mismatch" in result.stderr


@pytest.mark.parametrize("installed,success", [("1", True), ("2", False)])
def test_rpm_explicit_revision_and_installed_assertion(tmp_path, installed, success):
    calls = tmp_path / "calls"
    commands = {
        "yum": 'echo "$*" > "$CALLS"',
        "rpm": (
            'if [ "$1" = --eval ]; then echo x86_64; '
            'else printf "%s" "$INSTALLED"; fi'
        ),
    }
    for name, body in commands.items():
        path = tmp_path / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
    result = subprocess.run(
        [
            "bash",
            str(SCRIPTS / "install_citus_package.sh"),
            "rpm",
            "citus150_18",
            "15.0.0",
            "1",
            "el9",
            "hll_18-2.21.citus-1.el9",
        ],
        env={
            **os.environ,
            "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
            "CALLS": str(calls),
            "INSTALLED": "0:15.0.0.citus-" + installed + ".el9.x86_64",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) is success, result.stderr
    assert (
        calls.read_text()
        == "install -y citus150_18-0:15.0.0.citus-1.el9.x86_64 hll_18-2.21.citus-1.el9\n"
    )


@pytest.fixture
def rpm_resolver(monkeypatch):
    native_rpm = Mock()
    native_rpm.expandMacro.return_value = "x86_64"
    native_rpm.labelCompare.side_effect = lambda a, b: (
        int(a[2].split(".")[0]) - int(b[2].split(".")[0])
    )
    monkeypatch.setitem(sys.modules, "rpm", native_rpm)
    native_manager = Mock()
    repository = SimpleNamespace(
        id="citusdata_community",
        skip_if_unavailable=True,
        metadata_expire=-1,
        repo_gpgcheck=False,
        gpgcheck=True,
        disable=Mock(),
        _set_key_import=Mock(),
    )
    packages = []
    monkeypatch.setitem(sys.modules, "dnf", native_manager)
    base = native_manager.Base.return_value
    base.repos.iter_enabled.return_value = [repository]
    base.sack.query().available().filter.return_value = packages
    spec = importlib.util.spec_from_file_location(
        "resolve_citus_rpm", SCRIPTS / "resolve_citus_rpm.py"
    )
    resolver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(resolver)
    return resolver, packages, repository, base, native_rpm


def rpm_package(release, **overrides):
    return SimpleNamespace(
        **{
            "name": "citus150_18",
            "epoch": "0",
            "version": "15.0.0.citus",
            "release": release,
            "arch": "x86_64",
            **overrides,
        }
    )


@pytest.mark.parametrize("latest", ["2", "10"])
def test_rpm_latest_preserves_product_os_arch_and_pg(rpm_resolver, latest):
    resolver, packages, repository, _, native_rpm = rpm_resolver
    packages.extend(
        [
            rpm_package("2.el9"),
            rpm_package("1.el9"),
            rpm_package(latest + ".el9"),
            rpm_package("99.el9", version="15.0.1.citus"),
            rpm_package("99.el8"),
            rpm_package("99.el9", arch="aarch64"),
            rpm_package("99.el9", name="citus150_17"),
        ]
    )
    assert (
        resolver.resolve_package("citus150_18", "15.0.0", "el9")
        == "0:15.0.0.citus-" + latest + ".el9.x86_64"
    )
    assert native_rpm.labelCompare.called
    assert repository.skip_if_unavailable is False
    assert repository.metadata_expire == 0


@pytest.mark.parametrize("adjacent_product", [False, True])
def test_rpm_missing_product_fails(rpm_resolver, adjacent_product):
    resolver, packages, _, _, _ = rpm_resolver
    if adjacent_product:
        packages.append(rpm_package("2.el9", version="15.0.1.citus"))
    with pytest.raises(SystemExit, match="No published package matches"):
        resolver.resolve_package("citus150_18", "15.0.0", "el9")


def test_rpm_metadata_failure_propagates(rpm_resolver):
    resolver, _, _, base, _ = rpm_resolver
    base.fill_sack.side_effect = RuntimeError("metadata download failed")
    with pytest.raises(RuntimeError, match="metadata download failed"):
        resolver.resolve_package("citus150_18", "15.0.0", "el9")


@pytest.mark.parametrize(
    "unrelated", ["baseos", "pgdg-common", "citusdata_community-source"]
)
def test_rpm_authenticates_only_citus_metadata_before_loading(rpm_resolver, unrelated):
    resolver, packages, repository, base, _ = rpm_resolver
    upstream = SimpleNamespace(
        id=unrelated, repo_gpgcheck=False, gpgcheck=True, disable=Mock()
    )
    base.repos.iter_enabled.return_value = [repository, upstream]

    def load_signed_metadata(**_kwargs):
        assert repository.repo_gpgcheck is True
        assert repository.gpgcheck is True
        assert upstream.repo_gpgcheck is False
        assert upstream.gpgcheck is True
        upstream.disable.assert_called_once_with()
        repository.disable.assert_not_called()
        # pylint: disable-next=protected-access
        repository._set_key_import.assert_called_once()

    base.fill_sack.side_effect = load_signed_metadata
    packages.append(rpm_package("1.el9"))
    assert (
        resolver.resolve_package("citus150_18", "15.0.0", "el9")
        == "0:15.0.0.citus-1.el9.x86_64"
    )
    base.sack.query().available().filter.assert_called_once_with(
        name="citus150_18", reponame="citusdata_community"
    )


def test_rpm_requires_enabled_citus_repository(rpm_resolver):
    resolver, _, repository, base, _ = rpm_resolver
    repository.id = "upstream"
    with pytest.raises(SystemExit, match="Enabled signed Citus repository required"):
        resolver.resolve_package("citus150_18", "15.0.0", "el9")
    base.fill_sack.assert_not_called()


@pytest.mark.parametrize(
    "fingerprint,accepted",
    [
        ("E6FFC1A8E2561FC004D1847F56F4FA441530DF18", True),
        ("0000000000000000000000000000000000000000", False),
    ],
)
def test_rpm_metadata_key_import_is_pinned(rpm_resolver, fingerprint, accepted):
    resolver, _, _, _, _ = rpm_resolver
    assert (
        # pylint: disable-next=protected-access
        resolver.CitusMetadataKeyImport()._confirm(
            "keyid", "userid", fingerprint, "url", 0
        )
        is accepted
    )


def test_rpm_uses_distribution_repository_variables(rpm_resolver):
    resolver, packages, _, base, _ = rpm_resolver
    variables = {}
    base.conf.substitutions.update_from_etc.side_effect = (
        lambda *args, **kwargs: variables.update(
            {"ociregion": "", "ocidomain": "oracle.com"}
        )
    )

    def read_repositories():
        return f"https://yum{variables['ociregion']}.{variables['ocidomain']}/repo"

    base.read_all_repos.side_effect = read_repositories
    packages.append(rpm_package("1.el9"))
    assert (
        resolver.resolve_package("citus150_18", "15.0.0", "el9")
        == "0:15.0.0.citus-1.el9.x86_64"
    )
