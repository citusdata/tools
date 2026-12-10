from dataclasses import dataclass
import re
from typing import Optional, Tuple

import string_utils
from parameters_validation import parameter_validation

CITUS_MINOR_VERSION_PATTERN = r"\d{1,2}\.\d{1,2}"
CITUS_PATCH_VERSION_PATTERN = CITUS_MINOR_VERSION_PATTERN + r"\.\d{1,2}"
CITUS_SOURCE_TAG_PATTERN = re.compile(
    r"^v(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:[-_](?P<prerelease>(?:beta|rc)(?:\.?\d+)?))?$",
    re.ASCII,
)


@dataclass(frozen=True)
class ParsedCitusTag:
    source_tag: str
    major: int
    minor: int
    patch: int
    prerelease: Optional[str] = None

    @property
    def version(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            return f"{base}_{self.prerelease}"
        return base

    @property
    def debian_version(self) -> str:
        return self.version.replace("_", "-")

    @property
    def minor_version(self) -> str:
        return f"{self.major}.{self.minor}"

    @property
    def release_tuple(self) -> Tuple[int, int, int]:
        return (self.major, self.minor, self.patch)


def parse_citus_source_tag(source_tag: str) -> ParsedCitusTag:
    """Parse a Citus git tag such as v15.1.0 or v15.0.0_beta1."""
    if not source_tag:
        raise ValueError("source_tag must be non-empty")
    match = CITUS_SOURCE_TAG_PATTERN.fullmatch(source_tag)
    if not match:
        raise ValueError(
            f"Invalid Citus source tag '{source_tag}'. "
            "Expected format like v15.1.0 or v15.0.0_beta1."
        )
    return ParsedCitusTag(
        source_tag=source_tag,
        major=int(match.group("major")),
        minor=int(match.group("minor")),
        patch=int(match.group("patch")),
        prerelease=match.group("prerelease"),
    )


@parameter_validation
def is_version(version: str):
    if not version:
        raise ValueError("version should be non-empty and should not be None")
    if not re.match(CITUS_PATCH_VERSION_PATTERN, version):
        raise ValueError(
            "version should include three level of digits separated by dots, e.g: 10.0.1"
        )


@parameter_validation
def is_tag(tag: str):
    if not tag:
        raise ValueError("tag should be non-empty and should not be None")
    if not re.match(f"v{CITUS_PATCH_VERSION_PATTERN}", tag):
        raise ValueError(
            "tag should start with 'v' and should include three level of digits separated by dots, e.g: v10.0.1"
        )


@parameter_validation
def is_email(email: str):
    if not string_utils.is_email(email):
        raise ValueError("Parameter is not in email format")
