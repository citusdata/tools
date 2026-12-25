import argparse
import os
from pathlib import Path
import subprocess
from enum import Enum
from typing import Dict, List, Optional, Tuple, Union

import pathlib2
from parameters_validation import validate_parameters

from .common_tool_methods import (
    DEFAULT_ENCODING_FOR_FILE_HANDLING,
    DEFAULT_UNICODE_ERROR_HANDLER,
    remove_prefix,
    get_current_branch,
    is_tag_on_branch,
)
from .common_validations import is_tag, parse_citus_source_tag
from .docker_registry import (
    DockerImageRelease,
    inspect_published_release,
    is_published_release_newer,
    resolve_head_commit,
    resolve_remote_branch_head,
)
from .docker_release_policy import parse_dockerfile_release, parse_dockerfile_version

BASE_PATH = pathlib2.Path(__file__).parents[1]


class GithubPipelineTriggerType(Enum):
    push = 1
    schedule = 2
    workflow_dispatch = 3
    workflow_call = 4


class GithubTriggerEventSource(Enum):
    branch_push = 1
    tag_push = 2


class DockerImageType(Enum):
    latest = 1
    alpine = 2
    nightly = 3
    postgres_17 = 4
    postgres_18 = 5
    postgres_19 = 6


class ManualTriggerType(Enum):
    main = 1
    tags = 2
    nightly = 3


class ScheduleType(Enum):
    regular = 1
    nightly = 2


DEFAULT_BRANCH_NAME = "master"
docker_image_info_dict = {
    DockerImageType.latest: {
        "file-name": "Dockerfile",
        "docker-tag": "latest",
        "schedule-type": ScheduleType.regular,
    },
    DockerImageType.alpine: {
        "file-name": "alpine/Dockerfile",
        "docker-tag": "alpine",
        "schedule-type": ScheduleType.regular,
    },
    DockerImageType.postgres_17: {
        "file-name": "postgres-17/Dockerfile",
        "docker-tag": "pg17",
        "schedule-type": ScheduleType.regular,
    },
    DockerImageType.postgres_18: {
        "file-name": "postgres-18/Dockerfile",
        "docker-tag": "pg18",
        "schedule-type": ScheduleType.regular,
    },
    DockerImageType.postgres_19: {
        "file-name": "postgres-19/Dockerfile",
        "docker-tag": "pg19",
        "schedule-type": ScheduleType.regular,
    },
    DockerImageType.nightly: {
        "file-name": "nightly/Dockerfile",
        "docker-tag": "nightly",
        "schedule-type": ScheduleType.nightly,
    },
}
DOCKER_IMAGE_NAME = "citusdata/citus"

PLATFORM_AMD64 = "linux/amd64"
PLATFORM_MULTI_ARCH = "linux/amd64,linux/arm64"


def get_platforms(docker_image_type: DockerImageType) -> str:
    multi_arch_enabled = os.getenv("DOCKER_BUILD_MULTI_ARCH", "").lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    if docker_image_type == DockerImageType.alpine and multi_arch_enabled:
        return PLATFORM_MULTI_ARCH
    return PLATFORM_AMD64


def run_buildx_build(
    dockerfile: str,
    platforms: str,
    image_tags: List[str],
    will_image_be_published: bool,
):
    command = ["docker", "buildx", "build", "--platform", platforms, "-f", dockerfile]
    for image_tag in image_tags:
        command.extend(["-t", image_tag])
    if will_image_be_published:
        command.append("--push")
    elif platforms == PLATFORM_AMD64:
        command.append("--load")
    command.append(".")
    subprocess.run(command, check=True)


def regular_images_to_be_built(
    docker_image_type: DockerImageType = None,
) -> List[DockerImageType]:
    if docker_image_type:
        return [docker_image_type]
    return [
        key
        for key, value in docker_image_info_dict.items()
        if value["schedule-type"] == ScheduleType.regular
    ]


