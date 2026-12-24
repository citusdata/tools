"""Docker release policy, Dockerfile release parser, and APT check.

citusdata/citus .github/scripts/check_release_drift.py repeats this rule
to report drift; update it when the rule changes.
"""

from dataclasses import dataclass
import re
import time
from typing import Dict, Iterable, List, Optional, Set, Tuple

import requests

from .common_tool_methods import (
    DEFAULT_ENCODING_FOR_FILE_HANDLING,
    DEFAULT_UNICODE_ERROR_HANDLER,
)
from .common_validations import ParsedCitusTag, parse_citus_source_tag

APT_PACKAGES_INDEX_URL = (
    "https://packagecloud.io/citusdata/community/debian/dists/"
    "trixie/main/binary-amd64/Packages"
)
APT_CHECK_ATTEMPTS = 10
APT_RETRY_INTERVAL_SECONDS = 15
APT_TIMEOUT_SECONDS = 30

DOCKERFILE_VERSION_LINE_PATTERN = re.compile(
    r"^ARG[ \t]+VERSION(?:=|[ \t]|\r?$).*$",
    re.MULTILINE,
)
DOCKERFILE_VERSION_PATTERN = re.compile(
    r"^ARG[ \t]+VERSION=(?P<version>\S+)[ \t]*\r?$",
)
DOCKERFILE_REVISION_LINE_PATTERN = re.compile(
    r"^ENV[ \t]+CITUS_VERSION(?:=|[ \t]|\r?$).*$",
    re.MULTILINE,
)
DOCKERFILE_REVISION_PATTERN = re.compile(
    r"^ENV[ \t]+CITUS_VERSION(?:=|[ \t]+)\$\{VERSION\}\.citus-"
    r"(?P<revision>[1-9]\d*)[ \t]*\r?$",
    re.ASCII,
)


