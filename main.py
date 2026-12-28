"""
main.py

Entry point for the Blogger Agent.

Examples:
    python main.py --dry-run
    python main.py --draft
    python main.py
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import config
from blog_writer import BlogWriterError, generate_blog_post
from blogger_publisher import BloggerPublisherError, publish_post
from image_fetcher import build_image_html, prepare_image
from topic_finder import get_trending_topic, save_used_topic


def setup_logging() -> None:
    """Configure simple console logging with timestamps."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def parse_args() -> argparse.Namespace:
    """Parse command-line flags."""
    parser = argparse.ArgumentParser(description="Blogger Agent - generate and publish a daily blog post.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate the post and save HTML locally, but DO NOT publish to Blogger.",
    )
    parser.add_argument(
        "--draft",
        action="store_true",
        help="Publish to Blogger as a draft (isDraft=true).",
    )
    return parser.parse_args()


def slugify(text: str, max_len: int = 60) -> str:
    """Make a safe filename slug."""
    import re

    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return (text[:max_len] or "post").rstrip("-")


def save_output_files(
    post: Dict[str, Any],
    topic: Dict[str, str],
    final_html: str,
    image_info: Optional[Dict[str, str]] = None,
) -> Path:
    """Save generated HTML and metadata to output/ folder."""
    config.ensure_directories()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    slug = slugify(post.get("title", "blog-post"))
    base_name = f"{timestamp}_{slug}"

    html_path = config.OUTPUT_DIR / f"{base_name}.html"
    meta_path = config.OUTPUT_DIR / f"{base_name}.json"

    # Wrap in a small preview shell for local viewing (content is still the HTML body)
    preview = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{post.get('title', 'Blog Post')}</title>
