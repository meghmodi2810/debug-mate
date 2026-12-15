"""Unit tests for Phase 2 input validation, path traversal, and SSRF guards."""

import pytest
from app.utils.validators import (
    InputValidationError,
    sanitize_filename,
    validate_code_submission,
    validate_file_count,
    validate_repository_url,
)


def test_sanitize_filename_accepts_valid_python_names() -> None:
    assert sanitize_filename("example.py") == "example.py"
    assert sanitize_filename("my_module-v2.py") == "my_module-v2.py"


@pytest.mark.parametrize(
    ("bad_name", "expected_status"),
    [
        ("", 400),
        ("   ", 400),
        ("../secret.py", 400),
        ("dir/file.py", 400),
        (r"dir\file.py", 400),
        ("C:file.py", 400),
        ("bad\x00name.py", 400),
        ("script.js", 415),
        ("README.md", 415),
        ("no_extension", 415),
    ],
)
def test_sanitize_filename_rejects_traversal_and_non_python(
    bad_name: str, expected_status: int
) -> None:
    with pytest.raises(InputValidationError) as exc_info:
        sanitize_filename(bad_name)
    assert exc_info.value.status_code == expected_status


def test_validate_code_submission_checks_size_encoding_and_blank() -> None:
    name, source, size = validate_code_submission("x = 1\n", "ok.py", max_size_bytes=1024)
    assert name == "ok.py"
    assert source == "x = 1\n"
    assert size == 6

    with pytest.raises(InputValidationError) as blank_exc:
        validate_code_submission("   \n\t ", "blank.py", max_size_bytes=1024)
    assert blank_exc.value.status_code == 400

    with pytest.raises(InputValidationError) as size_exc:
        validate_code_submission("a = 1\n" * 50, "big.py", max_size_bytes=32)
    assert size_exc.value.status_code == 413

    with pytest.raises(InputValidationError) as bin_exc:
        validate_code_submission(b"abc\x00def", "bin.py", max_size_bytes=1024)
    assert bin_exc.value.status_code == 400

    with pytest.raises(InputValidationError) as utf_exc:
        validate_code_submission(b"\xff\xfe\xfd", "bad_utf8.py", max_size_bytes=1024)
    assert utf_exc.value.status_code == 400


def test_validate_file_count_limits() -> None:
    validate_file_count(1, max_files=20)
    validate_file_count(20, max_files=20)

    with pytest.raises(InputValidationError):
        validate_file_count(0, max_files=20)
    with pytest.raises(InputValidationError):
        validate_file_count(21, max_files=20)


def test_validate_repository_url_allows_public_github_and_blocks_ssrf() -> None:
    assert (
        validate_repository_url("https://github.com/octocat/Hello-World.git")
        == "https://github.com/octocat/Hello-World"
    )
    assert (
        validate_repository_url("https://github.com/pallets/flask")
        == "https://github.com/pallets/flask"
    )

    blocked_urls = [
        "",
        "http://github.com/pallets/flask",
        "file:///etc/passwd",
        "https://localhost/owner/repo",
        "https://127.0.0.1/owner/repo",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/owner/repo",
        "https://192.168.1.10/owner/repo",
        "https://user:pass@github.com/owner/repo",
        "https://github.com:8443/owner/repo",
        "https://gitlab.com/owner/repo",
        "https://github.com/only-owner",
        "https://github.com/owner/repo?foo=bar",
    ]
    for bad_url in blocked_urls:
        with pytest.raises(InputValidationError):
            validate_repository_url(bad_url)
