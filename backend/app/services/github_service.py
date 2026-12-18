"""Safe public GitHub repository zipball downloader and Python file extractor."""

import io
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import urlparse

import httpx

from app.core.logging import get_logger
from app.utils.validators import InputValidationError, validate_repository_url

logger = get_logger(__name__)

MAX_REPO_ZIP_BYTES = 15 * 1024 * 1024  # 15 MB safety cap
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


def _is_safe_repo_member(parts: tuple[str, ...]) -> str | None:
    """Strip top-level zip folder, enforce zip-slip safety, and filter to .py files."""
    if len(parts) < 2:
        return None
    rel_parts = parts[1:]
    if any(p in {"", ".", ".."} for p in rel_parts):
        return None
    if any(p.lower() in IGNORED_DIR_PARTS for p in rel_parts[:-1]):
        return None
    filename = rel_parts[-1]
    if not filename.lower().endswith(".py"):
        return None
    return "/".join(rel_parts)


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

    zipball_url = f"https://api.github.com/repos/{owner}/{repo}/zipball"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Debug-Mate-Analyzer/1.0",
    }

    async with httpx.AsyncClient(timeout=25.0, follow_redirects=False) as client:
        resp = await client.get(zipball_url, headers=headers)
        hops = 0
        while resp.status_code in {301, 302, 303, 307, 308} and hops < 4:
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

    if resp.status_code == 404:
        raise InputValidationError(
            f"GitHub repository '{owner}/{repo}' was not found or is private.",
            status_code=404,
        )
    if resp.status_code >= 400:
        raise InputValidationError(
            f"GitHub returned HTTP {resp.status_code} for '{owner}/{repo}'.",
            status_code=400,
        )

    raw_zip = resp.content
    if len(raw_zip) > MAX_REPO_ZIP_BYTES:
        raise InputValidationError(
            "Repository archive exceeds the 15 MB download safety limit.",
            status_code=413,
        )

    candidates: list[tuple[str, str, int]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if info.file_size <= 0 or info.file_size > max_file_bytes:
                    continue
                parts = PurePosixPath(info.filename).parts
                rel_path = _is_safe_repo_member(parts)
                if not rel_path:
                    continue
                raw_bytes = zf.read(info)
                if b"\x00" in raw_bytes:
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
            "Downloaded repository archive was invalid or corrupted.",
            status_code=400,
        ) from exc

    if not candidates:
        raise InputValidationError(
            f"No valid Python (.py) files were found in '{owner}/{repo}'.",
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

    logger.info(
        "github_repo_extracted",
        owner=owner,
        repo=repo,
        total_python_files=len(candidates),
        selected_files=len(selected),
    )
    return RepoFetchResult(
        owner=owner,
        repo=repo,
        canonical_url=canonical,
        total_python_files=len(candidates),
        files=selected,
    )
