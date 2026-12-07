from __future__ import print_function

import re
import sys

# These bindings belong to the distribution's system Python, not the CI venv.
import rpm  # pylint: disable=import-error


def resolve_package(name, product, suffix):
    arch = rpm.expandMacro("%{_arch}")
    try:
        import dnf  # pylint: disable=import-outside-toplevel
    except ImportError:
        import yum  # pylint: disable=import-outside-toplevel

        base = yum.YumBase()
        for repo in base.repos.listEnabled():
            repo.skip_if_unavailable = False
            repo.metadata_expire = 0
        base.doSackSetup()
        packages = base.pkgSack.returnPackages(patterns=[name])
    else:
        base = dnf.Base()
        base.conf.read()
        base.conf.substitutions.update_from_etc(
            base.conf.installroot, varsdir=base.conf.varsdir
        )
        base.read_all_repos()
        for repo in base.repos.iter_enabled():
            repo.skip_if_unavailable = False
            repo.metadata_expire = 0
        base.fill_sack(load_system_repo=False)
        packages = base.sack.query().available().filter(name=name)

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
    # Keep this resolver executable by legacy yum's system Python 2.
    return "%s:%s-%s.%s" % (  # pylint: disable=consider-using-f-string
        package.epoch or "0",
        package.version,
        package.release,
        package.arch,
    )


if __name__ == "__main__":
    print(resolve_package(*sys.argv[1:]))
