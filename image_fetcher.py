"""
image_fetcher.py

Fetches a relevant landscape image (Pixabay first, then Unsplash), downloads it
into the repo's images/ folder, commits + pushes it, and returns HTML using a
permanent jsDelivr URL pinned to the commit SHA.

Fallback order:
1) Pixabay -> download -> repo images/ -> jsDelivr URL
2) Unsplash -> download -> repo images/ -> jsDelivr URL
3) No image (empty string)
"""

from __future__ import annotations

import html
import logging
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

import config

logger = logging.getLogger(__name__)

PIXABAY_API_URL = "https://pixabay.com/api/"
UNSPLASH_API_URL = "https://api.unsplash.com/search/photos"
USER_AGENT = "Mozilla/5.0 (compatible; BloggerAgent/1.0)"
MIN_IMAGE_BYTES = 10 * 1024


def _slugify(text: str, max_len: int = 50) -> str:
    """Make a safe lowercase filename slug."""
    text = (text or "").lower().strip()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return (text[:max_len] or "image").rstrip("-")


def _pick_pixabay_url(hit: Dict[str, Any]) -> str:
    """Choose a good image URL from a Pixabay hit."""
    return (hit.get("largeImageURL") or hit.get("webformatURL") or "").strip()


def fetch_pixabay_image(keyword: str, timeout: int = 20) -> Optional[Dict[str, str]]:
    """
    Search Pixabay for a landscape image.

    Returns:
        dict with keys: image_url, page_url, tags, user, source
        or None if not found / error.
    """
    if not config.PIXABAY_API_KEY:
        logger.warning("PIXABAY_API_KEY is missing. Skipping Pixabay image fetch.")
        return None

    params = {
        "key": config.PIXABAY_API_KEY,
        "q": keyword,
        "image_type": "photo",
        "orientation": "horizontal",
        "safesearch": "true",
        "per_page": 10,
        "order": "popular",
    }

    try:
        logger.info("Searching Pixabay image for keyword: %s", keyword)
        resp = requests.get(PIXABAY_API_URL, params=params, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        logger.warning("Pixabay request failed: %s", e)
        return None

    hits = data.get("hits", []) or []
    if not hits:
        logger.info("No Pixabay image found for keyword: %s", keyword)
        return None

    for hit in hits:
        image_url = _pick_pixabay_url(hit)
        if not image_url:
            continue
        return {
            "image_url": image_url,
            "page_url": (hit.get("pageURL") or "https://pixabay.com/").strip(),
            "tags": (hit.get("tags") or "").strip(),
            "user": (hit.get("user") or "Pixabay").strip(),
            "source": "pixabay",
        }

    logger.info("Pixabay hits found but no usable image URL.")
    return None


def fetch_unsplash_image(keyword: str, timeout: int = 20) -> Optional[Dict[str, str]]:
    """
    Search Unsplash for a landscape image using UNSPLASH_ACCESS_KEY.

    Returns:
        dict with image_url (urls.regular), page_url, author_name, author_url, source
        or None if not found / error.
    """
    access_key = getattr(config, "UNSPLASH_ACCESS_KEY", "").strip()
    if not access_key:
        logger.warning("UNSPLASH_ACCESS_KEY is missing. Skipping Unsplash image fetch.")
        return None

    params = {
        "query": keyword,
        "per_page": 10,
        "orientation": "landscape",
    }
    headers = {
        "Authorization": f"Client-ID {access_key}",
        "Accept-Version": "v1",
        "User-Agent": USER_AGENT,
    }

    try:
        logger.info("Searching Unsplash image for keyword: %s", keyword)
        resp = requests.get(UNSPLASH_API_URL, params=params, headers=headers, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        logger.warning("Unsplash request failed: %s", e)
        return None

    results = data.get("results", []) or []
    if not results:
        logger.info("No Unsplash image found for keyword: %s", keyword)
        return None

    for item in results:
        urls = item.get("urls") or {}
        image_url = (urls.get("regular") or urls.get("full") or "").strip()
        if not image_url:
            continue
        user = item.get("user") or {}
        user_links = user.get("links") or {}
        author_url = (user_links.get("html") or "https://unsplash.com").strip()
        page_url = ((item.get("links") or {}).get("html") or author_url).strip()
        return {
            "image_url": image_url,
            "page_url": page_url,
            "author_name": (user.get("name") or "Unsplash contributor").strip(),
            "author_url": author_url,
            "source": "unsplash",
        }

    logger.info("Unsplash results found but no usable image URL.")
    return None


def _download_image_bytes(url: str, timeout: int = 30) -> Optional[Tuple[bytes, str]]:
    """Download an image and validate content-type + minimum size (> 10KB)."""
    try:
        resp = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
    except Exception as e:
        logger.warning("Image download failed: %s (%s)", url, e)
        return None

    content_type = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if not content_type.startswith("image/"):
        logger.warning("Rejected image: content-type is %r (url=%s)", content_type or "missing", url)
        return None

    content = resp.content or b""
    if len(content) <= MIN_IMAGE_BYTES:
        logger.warning("Rejected image: too small (%d bytes, need > %d) url=%s", len(content), MIN_IMAGE_BYTES, url)
        return None

    return content, content_type


def get_github_repository() -> str:
    """Get owner/repo from GITHUB_REPOSITORY env or local git remote."""
    env_repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    if "/" in env_repo and env_repo.count("/") == 1:
        return env_repo

    try:
        remote = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            cwd=config.BASE_DIR,
            text=True,
            capture_output=True,
            check=True,
        ).stdout.strip()
    except Exception as e:
        raise RuntimeError(f"Could not determine GitHub repository from git remote: {e}") from e

    if "github.com" not in remote:
        raise RuntimeError(f"Unsupported git remote URL: {remote}")

    repo_path = remote.split("github.com", 1)[1].lstrip(":/")
    if repo_path.endswith(".git"):
        repo_path = repo_path[:-4]
    parts = repo_path.strip("/").split("/")
    if len(parts) < 2:
        raise RuntimeError(f"Could not parse GitHub owner/repo from remote: {remote}")
    return f"{parts[0]}/{parts[1]}"


def build_jsdelivr_url(filename: str, commit_sha: str) -> str:
    """Build a commit-pinned jsDelivr URL for images/<filename>."""
    repo = get_github_repository()
    return f"https://cdn.jsdelivr.net/gh/{repo}@{commit_sha}/images/{filename}"


def _run_git(args: Sequence[str], *, check: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *args],
        cwd=config.BASE_DIR,
        text=True,
        capture_output=True,
    )
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:500]
        raise RuntimeError(f"git {' '.join(args)} failed: {detail}")
    return proc


