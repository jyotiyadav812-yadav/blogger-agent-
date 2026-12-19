"""
topic_finder.py

Finds one fresh, niche-relevant topic for today's blog post.
Sources (in order):
1) Google Trends daily trending RSS for India (geo=IN)
2) Google News RSS (India) trending feed
3) Google News RSS search for niche fallback queries (max 2 searches/run)
4) Optional: Google Custom Search API (only if GOOGLE_API_KEY + GOOGLE_CX are set)
5) Groq suggestion (fallback)

The function returns a dict with: title, source, url (optional).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import quote_plus

import feedparser
import requests

import config

logger = logging.getLogger(__name__)


@dataclass
class Topic:
    title: str
    source: str
    url: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {"title": self.title, "source": self.source, "url": self.url}


def _normalize(text: str) -> str:
    """Normalize text for duplicate checks."""
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _is_niche_related(title: str) -> bool:
    """Return True if the title matches any configured niche keyword."""
    lower = f" {title.lower()} "
    for kw in config.NICHE_KEYWORDS:
        kw = kw.lower().strip()
        if not kw:
            continue
        # Simple substring match works well for short headlines.
        if kw in lower:
            return True
    return False


def load_used_topics(path: Path = config.USED_TOPICS_FILE) -> List[Dict[str, Any]]:
    """Load used topics history from JSON. Returns an empty list if missing/corrupt."""
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
    except Exception as e:
        logger.warning("Could not read %s (%s). Starting with empty history.", path, e)
    return []


def save_used_topic(topic: Topic, path: Path = config.USED_TOPICS_FILE) -> None:
    """Append a topic to used_topics.json (keeps file small)."""
    history = load_used_topics(path)
    entry = {
        "title": topic.title,
        "normalized": _normalize(topic.title),
        "source": topic.source,
        "url": topic.url,
        "used_at": datetime.now(timezone.utc).isoformat(),
    }
    history.append(entry)
    # Keep only the most recent N items
    history = history[-config.MAX_TOPIC_HISTORY :]
    path.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("Saved topic to history: %s", path)


def _is_duplicate(title: str, used_topics: Iterable[Dict[str, Any]]) -> bool:
    """Check if a topic was already used (normalized comparison)."""
    n = _normalize(title)
    if not n:
        return True
    for item in used_topics:
        if item.get("normalized") == n:
            return True
        # Extra safety: similar titles with same normalized form
        if _normalize(str(item.get("title", ""))) == n:
            return True
    return False


def _fetch_feed_entries(url: str, source_name: str, timeout: int = 15) -> List[Topic]:
    """Fetch and parse an RSS/Atom feed into Topic objects."""
    logger.info("Fetching feed: %s", url)
    try:
        resp = requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0 (BloggerAgent)"})
        resp.raise_for_status()
    except Exception as e:
        logger.warning("Feed request failed (%s): %s", source_name, e)
        return []

    feed = feedparser.parse(resp.content)
    topics: List[Topic] = []
    for entry in feed.entries:
        title = (entry.get("title") or "").strip()
        link = (entry.get("link") or "").strip()
        if title:
            topics.append(Topic(title=title, source=source_name, url=link))
    logger.info("Found %d entries from %s", len(topics), source_name)
    return topics


def _get_google_news_search_topics(queries: List[str], max_searches: int = 2) -> List[Topic]:
    """
    Use Google News RSS search (no API key). We limit searches to max_searches per run.
    """
    topics: List[Topic] = []
    for query in queries[:max_searches]:
        # Google News RSS search endpoint
        url = (
            "https://news.google.com/rss/search?q="
            + quote_plus(query)
            + "&hl=en-IN&gl=IN&ceid=IN:en"
        )
        topics.extend(_fetch_feed_entries(url, source_name=f"Google News Search: {query}"))
    return topics


def _get_google_custom_search_topics(query: str, max_results: int = 5) -> List[Topic]:
    """Optional: Use Google Custom Search API if keys are configured."""
    if not config.has_google_custom_search():
        return []
    logger.info("Trying Google Custom Search API for topic ideas...")
    endpoint = "https://www.googleapis.com/customsearch/v1"
    params = {
        "key": config.GOOGLE_API_KEY,
        "cx": config.GOOGLE_CX,
        "q": query,
        "num": max_results,
        "dateRestrict": "d2",  # last 2 days
    }
    try:
        resp = requests.get(endpoint, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        logger.warning("Google Custom Search failed: %s", e)
        return []

    topics: List[Topic] = []
    for item in data.get("items", []):
        title = (item.get("title") or "").strip()
        link = (item.get("link") or "").strip()
        if title:
            topics.append(Topic(title=title, source="Google Custom Search", url=link))
    logger.info("Google Custom Search returned %d items", len(topics))
    return topics


def _ask_groq_for_topic() -> Optional[Topic]:
    """Last fallback: ask Groq to suggest one fresh niche topic."""
    if not config.GROQ_API_KEY:
        logger.warning("GROQ_API_KEY missing; cannot ask Groq for topic fallback.")
        return None

    prompt = f"""
