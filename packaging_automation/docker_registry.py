"""Live remote branch tip and Docker Hub image inspection helpers."""

import json
from pathlib import Path
import re
import subprocess
import time
from typing import List, Optional, Tuple, Union

from .common_validations import parse_citus_source_tag

GIT_TIMEOUT_SECONDS = 60
INSPECT_MAX_ATTEMPTS = 3
INSPECT_RETRY_DELAY_SECONDS = 2
INSPECT_TIMEOUT_SECONDS = 30

CITUS_ENV_VERSION_PATTERN = re.compile(
    r"^(?P<version>.+)\.citus-(?P<revision>[1-9]\d*)$",
    re.ASCII,
)
FATAL_REGISTRY_ERROR_MARKERS = (
    "unauthorized",
    "denied",
    "forbidden",
    "toomanyrequests",
    "429",
)

DockerImageRelease = Tuple[str, Optional[int]]


def is_published_release_newer(
    published: DockerImageRelease,
    candidate: DockerImageRelease,
) -> bool:
    pub_version, pub_revision = published
    cand_version, cand_revision = candidate
    pub_parsed = parse_citus_source_tag(f"v{pub_version}")
    cand_parsed = parse_citus_source_tag(f"v{cand_version}")

    pub_version_key = (pub_parsed.release_tuple, pub_parsed.prerelease is None)
    cand_version_key = (cand_parsed.release_tuple, cand_parsed.prerelease is None)
    if pub_version_key != cand_version_key:
        return pub_version_key > cand_version_key

    if (pub_revision is None) != (cand_revision is None):
        raise ValueError(
            f"Cannot compare published release {published} "
            f"with Dockerfile release {candidate}."
        )
    if pub_revision is None or cand_revision is None:
        return False
    return pub_revision > cand_revision


def _run_git(repo_dir: Union[str, Path], args: List[str], action: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as err:
        raise RuntimeError(f"Failed to {action}: {err}") from err

    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
        raise RuntimeError(f"Failed to {action}: {detail}")
    return result.stdout


def resolve_head_commit(repo_dir: Union[str, Path]) -> str:
    """Read the local HEAD commit SHA in repo_dir."""
    sha = _run_git(
        repo_dir,
        ["rev-parse", "--verify", "HEAD^{commit}"],
        f"resolve local HEAD commit in '{repo_dir}'",
    ).strip()
    if not sha:
        raise RuntimeError(f"Empty HEAD commit SHA in '{repo_dir}'.")
    return sha


def resolve_remote_branch_head(
    repo_dir: Union[str, Path], branch: str = "master"
) -> str:
    """Read the live commit SHA of refs/heads/<branch> on origin."""
    target_ref = f"refs/heads/{branch}"
    stdout = _run_git(
        repo_dir,
        ["ls-remote", "--heads", "origin", target_ref],
        f"query live origin branch '{branch}'",
    )
    matches = []
    for line in stdout.splitlines():
        parts = line.strip().split("\t", 1)
        if len(parts) == 2 and parts[1] == target_ref and parts[0].strip():
            matches.append(parts[0].strip())

    if len(matches) != 1:
        raise RuntimeError(
            f"Could not resolve live remote branch '{target_ref}' on origin "
            f"(found {len(matches)} matching ref(s))."
        )
    return matches[0]


def _is_fatal_registry_error(error_output: str) -> bool:
    lowered = error_output.lower()
    return any(marker in lowered for marker in FATAL_REGISTRY_ERROR_MARKERS)


def _is_not_found_error(image_ref: str, error_output: str) -> bool:
    lowered = error_output.lower()
    if _is_fatal_registry_error(lowered):
        return False
    if "manifest unknown" in lowered:
        return True
    last_segment = image_ref.rsplit("/", 1)[-1]
    if ":" in last_segment and "@" not in last_segment:
        tag = last_segment.rsplit(":", 1)[1].lower()
        return bool(tag) and f":{tag}: not found" in lowered
    return False


def _parse_inspect_payload(payload: object, image_ref: str) -> DockerImageRelease:
    if not isinstance(payload, dict):
        raise ValueError(
            f"Unexpected image inspect payload for '{image_ref}': expected JSON object."
        )
    config = payload.get("config")
    # Multi-platform indexes map platform names to configs; ignore attestation entries.
    if not isinstance(config, dict) and isinstance(payload.get("linux/amd64"), dict):
        config = payload["linux/amd64"].get("config")
    if not isinstance(config, dict):
        raise ValueError(
            f"Could not find linux/amd64 image config in inspect output for '{image_ref}'."
        )

    raw_env = config.get("Env")
    if raw_env is not None and not isinstance(raw_env, list):
        raise ValueError(f"Invalid Env field in image config for '{image_ref}'.")
    for entry in reversed(raw_env or []):
        if isinstance(entry, str) and entry.startswith("CITUS_VERSION="):
            raw_citus = entry.split("=", 1)[1]
            match = CITUS_ENV_VERSION_PATTERN.fullmatch(raw_citus)
            if not match:
                raise ValueError(
                    f"Invalid CITUS_VERSION '{raw_citus}' in image '{image_ref}'."
                )
            parsed = parse_citus_source_tag(f"v{match.group('version')}")
            return parsed.version, int(match.group("revision"))

    labels = config.get("Labels")
    if labels is not None and not isinstance(labels, dict):
        raise ValueError(f"Invalid Labels field in image config for '{image_ref}'.")
    label_version = (labels or {}).get("org.label-schema.version")
    if isinstance(label_version, str) and label_version.endswith("-alpine"):
        parsed = parse_citus_source_tag(f"v{label_version[: -len('-alpine')]}")
        return parsed.version, None

    raise ValueError(
        f"Could not parse Citus release from image config for '{image_ref}'."
    )


def inspect_published_release(image_ref: str) -> Optional[DockerImageRelease]:
    """Read (Citus version, package revision) published for image_ref on Docker Hub.

    Returns None only when the registry reports the tag as missing. Retries
    non-fatal errors and raises on auth, rate-limit, or parse errors.
    """
    command = [
        "docker",
        "buildx",
        "imagetools",
        "inspect",
        image_ref,
        "--format",
        "{{json .Image}}",
    ]
    last_error = ""
    for attempt in range(1, INSPECT_MAX_ATTEMPTS + 1):
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,
                timeout=INSPECT_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            last_error = f"timed out after {INSPECT_TIMEOUT_SECONDS}s"
        except OSError as err:
            raise RuntimeError(
                f"Failed to run docker buildx imagetools inspect for "
                f"'{image_ref}': {err}"
            ) from err
        else:
            if result.returncode == 0:
                try:
                    payload = json.loads(result.stdout)
                except json.JSONDecodeError as err:
                    raise ValueError(
                        f"Invalid JSON from imagetools inspect for '{image_ref}': {err}"
                    ) from err
                return _parse_inspect_payload(payload, image_ref)

            error_output = "\n".join(
                filter(None, (result.stderr, result.stdout))
            ).strip()
            if _is_not_found_error(image_ref, error_output):
                return None
            last_error = error_output or f"exit {result.returncode}"
            if _is_fatal_registry_error(error_output):
                break

        if attempt < INSPECT_MAX_ATTEMPTS:
            time.sleep(INSPECT_RETRY_DELAY_SECONDS)

    raise RuntimeError(f"Failed to inspect published image '{image_ref}': {last_error}")
