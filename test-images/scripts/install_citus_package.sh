#!/bin/bash
set -euo pipefail

manager=$1
package=$2
product=$3
revision=$4
shift 4

case "$manager" in
    apt)
        status=0
        metadata=$(LC_ALL=C apt-get -o APT::Update::Error-Mode=any update 2>&1) || status=$?
        printf '%s\n' "$metadata"
        [ "$status" = 0 ] || exit "$status"
        # Older APT can report success while retaining stale indexes.
        if grep -Eq '^(W: Failed to fetch|W: Some index files failed|E:)' <<< "$metadata"; then
            echo "APT metadata refresh failed; refusing stale candidates" >&2
            exit 1
        fi
        if [ "$revision" = latest ]; then
            versions=$(apt-cache madison "$package:$(dpkg --print-architecture)")
            resolved=
            while IFS='|' read -r _ version _; do
                version=${version//[[:space:]]/}
                case "$version" in
                    "$product".citus-*) ;;
                    *) continue ;;
                esac
                candidate_revision=${version#"$product".citus-}
                [[ "$candidate_revision" =~ ^[0-9]+$ ]] || continue
                if [ -z "$resolved" ] || dpkg --compare-versions "$version" gt "$resolved"; then
                    resolved=$version
                fi
            done <<< "$versions"
        else
            resolved=$product.citus-$revision
        fi
        [ -n "$resolved" ] || { echo "No published package matches $package $product" >&2; exit 1; }
        echo "Resolved Citus package: $package=$resolved"
        apt-get install -y "$package=$resolved" "$@"
        installed=$(dpkg-query -W -f='${Version}' "$package")
        ;;
    rpm)
        suffix=$1
        shift
        if [ "$revision" = latest ]; then
            # Use the package manager's own sack and RPM ordering, including on
            # legacy yum images whose system Python is still Python 2.
            python=
            for candidate in /usr/libexec/platform-python /usr/bin/python3 /usr/bin/python; do
                if [ -x "$candidate" ]; then
                    python=$candidate
                    break
                fi
            done
            [ -n "$python" ] || { echo "No system Python for RPM metadata" >&2; exit 1; }
            resolved=$("$python" "$(dirname "$0")/resolve_citus_rpm.py" "$package" "$product" "$suffix")
        else
            resolved=0:$product.citus-$revision.$suffix.$(rpm --eval '%{_arch}')
        fi
        echo "Resolved Citus package: $package-$resolved"
        yum install -y "$package-$resolved" "$@"
        installed=$(rpm -q --qf '%{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}' "$package")
        ;;
    *)
        echo "Unsupported package manager: $manager" >&2
        exit 1
        ;;
esac

echo "Installed Citus package: $package $installed"
[ "$installed" = "$resolved" ] || {
    echo "Installed package mismatch: expected $resolved, got $installed" >&2
    exit 1
}
