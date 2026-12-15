import os
import re
import subprocess
from datetime import datetime
from shutil import copyfile

import pathlib2
import pytest

from ..common_tool_methods import (
    DEFAULT_UNICODE_ERROR_HANDLER,
    DEFAULT_ENCODING_FOR_FILE_HANDLING,
)
from ..update_package_properties import (
    PackagePropertiesParams,
    SupportedProject,
    debian_changelog_header,
    get_rpm_changelog,
    main,
    prepend_latest_changelog_into_debian_changelog,
    spec_file_name,
    update_rpm_spec,
    update_pkgvars,
    update_all_changes,
)
from .test_utils import are_strings_equal

TEST_BASE_PATH = pathlib2.Path(__file__).parent.absolute()
BASE_PATH = os.getenv("BASE_PATH", default=pathlib2.Path(__file__).parents[1])
GITHUB_TOKEN = os.getenv("GH_TOKEN")
PROJECT_VERSION = os.getenv("PROJECT_VERSION", default="10.2.4")
TAG_NAME = os.getenv("TAG_NAME", default="v10.2.4")
PROJECT_NAME = os.getenv("PROJECT_NAME", default="citus")
MICROSOFT_EMAIL = os.getenv("MICROSOFT_EMAIL", default="gindibay@microsoft.com")
NAME_SURNAME = os.getenv("NAME_SURNAME", default="Gurkan Indibay")
CHANGELOG_DATE_STR = os.getenv("CHANGELOG_DATE", "Tue, 01 Feb 2022 12:00:47 +0000")
CHANGELOG_DATE = datetime.strptime(CHANGELOG_DATE_STR, "%a, %d %b %Y %H:%M:%S %z")


def default_changelog_param_for_test(changelog_date):
    changelog_param = PackagePropertiesParams(
        project=SupportedProject.citus,
        project_version=PROJECT_VERSION,
        fancy=True,
        fancy_version_number=1,
        name_surname=NAME_SURNAME,
        microsoft_email=MICROSOFT_EMAIL,
        changelog_date=changelog_date,
    )
    return changelog_param


DEFAULT_CHANGELOG_PARAM_FOR_TEST = default_changelog_param_for_test(CHANGELOG_DATE)


def test_get_version_number():
    assert DEFAULT_CHANGELOG_PARAM_FOR_TEST.version_number == "10.2.4-1"


def test_get_version_number_with_project_name():
    assert (
        DEFAULT_CHANGELOG_PARAM_FOR_TEST.version_number_with_project_name
        == "10.2.4.citus-1"
    )


def test_get_debian_changelog_header():
    header = debian_changelog_header(SupportedProject.citus, "10.2.4", True, 2)
    assert header == "citus (10.2.4.citus-2) stable; urgency=low"


def test_prepend_latest_changelog_into_debian_changelog():
    refer_file_path = f"{TEST_BASE_PATH}/files/debian.changelog.refer"
    changelog_file_path = f"{TEST_BASE_PATH}/files/debian.changelog"
    copyfile(refer_file_path, changelog_file_path)

    changelog_param = default_changelog_param_for_test(CHANGELOG_DATE)

    try:
        prepend_latest_changelog_into_debian_changelog(
            changelog_param, changelog_file_path
        )
        verify_prepend_debian_changelog(changelog_file_path)
    finally:
        os.remove(changelog_file_path)


def verify_prepend_debian_changelog(changelog_file_path):
    with open(
        changelog_file_path,
        "r",
        encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
        errors=DEFAULT_UNICODE_ERROR_HANDLER,
    ) as reader:
        content = reader.read()
    with open(
        f"{TEST_BASE_PATH}/files/verify/debian_changelog_with_10.2.4.txt",
        "r",
        encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
        errors=DEFAULT_UNICODE_ERROR_HANDLER,
    ) as reader:
        expected_content = reader.read()
    assert content == expected_content


def test_rpm_changelog():
    changelog_param = default_changelog_param_for_test(CHANGELOG_DATE)
    changelog = get_rpm_changelog(changelog_param)
    with open(
        f"{TEST_BASE_PATH}/files/verify/rpm_latest_changelog_reference.txt",
        "r",
        encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
        errors=DEFAULT_UNICODE_ERROR_HANDLER,
    ) as reader:
        content = reader.read()
    assert content == changelog


