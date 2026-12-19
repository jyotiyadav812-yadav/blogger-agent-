"""
image_fetcher.py

Fetches a relevant landscape image from Pixabay and returns HTML for the post.
If Pixabay key is missing or no image is found, returns an empty string so the
post can still be published without an image.
"""

from __future__ import annotations

import html
import logging
from typing import Any, Dict, Optional

import requests

import config

logger = logging.getLogger(__name__)

PIXABAY_API_URL = "https://pixabay.com/api/"


def _pick_image_url(hit: Dict[str, Any]) -> str:
    """Choose a good image URL from a Pixabay hit."""
    # largeImageURL is usually a good size; fallback to webformatURL.
    return (hit.get("largeImageURL") or hit.get("webformatURL") or "").strip()


def fetch_pixabay_image(keyword: str, timeout: int = 20) -> Optional[Dict[str, str]]:
    """
    Search Pixabay for a landscape image.

    Returns:
        dict with keys: image_url, page_url, tags, user
        or None if not found / error.
    """
    if not config.PIXABAY_API_KEY:
        logger.warning("PIXABAY_API_KEY is missing. Skipping image fetch.")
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

    # Pick the first hit with a usable URL
    for hit in hits:
        image_url = _pick_image_url(hit)
        if not image_url:
            continue
        return {
            "image_url": image_url,
            "page_url": (hit.get("pageURL") or "https://pixabay.com/").strip(),
            "tags": (hit.get("tags") or "").strip(),
            "user": (hit.get("user") or "Pixabay").strip(),
        }

    logger.info("Pixabay hits found but no usable image URL.")
    return None


def build_image_html(image_info: Dict[str, str], alt_text: str) -> str:
    """Build simple HTML block for the image + credit."""
    image_url = html.escape(image_info["image_url"], quote=True)
    page_url = html.escape(image_info.get("page_url", "https://pixabay.com/"), quote=True)
    alt = html.escape(alt_text or "Blog image", quote=True)
    user = html.escape(image_info.get("user", "Pixabay"))

    # Simple, Blogger-friendly HTML
    return (
        f'<p><img src="{image_url}" alt="{alt}" style="max-width:100%;height:auto;border-radius:8px;" /></p>\n'
        f'<p><small>Image from <a href="{page_url}" target="_blank" rel="noopener noreferrer">Pixabay</a> (by {user})</small></p>\n'
    )


def get_image_html(keyword: str, alt_text: str) -> str:
    """
    Convenience function used by main.py.
    Returns image HTML or empty string.
    """
    info = fetch_pixabay_image(keyword)
    if not info:
        return ""
    return build_image_html(info, alt_text=alt_text)
