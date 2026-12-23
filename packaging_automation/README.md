## Python Environment Installation

Before using these scripts, make sure Python 3.10 through 3.14 is installed.
See `packaging_automation/requirements.in` for dependency version constraints.

### Clone Tools Repository

git clone https://github.com/citusdata/tools.git

Enter 'tools' directory

``` console
cd tools
```

### Install Required Python Libraries

Verify pip installation

``` console
python -m pip --version
```

Output should be like following

``` console
pip 22.0.2 from /usr/lib/python3/dist-packages/pip (python 3.10)
```

If you get error, you should first install pip

``` console
sudo apt install python3-pip
```

Install the required libraries to execute the script

``` console
python -m pip install -r packaging_automation/requirements.txt
```

If all the steps above completed successfully , you are ready for script execution

Debian 11 (Bullseye) is no longer supported after Debian LTS ended on 2026-08-31.
Use Bookworm or Trixie instead. Already-published packages remain available.

# **Prepare Release **

prepare-release.py script performs the pre-packaging configurations in citus/citus-enterprise projects.

## Script Usage

Script can be used for either major release (i.e. third digit of release is '0' e.g. 10.1.0)  or patch release (i.e.
third digit of release is other than '0' e.g. 10.0.4).

### Available flags

**--gh_token:** Personal access token that is authorized to commit citus/citus-enterprise projects. (Required)

**--prj_name:** Project to be released. Allowed values 'citus' and 'citus-enterprise (Required)

**--prj_ver:** Upcoming version to be used for release. should include three level of digits separated by dots, e.g:
10.0.1
(Required)

**--main_branch:** Branch to be used as base to be used for configuration changes. There is no need for base scenario.
This flag can be used for testing purposes. If not used, default branch value is used; i.e. for 'citus' 'master, for '
citus-enterprise' 'enterprise-master'

**--is_test:** If used, branches would not be pushed remote repository and created release branches would be prefixed
with 'test'. Default value is False

**--cherry_pick_enabled:** Available only for patch release. If used, --earliest_pr_date flag also should be used.Gets
all PR's with 'backport' label created after earliest_pr_date

**--earliest_pr_date:** Used with --cherry-pick-enabled flag. Date format is 'Y.m.d' e.g 2012.01.21. PR's merged after
this date would be listed and cherry-picked.

**--schema_version:** Available only for patch release. If used, schema version in citus.control file would be updated.

### Example Usage

#### Major

``` console
python -m  packaging_automation.prepare_release --gh_token <your-personal-token> --prj_name citus --prj_ver 10.1.0
```

#### Patch

``` console
python -m  packaging_automation.prepare_release --gh_token <your-personal-token> --prj_name citus-enterprise --prj_ver 10.0.4 --schema_version 10.0-5
```

## Update Package Properties 
Update package properties script updates debian and redhat package configuration files in place.

## Script Usage

Script can be used in projects following: citus, citus-enterprise, pg-auto-failover, pg-auto-failover-enterprise

## Available flags

**--prj_name:** Project to be released. Allowed values 'citus' and 'citus-enterprise (Required)

**--tag_name:** Tag to be used for release. Must have three digit groups
separated by dots starting with v, e.g. v10.0.1. (Required)

**--fancy_ver_no:** If not set default is 1 and fancy versioning is disabled. If set and greater than 1, fancy is enabled

**--email:** Email to be printed in changelogs (Required)

**--name:** Name to be printed in changelogs (Required)

**--date:** Date to be printed in changelogs

**--exec_path:** Path to the packaging checkout to update in place. (Required)

**--changelog_entry:** Optional custom changelog entry text.

### Example Usage

```console
python -m packaging_automation.update_package_properties \
              --prj_name "${PRJ_NAME}" --tag_name ${{ github.event.inputs.tag_name }} \
              --email ${{ github.event.inputs.microsoft_email }} \
              --name ${{ github.event.inputs.name }} \
              --exec_path "$(pwd)"
```


## Update Docker

Update docker script updates the Dockerfiles, `docker-compose.yml`, and
`CHANGELOG.md` in the docker repository for a Citus or PostgreSQL release.

## Script Usage

The default PostgreSQL major is preserved from the existing root `Dockerfile`.
Supported PostgreSQL versions are read dynamically from `pkgvars`.

### Available flags

**--prj_ver:** Citus version to write directly, e.g. `16.0.0` when moving
Docker to a new major release. Mutually exclusive with `--source_tag` and
`--render_only`.

**--source_tag:** Citus git tag to release, e.g. `v15.1.0`. Applies the Docker
release rule (see `packaging_automation/docker_release_policy.py`) and checks
that the exact Debian packages exist in packagecloud before editing files.
Mutually exclusive with `--prj_ver` and `--render_only`.

**--render_only:** Re-render Dockerfiles from templates and `pkgvars` keeping
the current `ARG VERSION` and package revision in `Dockerfile`. Does not edit
`CHANGELOG.md` or run the release rule. Mutually exclusive with `--prj_ver` and
`--source_tag`.

**--package-revision:** Positive package revision for the requested Citus
version (default: `1`). For example, `--source_tag v15.0.0 --package-revision 2`
generates Debian images pinned to `15.0.0.citus-2`. Alpine builds from the
source tag and installs all SQL upgrade and downgrade scripts. Cannot be used
with `--render_only`.

**--force_docker:** Also update Docker for a patch release on the current Docker
line (see `packaging_automation/docker_release_policy.py`). Accepts a bare flag
or `true`/`false` (default: `false`). Only valid with `--source_tag`. (Optional)

**--exec_path:** Path to the docker repository checkout to update in place.
(Required)

