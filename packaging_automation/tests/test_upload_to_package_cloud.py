from dataclasses import dataclass
from unittest.mock import patch

import pytest

from .. import upload_to_package_cloud
from ..upload_to_package_cloud import main


@dataclass
class FakeResponse:
    status_code: int
    content: bytes

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 400


def _cli_args(output_dir, *extra_args):
    return [
        "--platform",
        "debian/trixie",
        "--package_cloud_api_token",
        "test-token",
        "--repository_name",
        "citusdata/community",
        "--output_file_path",
        str(output_dir),
        "--current_branch",
        "all-citus",
        "--main_branch",
        "all-citus",
        *extra_args,
    ]


def test_skip_existing_skips_uploaded_file_and_uploads_remaining(tmp_path, capsys):
    (tmp_path / "a-citus.deb").write_bytes(b"deb-a")
    (tmp_path / "b-citus.deb").write_bytes(b"deb-b")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")

    responses = [
        FakeResponse(422, b'{"filename":["has already been taken"]}'),
        FakeResponse(201, b'{"name":"b-citus.deb"}'),
    ]

    with patch.object(
        upload_to_package_cloud.requests,
        "post",
        side_effect=responses,
    ) as post_mock:
        main(_cli_args(tmp_path, "--skip_existing"))

    assert post_mock.call_count == 2
    output = capsys.readouterr().out
    assert "Skipped already-uploaded file." in output
    assert "a-citus.deb" in output
    assert "File successfully uploaded." in output
    assert "b-citus.deb" in output


@pytest.mark.parametrize(
    "extra_args,body",
    [
        ([], b'{"filename":["has already been taken"]}'),
        (["--skip_existing"], b'{"package_file":["is not a valid debian package"]}'),
    ],
)
def test_duplicate_without_flag_and_real_errors_still_fail(tmp_path, extra_args, body):
    (tmp_path / "a-citus.deb").write_bytes(b"deb-a")

    with patch.object(
        upload_to_package_cloud.requests,
        "post",
        return_value=FakeResponse(422, body),
    ):
        with pytest.raises(ValueError, match="errors while uploading"):
            main(_cli_args(tmp_path, *extra_args))
