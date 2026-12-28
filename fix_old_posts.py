"""
fix_old_posts.py

Finds Blogger posts whose image URL is broken (HEAD != 200), downloads a fresh
permanent image (Pixabay -> Unsplash), commits it to images/, and patches the
post content with the new jsDelivr image URL + credit.

Usage:
    python fix_old_posts.py --dry-run
    python fix_old_posts.py
"""

from __future__ import annotations

import argparse
import html
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import config
from blogger_publisher import BloggerPublisherError, list_posts, update_post_content
from image_fetcher import (
    build_image_html,
    check_image_url_head,
    prepare_image,
)


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def extract_image_urls(content_html: str) -> List[str]:
    """Return all unique <img src> URLs in a post body (order preserved)."""
    urls: List[str] = []
    for match in re.finditer(r'<img\b[^>]*\bsrc\s*=\s*["\']([^"\']+)["\']', content_html or "", flags=re.I | re.S):
        url = html.unescape(match.group(1).strip())
        if not url or url.startswith("data:"):
            continue
        if url not in urls:
            urls.append(url)
    return urls


def check_image_status(url: str) -> int:
    """HEAD status for an image URL (0 means network/error)."""
    if not url.lower().startswith(("http://", "https://")):
        return 0
    return check_image_url_head(url)


def find_broken_images(content_html: str) -> List[Tuple[str, int]]:
    """Return list of (image_url, head_status) for images whose status != 200."""
    broken: List[Tuple[str, int]] = []
    for url in extract_image_urls(content_html):
        status = check_image_status(url)
        if status != 200:
            broken.append((url, status))
    return broken


def _slugify(text: str, max_len: int = 50) -> str:
    text = (text or "").lower().strip()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return (text[:max_len] or "post").rstrip("-")


def build_keyword(title: str, labels: List[str]) -> str:
    """Create an image search keyword from post title + labels."""
    parts: List[str] = []
    for label in labels or []:
        label_text = re.sub(r"\s+", " ", str(label)).strip()
        if label_text:
            parts.append(label_text)
        if len(parts) >= 2:
            break
    title_words = re.findall(r"[A-Za-z0-9]+", title or "")[:8]
    if title_words:
        parts.append(" ".join(title_words))
    keyword = " ".join(parts).strip()
    return keyword[:120] if keyword else "technology India"


def get_post_date_str(post: Dict[str, Any]) -> str:
    """Use the post's published date converted to IST for date-slug.jpg."""
    ist = timezone(timedelta(hours=5, minutes=30))
    for key in ("published", "updated"):
        value = str(post.get(key) or "").strip()
        if not value:
            continue
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(ist)
            return dt.strftime("%Y%m%d")
        except ValueError:
            match = re.match(r"(\d{4})-(\d{2})-(\d{2})", value)
            if match:
                return "".join(match.groups())
    return datetime.now(ist).strftime("%Y%m%d")


def _replace_image_block(content: str, old_url: str, new_block: str) -> Optional[str]:
    """
    Replace the <p><img ...></p> (+ following small credit paragraph) for
    old_url with new_block. Returns None if old_url was not found.
    """
    for match in re.finditer(r"<img\b[^>]*>", content or "", flags=re.I | re.S):
        tag = match.group(0)
        src_match = re.search(r'\bsrc\s*=\s*["\']([^"\']+)["\']', tag, flags=re.I | re.S)
        if not src_match:
            continue
        found_url = html.unescape(src_match.group(1).strip())
        if found_url != old_url:
            continue

        start, end = match.start(), match.end()
        prefix = content[:start]
        suffix = content[end:]

        open_match = re.search(r"<p\b[^>]*>\s*$", prefix, flags=re.I)
        close_match = re.match(r"\s*</p>", suffix, flags=re.I)
        if open_match and close_match:
            start = open_match.start()
            end = end + close_match.end()
            rest = content[end:]
            credit_match = re.match(
                r"\s*<p\b[^>]*>\s*<small>.*?</small>\s*</p>",
                rest,
                flags=re.I | re.S,
            )
            if credit_match:
                end += credit_match.end()

        return content[:start] + new_block.strip() + content[end:]
    return None