def test_update_rpm_spec():
    project_name = "citus"
    spec_file = f"{TEST_BASE_PATH}/files/{spec_file_name(project_name)}"
    spec_file_copy = f"{os.getcwd()}/{spec_file_name(project_name)}_copy"
    spec_file_reference = f"{TEST_BASE_PATH}/files/citus_include_10_2_4.spec"
    templates_path = f"{BASE_PATH}/templates"
    copyfile(spec_file, spec_file_copy)
    try:
        changelog_param = default_changelog_param_for_test(CHANGELOG_DATE)
        update_rpm_spec(changelog_param, spec_file, templates_path)
        verify_rpm_spec(spec_file_reference, spec_file)
    finally:
        copyfile(spec_file_copy, spec_file)
        os.remove(spec_file_copy)


@pytest.mark.parametrize("project_version", ["15.0.0", "16.1.3"])
def test_generated_rpm_spec_preserves_downgrade_install_order(
    tmp_path, project_version
):
    spec_file = tmp_path / "citus.spec"
    copyfile(f"{TEST_BASE_PATH}/files/citus.spec", spec_file)
    params = default_changelog_param_for_test(CHANGELOG_DATE)
    params.project_version = project_version
    update_rpm_spec(params, str(spec_file), f"{BASE_PATH}/templates")

    content = spec_file.read_text()
    assert (
        "%make_install\n"
        "%{__make} -C src/backend/columnar install-downgrades DESTDIR=%{buildroot}\n"
        "%{__make} -C src/backend/distributed install-downgrades DESTDIR=%{buildroot}\n"
    ) in content


def test_update_rpm_spec_include_10_0_3():
    project_name = "citus"
    spec_file = f"{TEST_BASE_PATH}/files/citus_include_10_2_4.spec"
    spec_file_copy = f"{os.getcwd()}/{spec_file_name(project_name)}_copy"
    templates_path = f"{BASE_PATH}/templates"
    copyfile(spec_file, spec_file_copy)
    try:
        changelog_param = default_changelog_param_for_test(CHANGELOG_DATE)
        with pytest.raises(ValueError):
            update_rpm_spec(changelog_param, spec_file, templates_path)
    finally:
        copyfile(spec_file_copy, spec_file)
        os.remove(spec_file_copy)


def verify_rpm_spec(spec_file_reference, spec_file_for_test):
    with open(
        spec_file_for_test,
        "r",
        encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
        errors=DEFAULT_UNICODE_ERROR_HANDLER,
    ) as reader_test:
        with open(
            spec_file_reference,
            "r",
            encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
            errors=DEFAULT_UNICODE_ERROR_HANDLER,
        ) as reader_reference:
            test_str = reader_test.read()
            reference_str = reader_reference.read()
            are_strings_equal(reference_str, test_str)


def test_update_pkg_vars():
    templates_path = f"{BASE_PATH}/templates"
    pkgvars_path = f"{TEST_BASE_PATH}/files/pkgvars"
    pkgvars_copy_path = f"{pkgvars_path}_copy"
    copyfile(pkgvars_path, pkgvars_copy_path)

    try:
        update_pkgvars(
            DEFAULT_CHANGELOG_PARAM_FOR_TEST, templates_path, f"{TEST_BASE_PATH}/files/"
        )
        verify_pkgvars(pkgvars_path)
    finally:
        copyfile(pkgvars_copy_path, pkgvars_path)
        os.remove(pkgvars_copy_path)


def verify_pkgvars(pkgvars_path):
    with open(
        pkgvars_path,
        "r",
        encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
        errors=DEFAULT_UNICODE_ERROR_HANDLER,
    ) as reader:
        content = reader.read()
        index = content.find(f"pkglatest={PROJECT_VERSION}.{PROJECT_NAME}-1")
        assert index > -1


