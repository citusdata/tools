import argparse
import os
import re

import pathlib2

from .common_tool_methods import get_template_environment, write_to_file

BASE_PATH = pathlib2.Path(__file__).parent.absolute()
LOWEST_VALID_POSTGRES_MAJOR = 10
PGXN_VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")


def _validate_project_version(project_version: str) -> str:
    if not project_version or not PGXN_VERSION_PATTERN.fullmatch(project_version):
        raise ValueError(
            "project_version must be a stable X.Y.Z version like 15.1.0, "
            f"got '{project_version}'."
        )
    return project_version


def postgres_min_version(pg_min_major: int) -> str:
    """Format the minimum supported PostgreSQL major as a PGXN version string."""
    if pg_min_major < LOWEST_VALID_POSTGRES_MAJOR:
        raise ValueError(
            f"pg_min_major must be at least {LOWEST_VALID_POSTGRES_MAJOR}, "
            f"got {pg_min_major}"
        )
    return f"{pg_min_major}.0.0"


def _parse_pg_min_major(value: str) -> int:
    try:
        major = int(value)
        postgres_min_version(major)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err
    return major


def _render_pgxn_template(template_path: str, template_name: str, **context) -> str:
    template = get_template_environment(template_path).get_template(template_name)
    return f"{template.render(**context)}\n"


def update_meta_json(
    project_version: str,
    template_path: str,
    exec_path: str,
    pg_min_major: int,
):
    validated_version = _validate_project_version(project_version)
    content = _render_pgxn_template(
        template_path,
        "META.tmpl.json",
        project_version=validated_version,
        postgres_min_version=postgres_min_version(pg_min_major),
    )
    write_to_file(content, f"{exec_path}/META.json")


def update_pkgvars(project_version: str, template_path: str, exec_path: str):
    validated_version = _validate_project_version(project_version)
    content = _render_pgxn_template(
        template_path,
        "pkgvars.tmpl",
        project_version=validated_version,
    )
    write_to_file(content, f"{exec_path}/pkgvars")


def update_pgxn_files(
    project_version: str,
    template_path: str,
    exec_path: str,
    pg_min_major: int,
):
    update_meta_json(project_version, template_path, exec_path, pg_min_major)
    update_pkgvars(project_version, template_path, exec_path)


def _parse_project_version(value: str) -> str:
    try:
        return _validate_project_version(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--prj_ver", type=_parse_project_version, required=True)
    parser.add_argument(
        "--pg_min_major",
        type=_parse_pg_min_major,
        required=True,
        help="Minimum PostgreSQL major version for META.json.",
    )
    parser.add_argument("--exec_path", required=True)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_arguments(argv)
    template_path = f"{BASE_PATH}/templates/pgxn"
    update_pgxn_files(
        args.prj_ver,
        template_path,
        os.path.abspath(args.exec_path),
        args.pg_min_major,
    )


if __name__ == "__main__":
    main()