You are helping an Indian blogging assistant.
Suggest ONE fresh, specific blog topic for this niche:
{config.NICHE}

Rules:
- Return ONLY a JSON object: {{"title": "...", "reason": "..."}}
- Topic must be practical and timely for Indian audience.
- Focus on AI tools, technology news, or student career tips.
- No quotes around the whole response except valid JSON.
- Keep title under 90 characters.
""".strip()

    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {config.GROQ_API_KEY}", "Content-Type": "application/json"}
    payload = {
        "model": config.GROQ_MODEL,
        "messages": [
            {"role": "system", "content": "You suggest fresh blog topics and return strict JSON only."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.8,
        "max_tokens": 200,
    }
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=30)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        # Try to parse JSON from the response
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if not match:
            return None
        obj = json.loads(match.group(0))
        title = (obj.get("title") or "").strip()
        if title:
            return Topic(title=title, source="Groq Suggestion", url="")
    except Exception as e:
        logger.warning("Groq topic fallback failed: %s", e)
    return None


def _pick_first_fresh_niche_topic(topics: List[Topic], used_topics: List[Dict[str, Any]]) -> Optional[Topic]:
    """Pick the first topic that matches niche and is not used before."""
    for topic in topics:
        if not topic.title:
            continue
        if not _is_niche_related(topic.title):
            continue
        if _is_duplicate(topic.title, used_topics):
            logger.info("Skipping duplicate topic: %s", topic.title)
            continue
        return topic
    return None


def _pick_first_fresh_topic(topics: List[Topic], used_topics: List[Dict[str, Any]]) -> Optional[Topic]:
    """Pick first unused topic (no niche filter). Used as a softer fallback."""
    for topic in topics:
        if topic.title and not _is_duplicate(topic.title, used_topics):
            return topic
    return None


def get_trending_topic() -> Topic:
    """
    Main function used by main.py.
    Returns one fresh Topic. Raises RuntimeError if nothing could be found.
    """
    used_topics = load_used_topics()
    logger.info("Loaded %d used topics from history.", len(used_topics))

    # 1) Google Trends India RSS
    trends_topics = _fetch_feed_entries(config.GOOGLE_TRENDS_IN_RSS, "Google Trends IN")
    chosen = _pick_first_fresh_niche_topic(trends_topics, used_topics)
    if chosen:
        logger.info("Selected topic from Google Trends: %s", chosen.title)
        return chosen

    # 2) Google News RSS (India)
    news_topics = _fetch_feed_entries(config.GOOGLE_NEWS_RSS, "Google News IN")
    chosen = _pick_first_fresh_niche_topic(news_topics, used_topics)
    if chosen:
        logger.info("Selected topic from Google News RSS: %s", chosen.title)
        return chosen

    # 3) Google News RSS search fallback (max 2 searches per run)
    logger.info("No niche-matching trending topic found. Trying Google News search fallback...")
    search_topics = _get_google_news_search_topics(config.FALLBACK_SEARCH_QUERIES, max_searches=2)
    chosen = _pick_first_fresh_niche_topic(search_topics, used_topics)
    if chosen:
        logger.info("Selected topic from Google News search fallback: %s", chosen.title)
        return chosen

    # 4) Optional Google Custom Search API (if configured)
    if config.has_google_custom_search():
        for query in config.FALLBACK_SEARCH_QUERIES[:2]:
            cse_topics = _get_google_custom_search_topics(query, max_results=5)
            chosen = _pick_first_fresh_niche_topic(cse_topics, used_topics)
            if chosen:
                logger.info("Selected topic from Google Custom Search: %s", chosen.title)
                return chosen

    # 5) Groq suggestion fallback
    logger.info("Trying Groq fallback to suggest a fresh topic...")
    for _ in range(3):  # a few tries to avoid duplicates
        groq_topic = _ask_groq_for_topic()
        if groq_topic and _is_niche_related(groq_topic.title) and not _is_duplicate(groq_topic.title, used_topics):
            logger.info("Selected topic from Groq suggestion: %s", groq_topic.title)
            return groq_topic
        if groq_topic and not _is_duplicate(groq_topic.title, used_topics):
            # Accept even if keyword filter misses; Groq was asked for niche.
            logger.info("Selected Groq topic (niche-assumed): %s", groq_topic.title)
            return groq_topic

    # Last resort: any fresh trending topic at all (better than failing)
    chosen = _pick_first_fresh_topic(trends_topics + news_topics + search_topics, used_topics)
    if chosen:
        logger.warning("Falling back to a fresh non-filtered trending topic: %s", chosen.title)
        return chosen

    raise RuntimeError("Could not find a fresh topic. Try again later or clear used_topics.json.")
