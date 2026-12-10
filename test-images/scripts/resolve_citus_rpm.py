import re
import sys

# These bindings belong to the distribution's system Python, not the CI venv.
import dnf  # pylint: disable=import-error
import rpm  # pylint: disable=import-error

CITUS_REPOSITORY = "citusdata_community"
CITUS_METADATA_KEY = "E6FFC1A8E2561FC004D1847F56F4FA441530DF18"


class CitusMetadataKeyImport:
    def _confirm(self, _keyid, _userid, fingerprint, _url, _timestamp):
        return fingerprint.replace(" ", "").upper() == CITUS_METADATA_KEY


def resolve_package(name, product, suffix):
    arch = rpm.expandMacro("%{_arch}")
    base = dnf.Base()
    base.conf.read()
    base.conf.substitutions.update_from_etc(
        base.conf.installroot, varsdir=base.conf.varsdir
    )
    base.read_all_repos()
    citus_enabled = False
    for repo in base.repos.iter_enabled():
        if repo.id != CITUS_REPOSITORY:
            repo.disable()
            continue
        repo.skip_if_unavailable = False
        repo.metadata_expire = 0
        if repo.id == CITUS_REPOSITORY:
            repo.repo_gpgcheck = True
            # DNF exposes its repository key-import callback through this hook.
            # pylint: disable-next=protected-access
            repo._set_key_import(CitusMetadataKeyImport())
            citus_enabled = True
    if not citus_enabled:
        sys.exit(f"Enabled signed Citus repository required: {CITUS_REPOSITORY}")
    base.fill_sack(load_system_repo=False)
    print(f"Verified signed metadata for {CITUS_REPOSITORY}", file=sys.stderr)
    packages = (
        base.sack.query().available().filter(name=name, reponame=CITUS_REPOSITORY)
    )

    best_package = None
    best_label = ("0", "", "")
    for package in packages:
        if (
            package.name != name
            or package.arch not in (arch, "noarch")
            or package.version != product + ".citus"
            or not re.match(r"^[0-9]+\." + re.escape(suffix) + r"$", package.release)
        ):
            continue
        label = (str(package.epoch or "0"), package.version, package.release)
        if best_package is None or rpm.labelCompare(label, best_label) > 0:
            best_label = label
            best_package = package
    if best_package is None:
        sys.exit("No published package matches " + name + " " + product)
    package = best_package
    return f"{package.epoch or '0'}:{package.version}-{package.release}.{package.arch}"


if __name__ == "__main__":
    print(resolve_package(*sys.argv[1:]))
