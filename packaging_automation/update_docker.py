import argparse
from datetime import datetime
from enum import Enum
import os
import re
from typing import Dict, Optional

from dotenv import dotenv_values
import pathlib2

from .common_tool_methods import (
    DEFAULT_ENCODING_FOR_FILE_HANDLING,
    DEFAULT_UNICODE_ERROR_HANDLER,
    get_minor_project_version_for_docker,
    process_template_file_with_minor,
    write_to_file,
)
from .common_validations import parse_citus_source_tag
from .docker_release_policy import (
    decide_docker_release,
    read_current_docker_release,
    required_apt_packages,
    verify_apt_packages_published,
)

POSTGRES_TEMPLATE = "postgres/postgres.tmpl.dockerfile"
POSTGRES_VERSION_KEY_PATTERN = re.compile(r"^postgres_(\d+)_version$")
DEFAULT_POSTGRES_MAJOR_PATTERN = re.compile(r"^FROM postgres:(\d+)(?!\d)", re.MULTILINE)


class SupportedDockerImages(Enum):
    latest = 1
    docker_compose = 2
    alpine = 3


docker_templates = {
    SupportedDockerImages.latest: "latest/latest.tmpl.dockerfile",
    SupportedDockerImages.docker_compose: "latest/docker-compose.tmpl.yml",
    SupportedDockerImages.alpine: "alpine/alpine.tmpl.dockerfile",
}

docker_outputs = {
    SupportedDockerImages.latest: "Dockerfile",
    SupportedDockerImages.docker_compose: "docker-compose.yml",
    SupportedDockerImages.alpine: "alpine/Dockerfile",
}

BASE_PATH = pathlib2.Path(__file__).parent.absolute()


def update_docker_file_for_latest_postgres(
    project_version: str,
    template_path: str,
    exec_path: str,
    postgres_version: str,
    package_revision: int = 1,
):
    minor_version = get_minor_project_version_for_docker(project_version)
    debian_project_version = project_version.replace("_", "-")
    content = process_template_file_with_minor(
        debian_project_version,
        template_path,
        docker_templates[SupportedDockerImages.latest],
        minor_version,
        postgres_version,
        package_revision,
    )
    dest_file_name = f"{exec_path}/{docker_outputs[SupportedDockerImages.latest]}"
    write_to_file(content, dest_file_name)


def update_regular_docker_compose_file(
    project_version: str, template_path: str, exec_path: str
):
    minor_version = get_minor_project_version_for_docker(project_version)
    content = process_template_file_with_minor(
        project_version,
        template_path,
        docker_templates[SupportedDockerImages.docker_compose],
        minor_version,
    )
    dest_file_name = (
        f"{exec_path}/{docker_outputs[SupportedDockerImages.docker_compose]}"
    )
    write_to_file(content, dest_file_name)


def update_docker_file_alpine(
    project_version: str, template_path: str, exec_path: str, postgres_version: str
):
    minor_version = get_minor_project_version_for_docker(project_version)
    content = process_template_file_with_minor(
        project_version,
        template_path,
        docker_templates[SupportedDockerImages.alpine],
        minor_version,
        postgres_version,
    )
    dest_file_name = f"{exec_path}/{docker_outputs[SupportedDockerImages.alpine]}"
    create_directory_if_not_exists(dest_file_name)
    write_to_file(content, dest_file_name)


def update_docker_file_for_postgres(
    project_version: str,
    template_path: str,
    exec_path: str,
    postgres_major: str,
    postgres_version: str,
    *,
    package_revision: int = 1,
):
    minor_version = get_minor_project_version_for_docker(project_version)
    debian_project_version = project_version.replace("_", "-")
    content = process_template_file_with_minor(
        debian_project_version,
        template_path,
        POSTGRES_TEMPLATE,
        minor_version,
        postgres_version,
        package_revision,
    )
    dest_file_name = f"{exec_path}/postgres-{postgres_major}/Dockerfile"
    create_directory_if_not_exists(dest_file_name)
    write_to_file(content, dest_file_name)


def create_directory_if_not_exists(dest_file_name):
    dir_name = os.path.dirname(dest_file_name)
    if dir_name and not os.path.exists(dir_name):
        os.makedirs(dir_name)


def get_new_changelog_entry(project_version: str, package_revision: int = 1):
    date_text = datetime.strftime(datetime.now(), "%B %d,%Y")
    header = f"### citus-docker v{project_version}.docker ({date_text}) ###\n"
    citus_bump_str = f"\n* Bump Citus version to {project_version}\n"
    if package_revision != 1:
        citus_bump_str = (
            f"\n* Use Citus {project_version} package revision {package_revision}\n"
        )

    return f"{header}{citus_bump_str}\n"


def update_changelog(project_version: str, exec_path: str, package_revision: int = 1):
    latest_changelog = get_new_changelog_entry(project_version, package_revision)
    changelog_file_path = f"{exec_path}/CHANGELOG.md"
    with open(
        changelog_file_path,
        "r+",
        encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
        errors=DEFAULT_UNICODE_ERROR_HANDLER,
    ) as reader:
        old_changelog = reader.read()
        if old_changelog.startswith(f"### citus-docker v{project_version}.docker ("):
            revision_note = latest_changelog.splitlines()[2]
            latest_section = old_changelog.split("\n### ", 1)[0]
            if package_revision == 1 or revision_note in latest_section.splitlines():
                raise ValueError(
                    f"Already using version {project_version} package revision "
                    f"{package_revision} in the changelog"
                )
            header, _, notes = old_changelog.partition("\n")
            notes = notes.lstrip("\n")
            changelog = f"{header}\n\n{revision_note}\n{notes}"
        else:
            changelog = f"{latest_changelog}{old_changelog}"
        reader.seek(0, 0)
        reader.write(changelog)