</head>
<body>
{final_html}
</body>
</html>
"""
    html_path.write_text(preview, encoding="utf-8")

    meta = {
        "title": post.get("title"),
        "labels": post.get("labels", []),
        "image_keyword": post.get("image_keyword"),
        "word_count": post.get("word_count"),
        "topic": topic,
        "generated_at": datetime.now().isoformat(),
        "html_file": html_path.name,
        "image_url": (image_info or {}).get("image_url"),
        "image_source": (image_info or {}).get("source"),
        "image_head_status": (image_info or {}).get("head_status"),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    return html_path


def load_post_stats() -> Dict[str, Any]:
    """Load simple publish counters (used for portfolio-link rotation)."""
    path = config.POST_STATS_FILE
    if not path.exists():
        return {"total_published": 0, "history": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("total_published", 0)
            data.setdefault("history", [])
            return data
    except Exception:
        pass
    return {"total_published": 0, "history": []}


def save_post_stats(stats: Dict[str, Any]) -> None:
    """Persist publish counters to disk."""
    config.POST_STATS_FILE.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")


def should_include_portfolio_link(next_post_number: int) -> bool:
    """Decide whether this post should include the portfolio link."""
    rule = (config.PORTFOLIO_LINK_RULE or "odd").lower().strip()
    if not config.PORTFOLIO_URL:
        return False
    if rule == "all":
        return True
    if rule == "none":
        return False
    if rule == "even":
        return next_post_number % 2 == 0
    # default: odd (1st, 3rd, 5th...)
    return next_post_number % 2 == 1


def build_portfolio_html() -> str:
    """Small CTA block with portfolio link."""
    url = config.PORTFOLIO_URL.strip()
    text = (config.PORTFOLIO_LINK_TEXT or "Mera Portfolio Dekho").strip()
    return (
        f'\n<hr />\n<p><strong>About the Author:</strong> '
        f'<a href="{url}" target="_blank" rel="noopener noreferrer">{text}</a></p>\n'
    )


def build_final_html(
    post: Dict[str, Any],
    *,
    include_portfolio_link: bool = False,
    slug: str = "",
    extra_commit_files: Optional[List[str]] = None,
) -> Tuple[str, Optional[Dict[str, str]]]:
    """Download/publish image (optional) and build final HTML body for Blogger."""
    keyword = post.get("image_keyword") or post.get("title") or "technology India"
    alt_text = post.get("title") or "Blog image"

    image_info: Optional[Dict[str, str]] = None
    image_html = ""
    try:
        image_info = prepare_image(
            keyword=keyword,
            slug=slug or keyword,
            extra_commit_files=extra_commit_files,
        )
        if image_info:
            image_html = build_image_html(image_info, alt_text=alt_text)
    except Exception as e:
        # Image is optional; do not fail the whole run.
        logging.getLogger(__name__).warning("Image fetch step failed (%s). Continuing without image.", e)

    body_html = post.get("content_html", "").strip()
    if include_portfolio_link:
        body_html += build_portfolio_html()

    if image_html:
        return image_html + "\n" + body_html, image_info
    return body_html, image_info


def run(*, dry_run: bool = False, draft: bool = False) -> int:
    """Main workflow."""
    logger = logging.getLogger(__name__)
    start = time.time()

    logger.info("=== Blogger Agent started ===")
    logger.info("Mode: dry_run=%s draft=%s", dry_run, draft)

    # Validate settings based on mode
    config.ensure_directories()
    config.validate_required_settings(require_pixabay=False, require_blog=not dry_run)

    if not config.PIXABAY_API_KEY:
        logger.warning("PIXABAY_API_KEY is not set. The post will be generated without an image.")

    # 1) Find topic
    logger.info("Step 1/4: Finding a fresh trending topic...")
    topic_obj = get_trending_topic()
    topic = topic_obj.to_dict()
    logger.info("Topic selected: %s (source: %s)", topic["title"], topic["source"])

    # 2) Write blog post
    logger.info("Step 2/4: Generating Hinglish blog post with Groq...")
    post = generate_blog_post(topic)
    logger.info("Post generated: %s", post["title"])

    # 3) Add image + portfolio link (based on post count) + save locally
    logger.info("Step 3/4: Fetching image and saving output files...")
    stats = load_post_stats()
    next_post_number = int(stats.get("total_published", 0)) + 1
    include_portfolio_link = should_include_portfolio_link(next_post_number)
    logger.info(
        "Portfolio link for this post: %s (post #%d, rule=%s)",
        "YES" if include_portfolio_link else "NO",
        next_post_number,
        config.PORTFOLIO_LINK_RULE,
    )

    # Save topic before image commit so images/<file> + used_topics.json are
    # committed and pushed together before publishing.
    save_used_topic(topic_obj)
    logger.info("Saved topic to used topics history.")

    final_html, image_info = build_final_html(
        post,
        include_portfolio_link=include_portfolio_link,
        slug=slugify(post.get("title", "blog-post"), max_len=50),
        extra_commit_files=["used_topics.json"],
    )
    html_path = save_output_files(post, topic, final_html, image_info=image_info)
    logger.info("Saved HTML preview: %s", html_path)
    if image_info:
        logger.info(
            "Final image URL: %s (HEAD %s)",
            image_info.get("image_url"),
            image_info.get("head_status"),
        )
    else:
        logger.warning("No image attached to this post.")

    # 4) Publish (unless dry-run)
    if dry_run:
        logger.info("Dry run enabled: skipping Blogger publish.")
        logger.info("DONE (dry-run). Open the saved HTML file to preview your post.")
        logger.info("Output file: %s", html_path)
    else:
        logger.info("Step 4/4: Publishing to Blogger...")
        result = publish_post(
            title=post["title"],
            content_html=final_html,
            labels=post.get("labels", []),
            draft=draft,
            blog_id=config.BLOG_ID,
        )
        # Update publish counter (used for portfolio-link rotation: 1st yes, 2nd no, etc.)
        stats["total_published"] = int(stats.get("total_published", 0)) + 1
        history = stats.get("history", [])
        if not isinstance(history, list):
            history = []
        history.append({
            "post_number": stats["total_published"],
            "title": post.get("title"),
            "url": result.get("url", ""),
            "id": result.get("id", ""),
            "status": result.get("status", ""),
            "included_portfolio_link": include_portfolio_link,
            "published_at": datetime.now().isoformat(),
        })
        stats["history"] = history[-100:]
        save_post_stats(stats)
        logger.info("Updated post stats: %s (total_published=%s)", config.POST_STATS_FILE, stats["total_published"])

        status = result.get("status", "UNKNOWN")
        post_url = result.get("url", "")
        post_id = result.get("id", "")

        logger.info("Publish status: %s", status)
        logger.info("Blogger post ID: %s", post_id)
        if post_url:
            logger.info("Post URL: %s", post_url)
            print(f"\nSUCCESS [{status}] Post URL: {post_url}\n")
        else:
            # Drafts sometimes don't return a public URL immediately
            print(f"\nSUCCESS [{status}] Post created (ID: {post_id}). No public URL returned.\n")

    elapsed = time.time() - start
    logger.info("=== Blogger Agent finished in %.1f seconds ===", elapsed)
    return 0


def main() -> None:
    setup_logging()
    args = parse_args()

    # Simple guard: --dry-run and --draft together doesn't make sense
    if args.dry_run and args.draft:
        logging.getLogger(__name__).warning("--draft is ignored because --dry-run does not publish.")

    try:
        exit_code = run(dry_run=args.dry_run, draft=args.draft)
        sys.exit(exit_code)
    except (BlogWriterError, BloggerPublisherError, ValueError, RuntimeError) as e:
        logging.getLogger(__name__).error("Run failed: %s", e)
        sys.exit(1)
    except KeyboardInterrupt:
        logging.getLogger(__name__).error("Interrupted by user.")
        sys.exit(130)
    except Exception as e:
        # Catch-all with helpful message for beginners
        logging.getLogger(__name__).exception("Unexpected error: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
