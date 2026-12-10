# Tools

Tools and configuration common to multiple Citus Data projects.

Guides for getting things done, programming well, and programming in style.

* [OS Packaging](/packaging)
* [Travis CI](/travis)
* [Uncrustify Formatter](/uncrustify)

## Downstream package tests

`python -m packaging_automation.test_citus_package` builds the APT/RPM
`test-images` for the requested Citus product version, PostgreSQL version and OS.
The `citus-package-tests` workflow's five images (Debian bookworm, Ubuntu
jammy/noble, AlmaLinux 9 and Oracle Linux 9) install the latest **published
package revision of that exact product version**: requesting `15.0.0` can
select `15.0.0.citus-2`, but
never `15.0.1`. Selection uses the configured distribution repositories, native
package-version ordering and the image's architecture. Missing candidates and
metadata errors fail the build; the resolved and installed versions are logged
and checked for equality. HLL and TopN pins are unchanged.
Latest RPM revision resolution requires signed metadata from the Citus
repository, trusts its pinned metadata key, and excludes other repositories
from Citus version selection. This policy is invocation-local; repository files and unrelated
repositories' signature settings are unchanged.

Direct image builds can still use `--build-arg FANCY=1` (or another explicit
revision) to retain the old exact-revision installation behavior.
Other legacy/direct-CLI images retain their existing defaults.
AlmaLinux 10 packaging builders are separately limited to PostgreSQL 19;
the existing AlmaLinux 8/9 and Oracle Linux platform mappings are unchanged.
Alpine is not a downstream package-test platform: its separate image-publishing
templates build from source and are not changed by this selection policy.

## License

Copyright © 2016–2017 Citus Data, Inc.