### Example

#### Automated update in CI

```console
python -m packaging_automation.update_docker \
  --source_tag v15.1.0 \
  --package-revision 1 \
  --exec_path "$(pwd)"
```

#### Move Docker to a new major release

```console
python -m packaging_automation.update_docker \
  --prj_ver 16.0.0 \
  --exec_path "$(pwd)"
```

#### Re-render Dockerfiles after a PostgreSQL minor bump in pkgvars

```console
python -m packaging_automation.update_docker \
  --exec_path "$(pwd)" \
  --render_only
```

## Update Pgxn

Update pgxn script updates `META.json` and `pkgvars` in place for the `pgxn-citus` branch
in the packaging repo.

## Script Usage

Script can be used for Citus version upgrades.

### Available flags

**--prj_ver:** Upcoming Citus version to release, e.g. `15.0.0`. (Required)

**--pg_min_major:** Minimum PostgreSQL major version for `META.json`
(integer >= 10). (Required)

**--exec_path:** Path to the packaging checkout to update in place. (Required)

### Example

``` console
python -m packaging_automation.update_pgxn \
  --prj_ver 15.0.0 \
  --pg_min_major 17 \
  --exec_path "$(pwd)"
```

## Upload to package cloud 
This script uploads built deb and rpm packages. 

## Script usage
This script uploads all the rpm and deb packages from given directory into package cloud,if  current branch equals to main branch . 

### Available flags

**--platform:** Target distribution platform, e.g. `debian/trixie` or `el/9`.
(Required)

**--package_cloud_api_token:** Token required to get authorization from package cloud to upload (Required)

**--repository_name:** Packagecloud repository name to upload Available repos: "sample","citusdata/enterprise","citusdata/community","citusdata/community-nightlies","citusdata/enterprise-nightlies","citusdata/azure" (Required)

**--output_file_path:** Directory that contains deb and rpm files (Required)

**--current_branch:** Current branch that the pipeline is working on (Required)

**--main_branch:** Main branch that is the script to be executed (Required)

**--skip_existing:** Skip files that packagecloud reports as already uploaded
instead of failing, so a release upload can be safely re-run. (Optional)

### Example

``` console
 python -m  tools.packaging_automation.upload_to_package_cloud \
          --platform ${{ matrix.platform }} \
          --package_cloud_api_token ${{ secrets.PACKAGE_CLOUD_API_TOKEN }} \
          --repository_name "${PACKAGE_CLOUD_REPO_NAME}" \
          --output_file_path "$(pwd)/packages" \
          --current_branch all-citus \
          --main_branch ${MAIN_BRANCH}
```

## Publish Docker

This script builds and publishes Citus Docker images from a checkout of the
docker repository. For release tag runs (tag `push`, `workflow_call`, and
manual `tags`), it requires a stable release tag like `v15.1.0` and verifies
that the checked-out root `Dockerfile` and each target image's own Dockerfile
have the same `ARG VERSION` as the tag (newer commits that only bump the
package revision still match).

Docker Hub follows the live tip of `master` (`origin/master`):

- Branch-based publishes (branch push, `workflow_call` from the push workflow,
  `schedule`, manual `main`, and manual `nightly`) check the live remote
  `master` tip before building. If `HEAD` is older than the live tip, the run
  prints a warning and exits 0 without building or pushing.
- Tag-based publishes (hand-pushed git tag or manual `tags`) write `X`, `X.Y`,
  and `X.Y.Z` when `HEAD` is the live `master` tip. On an older commit, they
  never write `X` or `X.Y`, and write the exact `X.Y.Z` tag only if it is
  missing on Docker Hub or holds an older release. An image whose tag already
  holds the same release is skipped, and a newer release fails the run.
- Re-running an already published older release does nothing. Refreshing it, for
  example for a base image fix, needs a new package revision. Alpine images have
  no package revision, so they can only be refreshed from the live `master` tip.
- These checks are only safe when the calling workflow holds one lock per image
  type across all publish workflows, as `citusdata/docker` does.
- Moving tags from the live `master` tip are always pushed. To roll back Docker
  Hub to an older release, merge a normal reviewed PR on `citusdata/docker`
  `master` that puts the older version back; there is no override flag.
- Versioned tags keep the PostgreSQL minor version they were released with; a
  PostgreSQL minor bump alone does not count as versioned tag drift.
- PR branches and `--is_test` runs never query `origin` or Docker Hub.
- Do not hand-push new `v*` tags onto docker commits from before this change,
  because GitHub runs the workflow file from the tagged commit.

### Available flags

**--github_ref:** Git ref being built, such as `refs/heads/master` or
`refs/tags/v15.1.0`. (Required)

**--pipeline_trigger_type:** Trigger source. Choices: `push`, `schedule`,
`workflow_dispatch`, `workflow_call`. For `workflow_call`, `--github_ref` must
be a `refs/tags/<tag>` ref. (Required)

**--manual_trigger_type:** Required when `--pipeline_trigger_type` is
`workflow_dispatch`. Choices: `main`, `tags`, `nightly`.

**--tag_name:** Release tag such as `v15.1.0`. Required when
`--manual_trigger_type` is `tags`; must not be set for `main` or `nightly`.

**--image_type:** Image variant to build (`latest`, `alpine`, `nightly`,
`postgres_17`, `postgres_18`, `postgres_19`). When omitted, builds all regular
variants. (Optional)

**--is_test:** Build without pushing images to the registry. (Optional)

### Example

```console
python -m tools.packaging_automation.publish_docker \
  --pipeline_trigger_type workflow_call \
  --github_ref "refs/tags/v15.1.0" \
  --image_type postgres_18
```
