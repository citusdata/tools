import argparse
import glob
import json
import os
import urllib
from dataclasses import dataclass
from typing import List

import pathlib2
import requests
from requests.auth import HTTPBasicAuth

supported_distros = {
    "el/7": 140,
    "el/8": 205,
    "el/9": 240,
    "ol/7": 146,
    "ol/8": 234,
    "ol/9": 244,
    "debian/stretch": 149,
    "debian/buster": 150,
    "debian/bookworm": 215,
    "debian/trixie": 221,
    "ubuntu/bionic": 190,
    "ubuntu/focal": 210,
    "ubuntu/jammy": 237,
    "ubuntu/noble": 284,
    "ubuntu/resolute": 320,
    "ubuntu/kinetic": 261,
}

supported_repos = [
    "citus-bot/sample",
    "citusdata/enterprise",
    "citusdata/community",
    "citusdata/community-nightlies",
    "citusdata/enterprise-nightlies",
    "citusdata/azure",
]


@dataclass
class ReturnValue:
    success_status: bool
    message: str
    file_name: str
    distro: str
    repo: str
    skipped: bool = False


@dataclass
class MultipleReturnValue:
    def __init__(self, ret_vals: List[ReturnValue]):
        self.return_values = ret_vals

    multiple_return_value: List[ReturnValue]

    def success_status(self) -> bool:
        return len([r for r in self.return_values if not r.success_status]) == 0


BASE_PATH = pathlib2.Path(__file__).parents[1]


def is_already_uploaded_response(status_code: int, body: str) -> bool:
    """Return True if packagecloud rejected the upload only because the file exists."""
    if status_code != 422:
        return False
    try:
        payload = json.loads(body)
    except ValueError:
        return False
    if not isinstance(payload, dict) or set(payload.keys()) != {"filename"}:
        return False
    messages = payload["filename"]
    if not isinstance(messages, list) or not messages:
        return False
    return all(
        isinstance(msg, str) and "has already been taken" in msg.lower()
        for msg in messages
    )


def upload_to_package_cloud(
    distro_name,
    package_name,
    package_cloud_token,
    repo_name,
    skip_existing: bool = False,
) -> ReturnValue:
    distro_id = supported_distros[distro_name]
    with open(package_name, "rb") as file_handle:
        files = {
            "package[distro_version_id]": (None, str(distro_id)),
            "package[package_file]": (package_name, file_handle),
        }

        package_query_url = (
            f"https://{package_cloud_token}:@packagecloud.io/api/v1/repos/"
            f"{repo_name}/packages.json"
        )
        print(f"Uploading package {os.path.basename(package_name)}")
        response = requests.post(package_query_url, files=files, timeout=60)
        print(f"Response from package cloud: {response.content}")
        message = response.content.decode("utf-8", errors="replace")
        if skip_existing and is_already_uploaded_response(
            response.status_code, message
        ):
            return ReturnValue(
                True,
                message,
                package_name,
                distro_name,
                repo_name,
                skipped=True,
            )
        return ReturnValue(
            response.ok,
            message,
            package_name,
            distro_name,
            repo_name,
        )


# pylint: disable=too-many-arguments
def upload_files_in_directory_to_package_cloud(
    directoryName: str,
    distro_name: str,
    package_cloud_token: str,
    repo_name: str,
    current_branch: str,
    main_branch: str,
    *,
    skip_existing: bool = False,
) -> MultipleReturnValue:
    if not main_branch:
        raise ValueError("main_branch should be defined")
    if main_branch != current_branch:
        print(
            "Package publishing skipped since current branch is not equal to "
            f"{main_branch}"
        )
        return MultipleReturnValue(ret_vals=[])

    ret_status: List[ReturnValue] = []
    files = sorted(glob.glob(f"{directoryName}/**/*.*", recursive=True))

    for file in files:
        if file.endswith((".rpm", ".deb")):
            ret_val = upload_to_package_cloud(
                distro_name,
                file,
                package_cloud_token,
                repo_name,
                skip_existing=skip_existing,
            )
            ret_status.append(ret_val)

    return MultipleReturnValue(ret_status)


def delete_package_from_package_cloud(
    package_cloud_token: str,
    repo_owner: str,
    repo_name: str,
    distro_name: str,
    distro_version: str,
    package_name: str,
) -> ReturnValue:
    delete_url = (
        f"https://{package_cloud_token}:@packagecloud.io/api/v1/repos/{repo_owner}/{repo_name}/"
        f"{distro_name}/{distro_version}/{package_name}"
    )

    response = requests.delete(delete_url, timeout=60)
    return ReturnValue(
        response.ok, response.content, package_name, distro_name, repo_name
    )


def package_exists(
    package_cloud_token: str,
    repo_owner: str,
    repo_name: str,
    package_name: str,
    platform: str,
) -> bool:
    query_url = (
        f"https://packagecloud.io/api/v1/repos/{repo_owner}/{repo_name}/search?"
        f"q={package_name}&filter=all&dist={urllib.parse.quote(platform, safe='')}"
    )
    response = requests.get(
        query_url, auth=HTTPBasicAuth(package_cloud_token, ""), timeout=60
    )
    return response.ok


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", required=True, choices=supported_distros.keys())
    parser.add_argument("--package_cloud_api_token", required=True)
    parser.add_argument("--repository_name", required=True, choices=supported_repos)
    parser.add_argument("--output_file_path", required=True)
    parser.add_argument("--current_branch", required=True)
    parser.add_argument("--main_branch", required=True)
    parser.add_argument(
        "--skip_existing",
        action="store_true",
        help="Skip packages that already exist in packagecloud instead of failing.",
    )
    return parser.parse_args(argv)


def _print_upload_summary(multiple_return_value: MultipleReturnValue) -> None:
    print(multiple_return_value.success_status())
    print(multiple_return_value.return_values)
    for rv in multiple_return_value.return_values:
        file_name = os.path.basename(rv.file_name)
        if not rv.success_status:
            print(
                f"Error occurred while uploading file on package cloud. "
                f"Error: {rv.message} Distro: {rv.distro} "
                f"File Name: {file_name} Repo Name: {rv.repo}"
            )
        elif rv.skipped:
            print(
                f"Skipped already-uploaded file. Distro: {rv.distro} "
                f"File Name: {file_name} Repo Name: {rv.repo}"
            )
        else:
            print(
                f"File successfully uploaded. Distro: {rv.distro} "
                f"File Name: {file_name} Repo Name: {rv.repo}"
            )


def main(argv=None):
    args = parse_arguments(argv)
    multiple_return_value = upload_files_in_directory_to_package_cloud(
        args.output_file_path,
        args.platform,
        args.package_cloud_api_token,
        args.repository_name,
        args.current_branch,
        args.main_branch,
        skip_existing=args.skip_existing,
    )
    _print_upload_summary(multiple_return_value)
    if not multiple_return_value.success_status():
        raise ValueError("There were some errors while uploading some packages")


if __name__ == "__main__":
    main()