# When pipeline triggered, if the event source is
# triggered by branch push or a schedule on pipeline, github_ref format is : refs/heads/{branch_name}
# if tiggered by tag push, github_ref format is: refs/heads/{tag_name}
def decode_triggering_event_info(
    github_ref: str,
) -> Tuple[GithubTriggerEventSource, str]:
    parts = github_ref.split("/", 2)
    if (
        len(parts) != 3
        or parts[0] != "refs"
        or parts[1] not in ("tags", "heads")
        or not parts[2]
    ):
        raise ValueError(
            "github ref should be like one of the following two formats: "
            "refs/heads/{branch_name}, refs/tags/{tag_name}"
        )
    if parts[1] == "tags":
        return GithubTriggerEventSource.tag_push, parts[2]
    return GithubTriggerEventSource.branch_push, parts[2]


@validate_parameters
def decode_tag_parts(tag_name: is_tag(str)) -> List[str]:
    return remove_prefix(tag_name, "v").split(".")


def get_image_tag(tag_prefix: str, docker_image_type: DockerImageType) -> str:
    tag_suffix = (
        ""
        if docker_image_type == DockerImageType.latest
        else f"-{docker_image_info_dict[docker_image_type]['docker-tag']}"
    )
    return f"{tag_prefix}{tag_suffix}"


def versioned_image_tags(
    tag_name: str, docker_image_type: DockerImageType
) -> List[str]:
    tag_parts = decode_tag_parts(tag_name)
    tag_version_part = ""
    image_tags = []
    for tag_part in tag_parts:
        tag_version_part = f"{tag_version_part}{tag_part}"
        image_tag = get_image_tag(tag_version_part, docker_image_type)
        image_tags.append(f"{DOCKER_IMAGE_NAME}:{image_tag}")
        tag_version_part = f"{tag_version_part}."
    return image_tags


def _read_image_dockerfile_release(
    repo_dir: Union[str, Path], docker_image_type: DockerImageType
) -> DockerImageRelease:
    relative_path = docker_image_info_dict[docker_image_type]["file-name"]
    dockerfile_path = Path(repo_dir) / relative_path
    try:
        with open(
            dockerfile_path,
            encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
            errors=DEFAULT_UNICODE_ERROR_HANDLER,
        ) as reader:
            dockerfile_text = reader.read()
    except FileNotFoundError as err:
        raise ValueError(
            f"Expected Dockerfile '{relative_path}' is missing from '{repo_dir}'."
        ) from err
    try:
        # Alpine builds Citus from source and has no ENV CITUS_VERSION line.
        if docker_image_type == DockerImageType.alpine:
            return parse_dockerfile_version(dockerfile_text), None
        return parse_dockerfile_release(dockerfile_text)
    except ValueError as err:
        raise ValueError(f"{err} ({relative_path})") from err


def _check_live_master_tip() -> Tuple[bool, str, str]:
    repo_dir = os.getcwd()
    head_sha = resolve_head_commit(repo_dir)
    remote_sha = resolve_remote_branch_head(repo_dir, DEFAULT_BRANCH_NAME)
    return head_sha == remote_sha, head_sha, remote_sha


def publish_docker_image_on_push(
    docker_image_type: DockerImageType, github_ref: str, will_image_be_published: bool
):
    triggering_event_info, resource_name = decode_triggering_event_info(github_ref)
    if triggering_event_info == GithubTriggerEventSource.branch_push:
        for regular_image_type in regular_images_to_be_built(docker_image_type):
            publish_main_docker_images(regular_image_type, will_image_be_published)
    else:
        _publish_release_tag_images(
            docker_image_type,
            resource_name,
            will_image_be_published,
            field_name="github_ref tag",
        )


def _require_stable_release_tag(tag_name: str, field_name: str) -> str:
    parsed = parse_citus_source_tag(tag_name)
    if parsed.prerelease is not None:
        raise ValueError(
            f"{field_name} must be a stable release tag like v15.1.0, "
            f"got '{tag_name}'."
        )
    return tag_name


def _require_tag_ref_for_workflow_call(github_ref: str) -> str:
    triggering_event_info, resource_name = decode_triggering_event_info(github_ref)
    if triggering_event_info != GithubTriggerEventSource.tag_push:
        raise ValueError(
            "workflow_call requires a tag ref (refs/tags/<tag>), "
            f"got '{github_ref}'."
        )
    return resource_name


