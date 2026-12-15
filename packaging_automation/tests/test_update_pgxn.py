import json
import os
import subprocess

import pytest

from ..update_pgxn import main


def _parse_pkgvars(path):
    entries = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            entries[key] = value
    return entries


def _git(repo_dir, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo_dir, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _create_pgxn_checkout(tmp_path):
    (tmp_path / "META.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "pkgvars").write_text("pkglatest=14.0.0\n", encoding="utf-8")
    _git(tmp_path, "init", "-b", "pgxn-citus")
    _git(tmp_path, "config", "user.email", "release@citusdata.com")
    _git(tmp_path, "config", "user.name", "Release Bot")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "initial")
    return tmp_path


def test_updates_pgxn_files_in_place_without_git_or_token(tmp_path):
    repo = _create_pgxn_checkout(tmp_path)
    original_cwd = os.getcwd()
    before_head = _git(repo, "rev-parse", "HEAD")

    main(
        [
            "--prj_ver",
            "15.1.0",
            "--pg_min_major",
            "17",
            "--exec_path",
            str(repo),
        ]
    )

    assert os.getcwd() == original_cwd
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "pgxn-citus"
    assert _git(repo, "rev-parse", "HEAD") == before_head

    meta = json.loads((repo / "META.json").read_text(encoding="utf-8"))
    assert meta["version"] == "15.1.0"
    assert meta["provides"]["citus"]["version"] == "15.1.0"
    assert meta["prereqs"]["runtime"]["requires"]["PostgreSQL"] == "17.0.0"
    assert _parse_pkgvars(repo / "pkgvars") == {
        "pkgname": "citus",
        "pkgdesc": "'Citus (Open-Source)'",
        "pkglatest": "15.1.0",
    }


def test_update_pgxn_requires_pg_min_major(tmp_path, capsys):
    repo = _create_pgxn_checkout(tmp_path)
    meta_before = (repo / "META.json").read_text(encoding="utf-8")
    pkgvars_before = (repo / "pkgvars").read_text(encoding="utf-8")

    with pytest.raises(SystemExit) as missing_exit:
        main(["--prj_ver", "15.1.0", "--exec_path", str(repo)])

    assert missing_exit.value.code != 0
    assert "--pg_min_major" in capsys.readouterr().err
    assert (repo / "META.json").read_text(encoding="utf-8") == meta_before
    assert (repo / "pkgvars").read_text(encoding="utf-8") == pkgvars_before


def test_update_pgxn_rejects_prerelease_and_invalid_pg_min_major(tmp_path, capsys):
    repo = _create_pgxn_checkout(tmp_path)
    meta_before = (repo / "META.json").read_text(encoding="utf-8")
    pkgvars_before = (repo / "pkgvars").read_text(encoding="utf-8")

    with pytest.raises(SystemExit) as prerelease_exit:
        main(
            [
                "--prj_ver",
                "15.1.0_beta1",
                "--pg_min_major",
                "17",
                "--exec_path",
                str(repo),
            ]
        )
    assert prerelease_exit.value.code != 0
    assert "stable X.Y.Z" in capsys.readouterr().err

    with pytest.raises(SystemExit) as pg_major_exit:
        main(
            [
                "--prj_ver",
                "15.1.0",
                "--pg_min_major",
                "9",
                "--exec_path",
                str(repo),
            ]
        )
    assert pg_major_exit.value.code != 0
    assert "--pg_min_major" in capsys.readouterr().err

    assert (repo / "META.json").read_text(encoding="utf-8") == meta_before
    assert (repo / "pkgvars").read_text(encoding="utf-8") == pkgvars_before
