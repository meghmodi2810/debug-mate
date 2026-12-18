"""Safe public GitHub repository zipball downloader and Python file extractor."""

import io
import stat
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import urlparse

import httpx

from app.core.logging import get_logger
from app.utils.validators import InputValidationError, validate_repository_url

logger = get_logger(__name__)

MAX_REPO_ZIP_BYTES = 15 * 1024 * 1024  # 15 MB compressed safety cap
MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MB zip-bomb defense
MAX_ZIP_ENTRIES = 2500
ALLOWED_REDIRECT_HOSTS = frozenset(
    {
        "github.com",
        "api.github.com",
        "codeload.github.com",
        "objects.githubusercontent.com",
    }
)
IGNORED_DIR_PARTS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        "site-packages",
    }
)


@dataclass
class RepoFetchResult:
    """Extracted Python source files from a validated GitHub repository."""

    owner: str
    repo: str
    canonical_url: str
    total_python_files: int
    files: list[tuple[str, str, int]]  # (relative_posix_path, source_text, size_bytes)


def _is_safe_archive_member(
    raw_name: str,
    *,
    strip_root_dir: bool,
) -> str | None:
    """Enforce zip-slip safety, ignore virtualenvs/caches, and filter to .py files."""
    normalized = raw_name.replace("\\", "/")
    if not normalized or normalized.startswith("/") or ":" in normalized:
        return None
    parts = PurePosixPath(normalized).parts
    rel_parts = parts[1:] if strip_root_dir else parts
    if not rel_parts:
        return None
    if any(p in {"", ".", ".."} for p in rel_parts):
        return None
    if any(p.lower() in IGNORED_DIR_PARTS for p in rel_parts[:-1]):
        return None
    filename = rel_parts[-1]
    if not filename.lower().endswith(".py"):
        return None
    return "/".join(rel_parts)


def extract_python_files_from_zip_bytes(
    raw_zip: bytes,
    *,
    source_label: str = "archive.zip",
    max_files: int = 20,
    max_file_bytes: int = 524_288,
    strip_root_dir: bool = False,
) -> tuple[list[tuple[str, str, int]], int]:
    """Safely extract Python (.py) files from an untrusted ZIP archive in memory.

    Enforces archive byte limits, zip-bomb entry/size caps, symlink skipping,
    path-traversal protection, UTF-8 text checks, and deterministic core-first sorting.
    Returns ``(selected_files, total_python_files_found)``.
    """
    if len(raw_zip) > MAX_REPO_ZIP_BYTES:
        raise InputValidationError(
            f"Archive '{source_label}' exceeds the 15 MB safety limit.",
            status_code=413,
        )

    candidates: list[tuple[str, str, int]] = []
    total_uncompressed = 0
    try:
        with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
            infolist = zf.infolist()
            if len(infolist) > MAX_ZIP_ENTRIES:
                raise InputValidationError(
                    f"Archive '{source_label}' exceeds max allowed entries ({MAX_ZIP_ENTRIES}).",
                    status_code=400,
                )
            for info in infolist:
                if info.is_dir():
                    continue
                # Skip POSIX symlinks stored in external_attr
                if stat.S_ISLNK(info.external_attr >> 16):
                    continue
                if info.file_size <= 0 or info.file_size > max_file_bytes:
                    continue
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise InputValidationError(
                        f"Archive '{source_label}' exceeds maximum uncompressed size limit.",
                        status_code=413,
                    )
                rel_path = _is_safe_archive_member(
                    info.filename,
                    strip_root_dir=strip_root_dir,
                )
                if not rel_path:
                    continue
                raw_bytes = zf.read(info)
                if len(raw_bytes) > max_file_bytes or b"\x00" in raw_bytes:
                    continue
                try:
                    source = raw_bytes.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                if not source.strip():
                    continue
                candidates.append((rel_path, source, len(raw_bytes)))
    except zipfile.BadZipFile as exc:
        raise InputValidationError(
            f"Archive '{source_label}' is invalid or corrupted.",
            status_code=400,
        ) from exc

    if not candidates:
        raise InputValidationError(
            f"No valid Python (.py) files were found in '{source_label}'.",
            status_code=400,
        )

    # Prioritize core source files before test suites when capping to max_files.
    candidates.sort(
        key=lambda item: (
            1
            if ("/tests/" in f"/{item[0].lower()}" or item[0].lower().startswith("tests/"))
            else 0,
            len(item[0].split("/")),
            item[0],
        )
    )
    selected = candidates[: max(1, max_files)]
    return selected, len(candidates)


async def fetch_github_python_files(
    repository_url: str,
    *,
    max_files: int = 20,
    max_file_bytes: int = 524_288,
    resolve_dns: bool = True,
) -> RepoFetchResult:
    """Validate a public GitHub URL, download its zipball safely, and extract .py files."""
    canonical = validate_repository_url(repository_url, resolve_dns=resolve_dns)
    parsed = urlparse(canonical)
    _, owner, repo = parsed.path.split("/", 2)

    # Prefer direct archive/HEAD.zip (does not consume REST API 60/hr unauthenticated quota);
    # fall back to REST API zipball if needed.
    candidate_urls = [
        f"https://github.com/{owner}/{repo}/archive/HEAD.zip",
        f"https://api.github.com/repos/{owner}/{repo}/zipball",
    ]
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Debug-Mate-Analyzer/1.0",
    }

    resp: httpx.Response | None = None
    async with httpx.AsyncClient(timeout=25.0, follow_redirects=False) as client:
        for archive_url in candidate_urls:
            resp = await client.get(archive_url, headers=headers)
            hops = 0
            while resp.status_code in {301, 302, 303, 307, 308} and hops < 5:
                location = resp.headers.get("location") or ""
                redir = urlparse(location)
                host = (redir.hostname or "").lower()
                if redir.scheme.lower() != "https" or host not in ALLOWED_REDIRECT_HOSTS:
                    raise InputValidationError(
                        "Blocked unsafe redirect destination while downloading repository.",
                        status_code=400,
                    )
                resp = await client.get(location, headers=headers)
                hops += 1
            if resp.status_code == 200:
                break

    assert resp is not None
    if resp.status_code == 404:
        raise InputValidationError(
            f"GitHub repository '{owner}/{repo}' was not found or is private.",
            status_code=404,
        )
    if resp.status_code in {403, 429}:
        raise InputValidationError(
            f"GitHub rate-limited archive download (HTTP {resp.status_code}) for "
            f"'{owner}/{repo}'. Wait a minute and retry, or upload a .zip archive directly.",
            status_code=429,
        )
    if resp.status_code >= 400:
        raise InputValidationError(
            f"GitHub returned HTTP {resp.status_code} for '{owner}/{repo}'.",
            status_code=400,
        )

    selected, total_found = extract_python_files_from_zip_bytes(
        resp.content,
        source_label=f"{owner}/{repo}",
        max_files=max_files,
        max_file_bytes=max_file_bytes,
        strip_root_dir=True,
    )

    logger.info(
        "github_repo_extracted",
        owner=owner,
        repo=repo,
        total_python_files=total_found,
        selected_files=len(selected),
    )
    return RepoFetchResult(
        owner=owner,
        repo=repo,
        canonical_url=canonical,
        total_python_files=total_found,
        files=selected,
    )