def _verify_release_dockerfiles_match_tag(
    tag_name: str,
    image_types: List[DockerImageType],
    repo_dir: Optional[Union[str, Path]] = None,
) -> Dict[DockerImageType, DockerImageRelease]:
    expected_version = parse_citus_source_tag(tag_name).version
    target_dir = repo_dir if repo_dir is not None else os.getcwd()
    types_to_check = (
        image_types
        if DockerImageType.latest in image_types
        else [DockerImageType.latest, *image_types]
    )
    releases: Dict[DockerImageType, DockerImageRelease] = {}
    for image_type in types_to_check:
        release = _read_image_dockerfile_release(target_dir, image_type)
        if release[0] != expected_version:
            file_name = docker_image_info_dict[image_type]["file-name"]
            raise ValueError(
                f"Checked-out {file_name} has ARG VERSION={release[0]}, "
                f"which does not match tag '{tag_name}' "
                f"(expected {expected_version})."
            )
        releases[image_type] = release
    return releases


def find_versioned_tag_drift(repo_dir: Union[str, Path], tag_name: str) -> bool:
    """Return True if any regular X, X.Y, or X.Y.Z tag on Docker Hub differs from repo_dir."""
    _require_stable_release_tag(tag_name, "tag_name")
    image_types = regular_images_to_be_built()
    releases = _verify_release_dockerfiles_match_tag(
        tag_name, image_types, repo_dir=repo_dir
    )
    for image_type in image_types:
        expected = releases[image_type]
        for image_ref in versioned_image_tags(tag_name, image_type):
            published = inspect_published_release(image_ref)
            if published != expected:
                print(
                    f"Docker Hub tag {image_ref} holds "
                    f"{published or 'nothing'}, expected {expected}."
                )
                return True
    return False


def _publish_release_tag_images(
    docker_image_type: DockerImageType,
    tag_name: str,
    will_image_be_published: bool,
    field_name: str,
    branch_based: bool = False,
) -> None:
    _require_stable_release_tag(tag_name, field_name)
    image_types = regular_images_to_be_built(docker_image_type)
    releases = _verify_release_dockerfiles_match_tag(tag_name, image_types)

    at_tip = True
    head_sha = ""
    if will_image_be_published:
        at_tip, head_sha, remote_sha = _check_live_master_tip()
        if not at_tip:
            if branch_based:
                print(
                    f"Warning: skipping workflow_call publish for {tag_name} because "
                    f"checked-out commit {head_sha} is not the live "
                    f"origin/{DEFAULT_BRANCH_NAME} tip ({remote_sha})."
                )
                return
            print(
                f"Checked-out commit {head_sha} is not the live "
                f"origin/{DEFAULT_BRANCH_NAME} tip ({remote_sha}); dropping major and "
                f"minor tags and publishing only exact version tags for {tag_name}."
            )

    for regular_image_type in image_types:
        image_tags = versioned_image_tags(tag_name, regular_image_type)
        if will_image_be_published and not at_tip:
            exact_ref = image_tags[-1]
            candidate = releases[regular_image_type]
            published = inspect_published_release(exact_ref)
            if published == candidate:
                print(f"Skipping {exact_ref}: {candidate} is already published.")
                continue
            if published is not None and is_published_release_newer(
                published, candidate
            ):
                raise ValueError(
                    f"Refusing to publish {exact_ref} from non-tip commit "
                    f"{head_sha}: Docker Hub already holds newer release "
                    f"{published} (this commit builds {candidate})."
                )
            image_tags = [exact_ref]
        publish_tagged_docker_images(
            regular_image_type,
            tag_name,
            will_image_be_published,
            image_tags=image_tags,
        )


def publish_docker_image_on_workflow_call(
    docker_image_type: DockerImageType, github_ref: str, will_image_be_published: bool
):
    tag_name = _require_tag_ref_for_workflow_call(github_ref)
    _publish_release_tag_images(
        docker_image_type,
        tag_name,
        will_image_be_published,
        field_name="github_ref tag",
        branch_based=True,
    )


def publish_docker_image_on_schedule(
    docker_image_type: DockerImageType, will_image_be_published: bool
):
    if docker_image_type == DockerImageType.nightly:
        publish_nightly_docker_image(will_image_be_published)
    else:
        for regular_image_type in regular_images_to_be_built(docker_image_type):
            publish_main_docker_images(regular_image_type, will_image_be_published)