def commit_and_push_image(
    filename: str,
    *,
    extra_commit_files: Optional[Sequence[str]] = None,
) -> str:
    """
    git add + commit + push images/<filename> (and optional extra files such as
    used_topics.json). Returns the commit SHA after push.
    """
    relative_paths: List[str] = []
    candidate_paths = [f"images/{filename}"] + list(extra_commit_files or [])
    for raw in candidate_paths:
        path = Path(raw)
        if not path.is_absolute():
            path = config.BASE_DIR / path
        if not path.exists():
            continue
        try:
            rel = path.resolve().relative_to(config.BASE_DIR.resolve())
        except ValueError:
            continue
        rel_str = str(rel)
        if rel_str not in relative_paths:
            relative_paths.append(rel_str)

    if not relative_paths:
        raise RuntimeError("No files available to commit for image")

    _run_git(["add", "--", *relative_paths], check=True)
    staged = _run_git(["diff", "--cached", "--quiet"])
    if staged.returncode == 0:
        # Nothing new to commit; reuse current HEAD.
        return _run_git(["rev-parse", "HEAD"], check=True).stdout.strip()
    if staged.returncode != 1:
        raise RuntimeError(f"git diff --cached failed: {staged.stderr.strip()[:300]}")

    includes_topics = "used_topics.json" in relative_paths
    if includes_topics:
        message = f"Add blog image {filename} and update used topics [skip ci]"
    else:
        message = f"Add blog image {filename} [skip ci]"

    _run_git(
        [
            "-c",
            "user.name=github-actions[bot]",
            "-c",
            "user.email=github-actions[bot]@users.noreply.github.com",
            "commit",
            "-m",
            message,
        ],
        check=True,
    )

    push = _run_git(["push", "origin", "HEAD:main"])
    if push.returncode != 0:
        logger.warning("git push failed, trying pull --rebase: %s", (push.stderr or "").strip()[:300])
        rebase = _run_git(["pull", "--rebase", "origin", "main"])
        if rebase.returncode == 0:
            push = _run_git(["push", "origin", "HEAD:main"])
    if push.returncode != 0:
        detail = (push.stderr or push.stdout or "").strip()[:500]
        raise RuntimeError(f"git push failed: {detail}")

    return _run_git(["rev-parse", "HEAD"], check=True).stdout.strip()