def read_postgres_versions(pkgvars_file: str) -> Dict[str, str]:
    """Return configured PostgreSQL versions from pkgvars keyed by major version."""
    config = dotenv_values(pkgvars_file)
    versions: Dict[str, str] = {}
    for key, value in config.items():
        match = POSTGRES_VERSION_KEY_PATTERN.match(key or "")
        if not match:
            continue
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError(f"Empty value for {key} in {pkgvars_file}")
        versions[match.group(1)] = cleaned
    if not versions:
        raise ValueError(f"No postgres_<major>_version entries found in {pkgvars_file}")
    return dict(sorted(versions.items(), key=lambda item: int(item[0])))


def read_default_postgres_major(dockerfile_path: str) -> str:
    with open(
        dockerfile_path,
        encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
        errors=DEFAULT_UNICODE_ERROR_HANDLER,
    ) as reader:
        default = DEFAULT_POSTGRES_MAJOR_PATTERN.search(reader.read())
    if not default:
        raise ValueError("Dockerfile must select a configured PostgreSQL major")
    return default.group(1)


def validate_package_revision(package_revision: int) -> int:
    if (
        isinstance(package_revision, bool)
        or not isinstance(package_revision, int)
        or package_revision < 1
    ):
        raise ValueError("package_revision must be a positive integer")
    return package_revision


def _parse_package_revision(value: str) -> int:
    try:
        return validate_package_revision(int(value))
    except ValueError as err:
        raise argparse.ArgumentTypeError(
            "package_revision must be a positive integer"
        ) from err


def render_docker_files(
    project_version: str, exec_path: str, package_revision: int = 1
):
    validate_package_revision(package_revision)
    template_path = f"{BASE_PATH}/templates/docker"
    versions = read_postgres_versions(f"{exec_path}/pkgvars")
    default_major = read_default_postgres_major(f"{exec_path}/Dockerfile")
    if default_major not in versions:
        raise ValueError("Dockerfile must select a configured PostgreSQL major")
    latest_postgres_version = versions[default_major]

    update_docker_file_for_latest_postgres(
        project_version,
        template_path,
        exec_path,
        latest_postgres_version,
        package_revision,
    )
    update_regular_docker_compose_file(project_version, template_path, exec_path)
    update_docker_file_alpine(
        project_version, template_path, exec_path, latest_postgres_version
    )
    for postgres_major, postgres_version in versions.items():
        update_docker_file_for_postgres(
            project_version,
            template_path,
            exec_path,
            postgres_major,
            postgres_version,
            package_revision=package_revision,
        )


def render_current_docker_files(exec_path: str) -> None:
    current = read_current_docker_release(f"{exec_path}/Dockerfile")
    render_docker_files(current.version, exec_path, current.package_revision)


def update_all_docker_files(
    project_version: str, exec_path: str, package_revision: int = 1
):
    render_docker_files(project_version, exec_path, package_revision)
    update_changelog(project_version, exec_path, package_revision)


def parse_bool_flag(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in ("true", "1", "yes"):
        return True
    if normalized in ("false", "0", "no"):
        return False
    raise argparse.ArgumentTypeError(
        f"Expected a boolean value (true/false), got '{value}'."
    )


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser()
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--prj_ver",
        help="Citus version to write directly, e.g. 15.1.0.",
    )
    mode_group.add_argument(
        "--source_tag",
        help="Citus git tag to release, e.g. v15.1.0.",
    )
    mode_group.add_argument(
        "--render_only",
        action="store_true",
        help=(
            "Re-render Dockerfiles from templates and pkgvars keeping the "
            "current Citus version and package revision, without updating "
            "CHANGELOG.md or running the release rule."
        ),
    )
    parser.add_argument("--exec_path", required=True)
    parser.add_argument(
        "--package-revision", type=_parse_package_revision, default=None
    )
    parser.add_argument(
        "--force_docker",
        nargs="?",
        const=True,
        default=None,
        type=parse_bool_flag,
        help=(
            "Also update Docker for a patch release on the current Citus line. "
            "Accepts a bare flag or true/false. Only valid with --source_tag."
        ),
    )
    args = parser.parse_args(argv)

    if args.force_docker is not None and args.source_tag is None:
        parser.error("--force_docker can only be used with --source_tag")
    if args.render_only and args.package_revision is not None:
        parser.error("--package-revision cannot be used with --render_only")
    if args.package_revision is None:
        args.package_revision = 1
    args.force_docker = bool(args.force_docker)
    return args


def _evaluate_source_tag_release(
    source_tag: str,
    package_revision: int,
    force_docker: bool,
    execution_path: str,
) -> Optional[str]:
    target = parse_citus_source_tag(source_tag)
    current = read_current_docker_release(f"{execution_path}/Dockerfile")
    decision = decide_docker_release(
        current,
        target,
        package_revision,
        force_docker=force_docker,
    )
    print(decision.message)
    if not decision.should_update:
        return None
    versions = read_postgres_versions(f"{execution_path}/pkgvars")
    required = required_apt_packages(target, package_revision, versions.keys())
    verify_apt_packages_published(required)
    return target.version


def main(argv=None):
    args = parse_arguments(argv)
    execution_path = os.path.abspath(args.exec_path)
    if args.render_only:
        render_current_docker_files(execution_path)
        return
    if args.source_tag is not None:
        project_version = _evaluate_source_tag_release(
            args.source_tag,
            args.package_revision,
            args.force_docker,
            execution_path,
        )
        if project_version is None:
            return
    else:
        project_version = parse_citus_source_tag(f"v{args.prj_ver or ''}").version
    update_all_docker_files(project_version, execution_path, args.package_revision)


if __name__ == "__main__":
    main()