def publish_docker_image_manually(
    manual_trigger_type_param: ManualTriggerType,
    will_image_be_published: bool,
    docker_image_type: DockerImageType,
    tag_name: str = "",
) -> None:
    if manual_trigger_type_param == ManualTriggerType.main and not tag_name:
        for it in regular_images_to_be_built(docker_image_type):
            publish_main_docker_images(it, will_image_be_published)
    elif manual_trigger_type_param == ManualTriggerType.tags:
        if not tag_name:
            raise ValueError("tag_name is required when manual_trigger_type is 'tags'.")
        _publish_release_tag_images(
            docker_image_type,
            tag_name,
            will_image_be_published,
            field_name="tag_name",
        )
    elif manual_trigger_type_param == ManualTriggerType.nightly:
        publish_nightly_docker_image(will_image_be_published)


def publish_main_docker_images(
    docker_image_type: DockerImageType, will_image_be_published: bool
):
    print(f"Building main docker image for {docker_image_type.name}...")
    docker_image_name = f"{DOCKER_IMAGE_NAME}:{docker_image_type.name}"
    run_buildx_build(
        dockerfile=docker_image_info_dict[docker_image_type]["file-name"],
        platforms=get_platforms(docker_image_type),
        image_tags=[docker_image_name],
        will_image_be_published=will_image_be_published,
    )
    print(f"Main docker image for {docker_image_type.name} built.")
    if will_image_be_published:
        print(f"Publishing main docker image for {docker_image_type.name}...")
        print(f"Publishing main docker image for {docker_image_type.name} finished")
    else:
        current_branch = get_current_branch(os.getcwd())
        if current_branch != DEFAULT_BRANCH_NAME:
            print(
                f"Since current branch {current_branch} is not equal to "
                f"{DEFAULT_BRANCH_NAME} {docker_image_name} will not be pushed."
            )


def publish_tagged_docker_images(
    docker_image_type,
    tag_name: str,
    will_image_be_published: bool,
    image_tags: Optional[List[str]] = None,
):
    print(
        f"Building and publishing tagged image {docker_image_type.name} for tag {tag_name}..."
    )
    if image_tags is None:
        image_tags = versioned_image_tags(tag_name, docker_image_type)
    run_buildx_build(
        dockerfile=docker_image_info_dict[docker_image_type]["file-name"],
        platforms=get_platforms(docker_image_type),
        image_tags=image_tags,
        will_image_be_published=will_image_be_published,
    )
    print(
        f"Building and publishing tagged image {docker_image_type.name} for tag {tag_name} finished."
    )


def publish_nightly_docker_image(will_image_be_published: bool):
    print("Building nightly image...")
    docker_image_name = f"{DOCKER_IMAGE_NAME}:{docker_image_info_dict[DockerImageType.nightly]['docker-tag']}"
    run_buildx_build(
        dockerfile=docker_image_info_dict[DockerImageType.nightly]["file-name"],
        platforms=get_platforms(DockerImageType.nightly),
        image_tags=[docker_image_name],
        will_image_be_published=will_image_be_published,
    )
    print("Nightly image build finished.")

    if will_image_be_published:
        print("Pushing nightly image...")
        print("Nightly image push finished.")
    else:
        print(
            "Nightly image will not be pushed since will_image_be_published flag is false"
        )


def validate_and_extract_general_parameters(
    docker_image_type_param: str, pipeline_trigger_type_param: str
) -> Tuple[GithubPipelineTriggerType, DockerImageType]:
    try:
        trigger_type_param = GithubPipelineTriggerType[pipeline_trigger_type_param]
    except KeyError:
        raise ValueError(
            f"trigger_type parameter is invalid. Valid ones are "
            f"{','.join([d.name for d in GithubPipelineTriggerType])}."
        ) from KeyError

    image_type_invalid_error_message = f"image_type parameter is invalid. Valid ones are {','.join([d.name for d in regular_images_to_be_built()])}."
    try:
        if docker_image_type_param == "all" or not docker_image_type_param:
            docker_image_type = None
        else:
            docker_image_type = DockerImageType[docker_image_type_param]
    except KeyError:
        raise ValueError(image_type_invalid_error_message) from KeyError

    return trigger_type_param, docker_image_type


