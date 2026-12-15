"""Input validation and security guards for submitted code, files, and repository URLs."""

import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urlparse

ALLOWED_PYTHON_EXTENSIONS = {".py"}
SAFE_FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
GITHUB_SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")
BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "metadata.goog",
        "169.254.169.254",
        "0.0.0.0",
        "::1",
    }
)


class InputValidationError(ValueError):
    """Domain validation error mapped cleanly to HTTP error responses."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def sanitize_filename(filename: str) -> str:
    """Validate and normalize a submitted filename, rejecting path traversal attempts."""
    if not filename or not filename.strip():
        raise InputValidationError("Filename cannot be empty.", status_code=400)

    cleaned = filename.strip()
    if "\x00" in cleaned:
        raise InputValidationError("Filename contains invalid null bytes.", status_code=400)

    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or ":" in cleaned:
        raise InputValidationError(
            "Invalid filename: directory paths, drive prefixes, and '..' are not allowed.",
            status_code=400,
        )

    if not SAFE_FILENAME_PATTERN.match(cleaned):
        raise InputValidationError(
            "Filename contains unsupported characters. Use letters, numbers, '.', '_', or '-'.",
            status_code=400,
        )

    extension = Path(cleaned).suffix.lower()
    if extension not in ALLOWED_PYTHON_EXTENSIONS:
        raise InputValidationError(
            f"Unsupported file extension '{extension or 'none'}'. Only .py files are supported.",
            status_code=415,
        )

    return cleaned


def validate_code_submission(
    content: str | bytes,
    filename: str,
    max_size_bytes: int,
) -> tuple[str, str, int]:
    """Validate filename, byte size, encoding, and non-empty source code content.

    Returns a tuple of ``(safe_filename, decoded_source, size_bytes)``.
    """
    safe_name = sanitize_filename(filename)

    if isinstance(content, bytes):
        size_bytes = len(content)
        if size_bytes == 0:
            raise InputValidationError(f"File '{safe_name}' is empty.", status_code=400)
        if size_bytes > max_size_bytes:
            raise InputValidationError(
                f"File '{safe_name}' exceeds maximum allowed size of {max_size_bytes} bytes.",
                status_code=413,
            )
        if b"\x00" in content:
            raise InputValidationError(
                f"File '{safe_name}' appears to be binary and cannot be analyzed.",
                status_code=400,
            )
        try:
            source = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InputValidationError(
                f"File '{safe_name}' is not valid UTF-8 encoded text.",
                status_code=400,
            ) from exc
    else:
        if "\x00" in content:
            raise InputValidationError(
                f"Code for '{safe_name}' contains invalid null bytes.",
                status_code=400,
            )
        encoded = content.encode("utf-8")
        size_bytes = len(encoded)
        if size_bytes > max_size_bytes:
            raise InputValidationError(
                f"Submitted code exceeds maximum allowed size of {max_size_bytes} bytes.",
                status_code=413,
            )
        source = content

    if not source.strip():
        raise InputValidationError(
            f"Submitted source '{safe_name}' cannot be blank or whitespace only.",
            status_code=400,
        )

    return safe_name, source, size_bytes


def validate_file_count(file_count: int, max_files: int) -> None:
    """Validate that the number of uploaded files is within configured limits."""
    if file_count < 1:
        raise InputValidationError("At least one Python file must be uploaded.", status_code=400)
    if file_count > max_files:
        raise InputValidationError(
            f"Too many files uploaded ({file_count}). Maximum allowed per request is {max_files}.",
            status_code=400,
        )


def _is_disallowed_ip(ip_str: str) -> bool:
    """Return True if an IP address is private, loopback, link-local, reserved, or multicast."""
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return False

    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_repository_url(url: str, *, resolve_dns: bool = False) -> str:
    """Validate a public GitHub repository URL with strict SSRF protections.

    Blocks non-HTTPS schemes, embedded credentials, non-GitHub hosts, IP literals,
    loopback/private/link-local/metadata destinations, and malformed repository paths.
    """
    if not url or not url.strip():
        raise InputValidationError("Repository URL cannot be empty.", status_code=400)

    cleaned = url.strip()
    if any(ch.isspace() for ch in cleaned):
        raise InputValidationError("Repository URL must not contain whitespace.", status_code=400)

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise InputValidationError(
            "Only HTTPS repository URLs are permitted.",
            status_code=400,
        )

    if parsed.username or parsed.password:
        raise InputValidationError(
            "Repository URL must not contain embedded credentials.",
            status_code=400,
        )

    if parsed.port is not None and parsed.port != 443:
        raise InputValidationError(
            "Repository URL must use standard HTTPS port 443.",
            status_code=400,
        )

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise InputValidationError("Repository URL is missing a valid hostname.", status_code=400)

    if hostname in BLOCKED_HOSTNAMES or _is_disallowed_ip(hostname):
        raise InputValidationError(
            "Repository URL points to a blocked internal or metadata destination.",
            status_code=400,
        )

    if hostname != "github.com":
        raise InputValidationError(
            "Only public github.com repository URLs are supported.",
            status_code=400,
        )

    if parsed.query or parsed.fragment:
        raise InputValidationError(
            "Repository URL must not contain query parameters or fragments.",
            status_code=400,
        )

    path_parts = [part for part in parsed.path.split("/") if part]
    if len(path_parts) != 2:
        raise InputValidationError(
            "Repository URL must follow https://github.com/<owner>/<repo>.",
            status_code=400,
        )

    owner, repo = path_parts
    repo_name = repo[:-4] if repo.endswith(".git") else repo
    if (
        not owner
        or not repo_name
        or owner in {".", ".."}
        or repo_name in {".", ".."}
        or not GITHUB_SEGMENT_PATTERN.match(owner)
        or not GITHUB_SEGMENT_PATTERN.match(repo_name)
    ):
        raise InputValidationError(
            "Repository URL contains an invalid owner or repository name.",
            status_code=400,
        )

    if resolve_dns:
        try:
            addr_info = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise InputValidationError(
                "Could not resolve repository hostname.",
                status_code=400,
            ) from exc

        for entry in addr_info:
            resolved_ip = str(entry[4][0])
            if _is_disallowed_ip(resolved_ip):
                raise InputValidationError(
                    "Repository hostname resolved to a disallowed private or internal IP.",
                    status_code=400,
                )

    return f"https://github.com/{owner}/{repo_name}"