def replace_broken_images(content_html: str, broken_urls: List[str], new_image_html: str) -> str:
    """Replace broken image block(s) with the new permanent image block."""
    updated = content_html
    first_replaced = False
    for old_url in broken_urls:
        replacement = new_image_html if not first_replaced else ""
        new_content = _replace_image_block(updated, old_url, replacement)
        if new_content is None:
            # Last-resort fallback: replace img src attribute directly.
            escaped = re.escape(old_url)
            pattern = re.compile(
                r'(<img\b[^>]*\bsrc\s*=\s*["\'])' + escaped + r'(["\'])',
                flags=re.I | re.S,
            )
            new_url_match = re.search(r'src\s*=\s*["\']([^"\']+)["\']', new_image_html, flags=re.I)
            if new_url_match and not first_replaced:
                new_content = pattern.sub(
                    lambda m: m.group(1) + html.escape(new_url_match.group(1), quote=True) + m.group(2),
                    updated,
                    count=1,
                )
            else:
                new_content = updated
        if new_content != updated:
            updated = new_content
            if replacement:
                first_replaced = True
    return updated


def repair_posts(*, dry_run: bool = False, max_results: int = 50) -> int:
    config.ensure_directories()

    logger = logging.getLogger(__name__)
    logger.info("Fetching Blogger posts (max_results=%s, dry_run=%s)...", max_results, dry_run)

    try:
        posts = list_posts(max_results=max_results)
    except BloggerPublisherError as e:
        logger.error("Could not list Blogger posts: %s", e)
        return 1

    logger.info("Found %d Blogger post(s).", len(posts))

    broken_posts = 0
    would_fix = 0
    fixed = 0
    skipped = 0

    for post in posts:
        post_id = str(post.get("id", ""))
        title = str(post.get("title", "")).strip()
        content = str(post.get("content", "") or "")
        labels = [str(x) for x in (post.get("labels") or [])]

        broken = find_broken_images(content)
        if not broken:
            continue

        broken_posts += 1
        logger.info("Broken image post: id=%s title=%r", post_id, title)
        for url, status in broken:
            domain = urlparse(url).netloc
            logger.info("  BROKEN image: status=%s domain=%s url=%s", status, domain, url)

        keyword = build_keyword(title, labels)
        slug = _slugify(title)
        date_str = get_post_date_str(post)
        logger.info("  Search keyword=%r filename=%s-%s.jpg", keyword, date_str, slug)

        if dry_run:
            would_fix += 1
            logger.info("  DRY-RUN: would replace broken image(s) and patch post %s", post_id)
            continue

        try:
            image_info = prepare_image(
                keyword=keyword,
                slug=slug,
                date_str=date_str,
                extra_commit_files=None,
            )
        except Exception as e:
            logger.warning("  Image preparation failed for post %s: %s", post_id, e)
            image_info = None

        if not image_info:
            skipped += 1
            logger.warning("  SKIPPED post %s: no usable replacement image.", post_id)
            continue

        alt_text = title or "Blog image"
        new_image_html = build_image_html(image_info, alt_text=alt_text)
        new_content = replace_broken_images(
            content,
            [url for url, _ in broken],
            new_image_html,
        )
        if new_content == content:
            skipped += 1
            logger.warning("  SKIPPED post %s: could not locate image block to replace.", post_id)
            continue

        try:
            result = update_post_content(post_id=post_id, content_html=new_content)
        except Exception as e:
            skipped += 1
            logger.error("  FAILED to patch post %s: %s", post_id, e)
            continue

        fixed += 1
        logger.info(
            "  FIXED post %s: new image=%s (HEAD %s) url=%s",
            post_id,
            image_info.get("image_url"),
            image_info.get("head_status"),
            result.get("url", ""),
        )

    if dry_run:
        logger.info(
            "DRY-RUN summary: posts_checked=%d broken_posts=%d would_fix=%d",
            len(posts),
            broken_posts,
            would_fix,
        )
    else:
        logger.info(
            "Repair summary: posts_checked=%d broken_posts=%d fixed=%d skipped=%d",
            len(posts),
            broken_posts,
            fixed,
            skipped,
        )
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Repair broken images in existing Blogger posts.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only list posts that would be fixed; do not download images or update Blogger.",
    )
    parser.add_argument(
        "--max-results",
        type=int,
        default=50,
        help="Maximum number of recent Blogger posts to scan (default: 50).",
    )
    return parser.parse_args()


def main() -> None:
    setup_logging()
    args = parse_args()
    try:
        sys.exit(repair_posts(dry_run=args.dry_run, max_results=args.max_results))
    except KeyboardInterrupt:
        logging.getLogger(__name__).error("Interrupted by user.")
        sys.exit(130)
    except Exception as e:
        logging.getLogger(__name__).exception("Unexpected error: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
