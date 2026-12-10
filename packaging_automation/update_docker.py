import argparse
import os
import re
import uuid
from datetime import datetime
from enum import Enum
from dotenv import dotenv_values
from typing import Tuple

import pathlib2

from .common_tool_methods import (
    process_template_file_with_minor,
    write_to_file,
    run,
    initialize_env,
    create_pr,
    remove_cloned_code,
    DEFAULT_ENCODING_FOR_FILE_HANDLING,
    DEFAULT_UNICODE_ERROR_HANDLER,
    get_minor_project_version_for_docker,
)

REPO_OWNER = "citusdata"
PROJECT_NAME = "docker"
MAIN_BRANCH = "master"


class SupportedDockerImages(Enum):
    latest = 1
    docker_compose = 2
    alpine = 3
    postgres17 = 4
    postgres18 = 5
    postgres19 = 6


docker_templates = {
    SupportedDockerImages.latest: "latest/latest.tmpl.dockerfile",
    SupportedDockerImages.docker_compose: "latest/docker-compose.tmpl.yml",
    SupportedDockerImages.alpine: "alpine/alpine.tmpl.dockerfile",
    SupportedDockerImages.postgres17: "postgres-17/postgres-17.tmpl.dockerfile",
    SupportedDockerImages.postgres18: "postgres-18/postgres-18.tmpl.dockerfile",
    SupportedDockerImages.postgres19: "postgres-19/postgres-19.tmpl.dockerfile",
}

docker_outputs = {
    SupportedDockerImages.latest: "Dockerfile",
    SupportedDockerImages.docker_compose: "docker-compose.yml",
    SupportedDockerImages.alpine: "alpine/Dockerfile",
    SupportedDockerImages.postgres17: "postgres-17/Dockerfile",
    SupportedDockerImages.postgres18: "postgres-18/Dockerfile",
    SupportedDockerImages.postgres19: "postgres-19/Dockerfile",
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
    write_to_file(content, dest_file_name)


def update_docker_file_for_postgres19(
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
        docker_templates[SupportedDockerImages.postgres19],
        minor_version,
        postgres_version,
        package_revision,
    )
    dest_file_name = f"{exec_path}/{docker_outputs[SupportedDockerImages.postgres19]}"
    create_directory_if_not_exists(dest_file_name)
    write_to_file(content, dest_file_name)


def update_docker_file_for_postgres18(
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
        docker_templates[SupportedDockerImages.postgres18],
        minor_version,
        postgres_version,
        package_revision,
    )
    dest_file_name = f"{exec_path}/{docker_outputs[SupportedDockerImages.postgres18]}"
    create_directory_if_not_exists(dest_file_name)
    write_to_file(content, dest_file_name)


def update_docker_file_for_postgres17(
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
        docker_templates[SupportedDockerImages.postgres17],
        minor_version,
        postgres_version,
        package_revision,
    )
    dest_file_name = f"{exec_path}/{docker_outputs[SupportedDockerImages.postgres17]}"
    create_directory_if_not_exists(dest_file_name)
    write_to_file(content, dest_file_name)


def create_directory_if_not_exists(dest_file_name):
    dir_name = os.path.dirname(dest_file_name)
    if not os.path.exists(dir_name):
        os.makedirs(dir_name)


def get_new_changelog_entry(project_version: str, package_revision: int = 1):
    header = f"### citus-docker v{project_version}.docker ({datetime.strftime(datetime.now(), '%B %d,%Y')}) ###\n"
    citus_bump_str = f"\n* Bump Citus version to {project_version}\n"
    if package_revision != 1:
        citus_bump_str = (
            f"\n* Use Citus {project_version} package revision {package_revision}\n"
        )

    changelog_entry = f"{header}{citus_bump_str}"
    changelog_entry = f"{changelog_entry}\n"
    return changelog_entry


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


def update_all_docker_files(
    project_version: str, exec_path: str, package_revision: int = 1
):
    if (
        isinstance(package_revision, bool)
        or not isinstance(package_revision, int)
        or package_revision < 1
    ):
        raise ValueError("package_revision must be a positive integer")
    template_path = f"{BASE_PATH}/templates/docker"
    pkgvars_file = f"{exec_path}/pkgvars"

    (
        postgres_19_version,
        postgres_18_version,
        postgres_17_version,
    ) = read_postgres_versions(pkgvars_file)

    versions = {
        "17": postgres_17_version,
        "18": postgres_18_version,
        "19": postgres_19_version,
    }
    with open(
        f"{exec_path}/Dockerfile",
        encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
        errors=DEFAULT_UNICODE_ERROR_HANDLER,
    ) as reader:
        default = re.search(r"^FROM postgres:(\d+)(?!\d)", reader.read(), re.MULTILINE)
    if not default or default.group(1) not in versions:
        raise ValueError("Dockerfile must select a configured PostgreSQL major")
    latest_postgres_version = versions[default.group(1)]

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
    update_docker_file_for_postgres17(
        project_version, template_path, exec_path, postgres_17_version, package_revision
    )
    update_docker_file_for_postgres18(
        project_version, template_path, exec_path, postgres_18_version, package_revision
    )
    update_docker_file_for_postgres19(
        project_version, template_path, exec_path, postgres_19_version, package_revision
    )
    update_changelog(project_version, exec_path, package_revision)


def read_postgres_versions(pkgvars_file: str) -> Tuple[str, str, str]:
    config = dotenv_values(pkgvars_file)
    return (
        config["postgres_19_version"],
        config["postgres_18_version"],
        config["postgres_17_version"],
    )


CHECKOUT_DIR = "docker_temp"

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prj_ver", required=True)
    parser.add_argument("--gh_token", required=True)
    parser.add_argument("--pipeline", action="store_true")
    parser.add_argument("--exec_path")
    parser.add_argument("--is_test", action="store_true")
    parser.add_argument("--package-revision", type=int, default=1)
    args = parser.parse_args()

    if args.pipeline:
        if not args.exec_path:
            raise ValueError("exec_path should be defined")
        execution_path = args.exec_path
    else:
        execution_path = f"{os.getcwd()}/{CHECKOUT_DIR}"
        initialize_env(execution_path, PROJECT_NAME, execution_path)

    os.chdir(execution_path)
    pr_branch = f"release-{args.prj_ver}-{uuid.uuid4()}"
    run(f"git checkout -b {pr_branch}")

    update_all_docker_files(args.prj_ver, execution_path, args.package_revision)
    run("git add -A .")

    commit_message = f"Bump docker to version {args.prj_ver}"
    if args.package_revision != 1:
        commit_message += f", package revision {args.package_revision}"
    run(f'git commit -m "{commit_message}"')
    if not args.is_test:
        run(f"git push --set-upstream origin {pr_branch}")
        create_pr(
            args.gh_token,
            pr_branch,
            commit_message,
            REPO_OWNER,
            PROJECT_NAME,
            MAIN_BRANCH,
        )
    if not args.is_test and not args.pipeline:
        remove_cloned_code(execution_path)