@dataclass(frozen=True)
class CurrentDockerRelease:
    major: int
    minor: int
    patch: int
    package_revision: int
    prerelease: Optional[str] = None

    @property
    def version(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            return f"{base}_{self.prerelease}"
        return base

    @property
    def release_tuple(self) -> Tuple[int, int, int]:
        return (self.major, self.minor, self.patch)


@dataclass(frozen=True)
class ReleaseDecision:
    should_update: bool
    message: str


def parse_dockerfile_version(dockerfile_text: str) -> str:
    """Return the ARG VERSION value from Dockerfile text."""
    version_lines = DOCKERFILE_VERSION_LINE_PATTERN.findall(dockerfile_text)
    if len(version_lines) != 1:
        raise ValueError(
            "Expected exactly one 'ARG VERSION=<major>.<minor>.<patch>' line "
            f"in Dockerfile, found {len(version_lines)}"
        )
    version_match = DOCKERFILE_VERSION_PATTERN.match(version_lines[0])
    if not version_match:
        raise ValueError(
            "Could not find 'ARG VERSION=<major>.<minor>.<patch>' in Dockerfile"
        )
    version = version_match.group("version")
    try:
        parse_citus_source_tag(f"v{version}")
    except ValueError as err:
        raise ValueError(
            f"Invalid 'ARG VERSION={version}' in Dockerfile: "
            "expected <major>.<minor>.<patch> with optional -betaN or -rcN."
        ) from err
    return version


def parse_dockerfile_release(dockerfile_text: str) -> tuple[str, int]:
    """Return (ARG VERSION value, package revision) from Dockerfile text."""
    version = parse_dockerfile_version(dockerfile_text)

    revision_lines = DOCKERFILE_REVISION_LINE_PATTERN.findall(dockerfile_text)
    if len(revision_lines) != 1:
        raise ValueError(
            "Expected exactly one 'ENV CITUS_VERSION=${VERSION}.citus-<N>' line "
            f"in Dockerfile, found {len(revision_lines)}"
        )
    revision_match = DOCKERFILE_REVISION_PATTERN.match(revision_lines[0])
    if not revision_match:
        raise ValueError(
            "Could not find 'ENV CITUS_VERSION=${VERSION}.citus-<N>' "
            "(with positive integer N) in Dockerfile"
        )
    return version, int(revision_match.group("revision"))


def read_current_docker_release(dockerfile_path: str) -> CurrentDockerRelease:
    with open(
        dockerfile_path,
        encoding=DEFAULT_ENCODING_FOR_FILE_HANDLING,
        errors=DEFAULT_UNICODE_ERROR_HANDLER,
    ) as reader:
        content = reader.read()

    try:
        version, package_revision = parse_dockerfile_release(content)
    except ValueError as err:
        raise ValueError(f"{err} ({dockerfile_path})") from err

    parsed = parse_citus_source_tag(f"v{version}")
    return CurrentDockerRelease(
        major=parsed.major,
        minor=parsed.minor,
        patch=parsed.patch,
        package_revision=package_revision,
        prerelease=parsed.prerelease,
    )


def _decide_same_line_release(
    current: CurrentDockerRelease,
    target: ParsedCitusTag,
    target_revision: int,
    force_docker: bool,
) -> ReleaseDecision:
    if target.release_tuple < current.release_tuple:
        raise ValueError(
            f"Cannot move Docker backwards from {current.version} to "
            f"{target.version}."
        )

    # Allow upgrading a prerelease (e.g. 15.0.0_beta1) to the matching final release.
    if target.release_tuple == current.release_tuple and current.prerelease is None:
        if target_revision < current.package_revision:
            raise ValueError(
                f"Cannot move Docker backwards from {current.version} package "
                f"revision {current.package_revision} to revision "
                f"{target_revision}."
            )
        if target_revision == current.package_revision:
            return ReleaseDecision(
                False,
                f"Skipping Docker update: Docker is already at Citus "
                f"{current.version} package revision {current.package_revision}.",
            )
        return ReleaseDecision(
            True,
            f"Updating Docker for Citus {target.version} package revision "
            f"{target_revision} (was revision {current.package_revision}).",
        )

    if target.patch == 0:
        return ReleaseDecision(
            True,
            f"Updating Docker for Citus {target.version} package revision "
            f"{target_revision} on Citus {current.major}.x.",
        )

    if force_docker:
        return ReleaseDecision(
            True,
            f"Updating Docker for patch release {target.source_tag} package "
            f"revision {target_revision} because --force_docker is set.",
        )
    return ReleaseDecision(
        False,
        f"Skipping Docker update for patch release {target.source_tag} on "
        f"Citus {current.major}.x; re-run with --force_docker to publish it.",
    )


def decide_docker_release(
    current: CurrentDockerRelease,
    target: ParsedCitusTag,
    target_revision: int,
    force_docker: bool = False,
) -> ReleaseDecision:
    if target.prerelease is not None:
        if force_docker:
            raise ValueError(
                "Cannot force a Docker update for prerelease tag "
                f"{target.source_tag}."
            )
        return ReleaseDecision(
            False,
            f"Skipping Docker update for prerelease tag {target.source_tag}.",
        )

    if target.major > current.major:
        raise ValueError(
            f"Cannot update Docker from Citus {current.major}.x to "
            f"{target.source_tag}: move docker to the new Citus line with a "
            "manual PR first."
        )

    if target.major < current.major:
        if force_docker:
            raise ValueError(
                f"Cannot force a Docker update for older Citus line "
                f"{target.source_tag}; current Docker line is "
                f"Citus {current.major}.x."
            )
        return ReleaseDecision(
            False,
            f"Skipping Docker update for older Citus line {target.source_tag}; "
            f"current Docker line is Citus {current.major}.x.",
        )

    return _decide_same_line_release(current, target, target_revision, force_docker)


def _parse_package_block(block: str) -> Tuple[Optional[str], Optional[str]]:
    """Extract (Package, Version) from one Debian Packages index block."""
    package_name = None
    package_version = None
    for line in block.splitlines():
        if line.startswith("Package:"):
            package_name = line.split(":", 1)[1].strip()
        elif line.startswith("Version:"):
            package_version = line.split(":", 1)[1].strip()
    return package_name, package_version


def parse_apt_packages_index(index_text: str) -> Dict[str, Set[str]]:
    packages: Dict[str, Set[str]] = {}
    for block in index_text.replace("\r\n", "\n").split("\n\n"):
        package_name, package_version = _parse_package_block(block)
        if package_name and package_version:
            packages.setdefault(package_name, set()).add(package_version)
    return packages


def required_apt_packages(
    target: ParsedCitusTag,
    package_revision: int,
    postgres_majors: Iterable[str],
) -> List[Tuple[str, str]]:
    expected_version = f"{target.debian_version}.citus-{package_revision}"
    return [
        (f"postgresql-{pg_major}-citus-{target.minor_version}", expected_version)
        for pg_major in postgres_majors
    ]


def find_missing_apt_packages(
    required_packages: List[Tuple[str, str]],
    timeout_seconds: int = APT_TIMEOUT_SECONDS,
) -> List[str]:
    response = requests.get(APT_PACKAGES_INDEX_URL, timeout=timeout_seconds)
    response.raise_for_status()
    available = parse_apt_packages_index(response.text)
    return [
        f"{package_name}={expected_version}"
        for package_name, expected_version in required_packages
        if expected_version not in available.get(package_name, set())
    ]


def verify_apt_packages_published(
    required_packages: List[Tuple[str, str]],
    attempts: int = APT_CHECK_ATTEMPTS,
    retry_interval_seconds: int = APT_RETRY_INTERVAL_SECONDS,
    timeout_seconds: int = APT_TIMEOUT_SECONDS,
) -> None:
    """Wait until every required Debian package is in the packagecloud APT index."""
    last_error = "APT check did not run (attempts must be at least 1)."
    for attempt in range(1, attempts + 1):
        try:
            missing = find_missing_apt_packages(
                required_packages,
                timeout_seconds=timeout_seconds,
            )
        except requests.RequestException as exc:
            last_error = f"Failed to query packagecloud APT index: {exc}"
        else:
            if not missing:
                return
            last_error = (
                "Required Debian packages are not yet in packagecloud APT "
                f"index: {', '.join(missing)}"
            )
        if attempt < attempts:
            print(
                f"Attempt {attempt}/{attempts}: {last_error}. "
                f"Retrying in {retry_interval_seconds}s..."
            )
            time.sleep(retry_interval_seconds)

    raise RuntimeError(last_error)