def check_image_url_head(url: str, timeout: int = 20) -> int:
    """Return HTTP status for a HEAD request to an image URL (0 on error)."""
    try:
        resp = requests.head(
            url,
            timeout=timeout,
            allow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
        return resp.status_code
    except Exception as e:
        logger.warning("HEAD check failed for %s: %s", url, e)
        return 0


def _check_url_with_retries(url: str, attempts: int = 6, delay: float = 2.0) -> int:
    status = 0
    for i in range(attempts):
        status = check_image_url_head(url)
        if status == 200:
            return status
        if i < attempts - 1:
            time.sleep(delay)
    return status


def prepare_image(
    keyword: str,
    slug: str,
    *,
    date_str: Optional[str] = None,
    extra_commit_files: Optional[Sequence[str]] = None,
) -> Optional[Dict[str, str]]:
    """
    Download and publish an image; return image info with a final permanent URL.

    Tries Pixabay, then Unsplash. If neither works (download, git push, or HEAD
    check failure), returns None so the caller can publish without an image.
    """
    config.ensure_directories()
    date_str = date_str or datetime.now().strftime("%Y%m%d")
    safe_slug = _slugify(slug or keyword or "image")
    filename = f"{date_str}-{safe_slug}.jpg"

    sources = [
        ("pixabay", fetch_pixabay_image),
        ("unsplash", fetch_unsplash_image),
    ]

    for source_name, finder in sources:
        candidate = finder(keyword)
        if not candidate:
            continue

        downloaded = _download_image_bytes(candidate["image_url"])
        if not downloaded:
            continue
        content, content_type = downloaded

        target = config.IMAGES_DIR / filename
        target.write_bytes(content)
        logger.info(
            "Saved %s image to images/%s (%d bytes, %s)",
            source_name,
            filename,
            len(content),
            content_type,
        )

        try:
            commit_sha = commit_and_push_image(filename, extra_commit_files=extra_commit_files)
        except Exception as e:
            logger.warning("Could not commit/push %s image: %s", source_name, e)
            continue

        final_url = build_jsdelivr_url(filename, commit_sha)
        head_status = _check_url_with_retries(final_url)
        if head_status != 200:
            logger.warning(
                "Final image URL failed HEAD check (HTTP %s): %s",
                head_status,
                final_url,
            )
            continue

        logger.info("Final image URL: %s (HEAD %s)", final_url, head_status)
        info: Dict[str, str] = {
            "image_url": final_url,
            "source": source_name,
            "page_url": candidate.get("page_url", ""),
            "head_status": str(head_status),
        }
        if source_name == "unsplash":
            info["author_name"] = candidate.get("author_name", "Unsplash contributor")
            info["author_url"] = candidate.get("author_url", "https://unsplash.com")
        else:
            info["user"] = candidate.get("user", "Pixabay")
        return info

    logger.warning("No usable image found; continuing without image.")
    return None


def build_image_html(image_info: Dict[str, str], alt_text: str) -> str:
    """Build simple HTML block for the permanent image + credit."""
    image_url = html.escape(image_info["image_url"], quote=True)
    alt = html.escape(alt_text or "Blog image", quote=True)
    source = (image_info.get("source") or "pixabay").lower()

    if source == "unsplash":
        author = html.escape(image_info.get("author_name") or "Unsplash contributor")
        author_url = html.escape(
            image_info.get("author_url") or image_info.get("page_url") or "https://unsplash.com",
            quote=True,
        )
        credit = (
            f'<p><small>Photo by <a href="{author_url}" target="_blank" '
            f'rel="noopener noreferrer">{author}</a> on '
            '<a href="https://unsplash.com" target="_blank" rel="noopener noreferrer">Unsplash</a></small></p>\n'
        )
    else:
        page_url = html.escape(image_info.get("page_url") or "https://pixabay.com/", quote=True)
        credit = (
            f'<p><small>Image from <a href="{page_url}" target="_blank" '
            'rel="noopener noreferrer">Pixabay</a></small></p>\n'
        )

    return (
        f'<p><img src="{image_url}" alt="{alt}" style="max-width:100%;height:auto;border-radius:8px;" /></p>\n'
        + credit
    )


def get_image_html(
    keyword: str,
    alt_text: str,
    *,
    slug: str = "",
    date_str: Optional[str] = None,
    extra_commit_files: Optional[Sequence[str]] = None,
) -> str:
    """
    Convenience function used by main.py.
    Returns image HTML (permanent jsDelivr URL) or empty string.
    """
    info = prepare_image(
        keyword=keyword,
        slug=slug or keyword,
        date_str=date_str,
        extra_commit_files=extra_commit_files,
    )
    if not info:
        return ""
    return build_image_html(info, alt_text=alt_text)