def validate_and_extract_manual_exec_params(
    manual_trigger_type_param: str, tag_name_param: str
) -> ManualTriggerType:
    try:
        manual_trigger_type = ManualTriggerType[manual_trigger_type_param]
    except KeyError:
        raise ValueError(
            f"manual_trigger_type parameter is invalid. "
            f"Valid ones are {','.join([d.name for d in ManualTriggerType])}."
        ) from KeyError

    if manual_trigger_type == ManualTriggerType.tags:
        if not tag_name_param:
            raise ValueError("tag_name is required when manual_trigger_type is 'tags'.")
        _require_stable_release_tag(tag_name_param, "tag_name")
    elif tag_name_param:
        raise ValueError(
            f"tag_name must not be set when manual_trigger_type is "
            f"'{manual_trigger_type.name}'."
        )

    return manual_trigger_type


def get_image_publish_status(github_ref: str, is_test: bool):
    if is_test:
        return False
    triggering_event_info, resource_name = decode_triggering_event_info(github_ref)
    if triggering_event_info == GithubTriggerEventSource.tag_push:
        if not is_tag_on_branch(
            tag_name=resource_name, branch_name=DEFAULT_BRANCH_NAME
        ):
            return False
        return True
    current_branch = get_current_branch(os.getcwd())
    if current_branch != DEFAULT_BRANCH_NAME:
        return False
    return True


def _is_branch_based_trigger(
    pipeline_trigger_type: GithubPipelineTriggerType,
    github_ref: str,
    manual_trigger_type: Optional[ManualTriggerType],
) -> bool:
    if pipeline_trigger_type == GithubPipelineTriggerType.schedule:
        return True
    if pipeline_trigger_type == GithubPipelineTriggerType.workflow_dispatch:
        return manual_trigger_type in (
            ManualTriggerType.main,
            ManualTriggerType.nightly,
        )
    if pipeline_trigger_type == GithubPipelineTriggerType.push:
        event_source, _ = decode_triggering_event_info(github_ref)
        return event_source == GithubTriggerEventSource.branch_push
    return False


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--github_ref", required=True)
    parser.add_argument(
        "--pipeline_trigger_type",
        choices=[e.name for e in GithubPipelineTriggerType],
        required=True,
    )
    parser.add_argument("--tag_name", nargs="?", default="")
    parser.add_argument(
        "--manual_trigger_type", choices=[e.name for e in ManualTriggerType]
    )
    parser.add_argument("--image_type", choices=[e.name for e in DockerImageType])
    parser.add_argument("--is_test", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_arguments(argv)
    pipeline_trigger_type, image_type = validate_and_extract_general_parameters(
        args.image_type, args.pipeline_trigger_type
    )
    if args.is_test:
        print("Script is working in test mode. Images will not be published")

    manual_trigger_type = None
    if pipeline_trigger_type == GithubPipelineTriggerType.workflow_dispatch:
        manual_trigger_type = validate_and_extract_manual_exec_params(
            args.manual_trigger_type, args.tag_name
        )
    elif pipeline_trigger_type == GithubPipelineTriggerType.workflow_call:
        _require_tag_ref_for_workflow_call(args.github_ref)

    publish_status = get_image_publish_status(args.github_ref, args.is_test)
    if publish_status and _is_branch_based_trigger(
        pipeline_trigger_type, args.github_ref, manual_trigger_type
    ):
        at_tip, head_sha, remote_sha = _check_live_master_tip()
        if not at_tip:
            print(
                f"Warning: skipping {pipeline_trigger_type.name} publish because "
                f"checked-out commit {head_sha} is not the live "
                f"origin/{DEFAULT_BRANCH_NAME} tip ({remote_sha})."
            )
            return

    if pipeline_trigger_type == GithubPipelineTriggerType.workflow_dispatch:
        publish_docker_image_manually(
            manual_trigger_type_param=manual_trigger_type,
            will_image_be_published=publish_status,
            docker_image_type=image_type,
            tag_name=args.tag_name,
        )
    elif pipeline_trigger_type == GithubPipelineTriggerType.push:
        publish_docker_image_on_push(image_type, args.github_ref, publish_status)
    elif pipeline_trigger_type == GithubPipelineTriggerType.workflow_call:
        publish_docker_image_on_workflow_call(
            image_type, args.github_ref, publish_status
        )
    else:
        publish_docker_image_on_schedule(image_type, publish_status)


if __name__ == "__main__":
    main()