def test_update_all_changes():
    pkgvars_path = f"{TEST_BASE_PATH}/files/pkgvars"
    pkgvars_copy_path = f"{pkgvars_path}_copy"
    spec_file = f"{TEST_BASE_PATH}/files/{spec_file_name(PROJECT_NAME)}"
    spec_file_copy = f"{spec_file}_copy"
    spec_file_reference = f"{TEST_BASE_PATH}/files/{spec_file_name(PROJECT_NAME)}"

    changelog_file_path = f"{TEST_BASE_PATH}/files/debian/changelog"
    changelog_file_copy_path = f"{changelog_file_path}_copy"
    copyfile(changelog_file_path, changelog_file_copy_path)
    copyfile(pkgvars_path, pkgvars_copy_path)
    copyfile(spec_file, spec_file_copy)

    try:
        package_properties_param = PackagePropertiesParams(
            project=DEFAULT_CHANGELOG_PARAM_FOR_TEST.project,
            project_version=PROJECT_VERSION,
            fancy=True,
            fancy_version_number=1,
            name_surname=NAME_SURNAME,
            microsoft_email=MICROSOFT_EMAIL,
            changelog_date=CHANGELOG_DATE,
        )
        update_all_changes(package_properties_param, f"{TEST_BASE_PATH}/files")
        verify_prepend_debian_changelog(changelog_file_path)
        verify_pkgvars(pkgvars_path)
        verify_rpm_spec(spec_file_reference, spec_file)
    finally:
        copyfile(changelog_file_copy_path, changelog_file_path)
        copyfile(pkgvars_copy_path, pkgvars_path)
        copyfile(spec_file_copy, spec_file)

        os.remove(changelog_file_copy_path)
        os.remove(pkgvars_copy_path)
        os.remove(spec_file_copy)


def test_regex():
    print(
        re.match(
            r"^### \w+\sv\d+\.\d+\.\d+\s\(\w+\s\d+,\s\d+\)\s###$",
            "### citus v10.0.3 (March 16, 2021) ###",
        )
    )


def _git(repo_dir, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo_dir, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _create_packaging_checkout(tmp_path):
    (tmp_path / "debian").mkdir()
    copyfile(f"{TEST_BASE_PATH}/files/pkgvars", tmp_path / "pkgvars")
    copyfile(
        f"{TEST_BASE_PATH}/files/debian.changelog.refer",
        tmp_path / "debian/changelog",
    )
    copyfile(f"{TEST_BASE_PATH}/files/citus.spec", tmp_path / "citus.spec")
    _git(tmp_path, "init", "-b", "all-citus")
    _git(tmp_path, "config", "user.email", "release@citusdata.com")
    _git(tmp_path, "config", "user.name", "Release Bot")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "initial")
    return tmp_path


def test_updates_packaging_files_in_place_without_git_or_token(tmp_path):
    repo = _create_packaging_checkout(tmp_path)
    original_cwd = os.getcwd()
    before_head = _git(repo, "rev-parse", "HEAD")

    main(
        [
            "--prj_name",
            "citus",
            "--tag_name",
            "v15.1.0",
            "--email",
            MICROSOFT_EMAIL,
            "--name",
            NAME_SURNAME,
            "--fancy_ver_no",
            "2",
            "--date",
            "2026.12.10 12:00",
            "--exec_path",
            str(repo),
        ]
    )

    assert os.getcwd() == original_cwd
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "all-citus"
    assert _git(repo, "rev-parse", "HEAD") == before_head
    assert "pkglatest=15.1.0.citus-2" in (repo / "pkgvars").read_text(encoding="utf-8")
    assert "citus (15.1.0.citus-2) stable; urgency=low" in (
        repo / "debian/changelog"
    ).read_text(encoding="utf-8")
    assert "15.1.0.citus-2" in (repo / "citus.spec").read_text(encoding="utf-8")


def test_rerun_for_same_version_fails_without_changing_files(tmp_path):
    repo = _create_packaging_checkout(tmp_path)
    args = [
        "--prj_name",
        "citus",
        "--tag_name",
        "v15.1.0",
        "--email",
        MICROSOFT_EMAIL,
        "--name",
        NAME_SURNAME,
        "--fancy_ver_no",
        "2",
        "--date",
        "2026.12.10 12:00",
        "--exec_path",
        str(repo),
    ]
    main(args)

    before_pkgvars = (repo / "pkgvars").read_text(encoding="utf-8")
    before_changelog = (repo / "debian/changelog").read_text(encoding="utf-8")
    before_spec = (repo / "citus.spec").read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="debian changelog"):
        main(args)

    assert (repo / "pkgvars").read_text(encoding="utf-8") == before_pkgvars
    assert (repo / "debian/changelog").read_text(encoding="utf-8") == before_changelog
    assert (repo / "citus.spec").read_text(encoding="utf-8") == before_spec
