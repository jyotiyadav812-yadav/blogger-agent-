"""
blog_writer.py

Uses Groq API to generate a Hinglish blog post and returns structured JSON.

Output schema (dict):
{
  "title": str,
  "content_html": str,   # clean HTML body only (no markdown)
  "labels": [str, ...],  # 3-5 labels
  "image_keyword": str,  # English keyword for Pixabay
  "meta_description": str (optional)
}
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, List

import requests

import config

logger = logging.getLogger(__name__)

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"


class BlogWriterError(RuntimeError):
    """Raised when the blog writer cannot generate a valid post."""


def _strip_code_fences(text: str) -> str:
    """Remove ```json ... ``` fences if the model adds them."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _extract_json_object(text: str) -> Dict[str, Any]:
    """Parse JSON object from model output, with a loose fallback."""
    cleaned = _strip_code_fences(text)
    try:
        return json.loads(cleaned)
    except Exception:
        pass

    # Fallback: grab the first {...} block
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if not match:
        raise ValueError("Model response did not contain a JSON object.")
    return json.loads(match.group(0))


def _word_count_from_html(html: str) -> int:
    """Rough word count from HTML."""
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text).strip()
    return len(text.split()) if text else 0


def _sanitize_labels(labels: Any) -> List[str]:
    """Clean labels into a simple list of 3-5 short strings."""
    if isinstance(labels, str):
        labels = [part.strip() for part in labels.split(",")]
    if not isinstance(labels, list):
        return ["AI", "Tech", "Students"]
    cleaned = []
    for label in labels:
        if not isinstance(label, str):
            continue
        label = label.strip().strip("#")
        label = re.sub(r"\s+", " ", label)
        if label:
            cleaned.append(label[:30])
    # Deduplicate while preserving order
    seen = set()
    unique = []
    for l in cleaned:
        key = l.lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(l)
    if len(unique) < 3:
        for fallback in ["AI Tools", "Tech News", "Student Career", "India"]:
            if fallback.lower() not in seen:
                unique.append(fallback)
                seen.add(fallback.lower())
            if len(unique) >= 3:
                break
    return unique[:5]


def _basic_html_cleanup(html: str) -> str:
    """Light cleanup to keep output safe/simple."""
    html = html.strip()
    # Remove markdown code fences if any slipped in
    html = re.sub(r"^```(?:html)?\s*", "", html, flags=re.IGNORECASE)
    html = re.sub(r"\s*```$", "", html)
    # Remove script/style tags just in case
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.IGNORECASE | re.DOTALL)
    html = re.sub(r"<style\b[^>]*>.*?</style>", "", html, flags=re.IGNORECASE | re.DOTALL)
    return html.strip()


def _validate_post(data: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize the model's JSON output."""
    title = str(data.get("title", "")).strip()
    content_html = _basic_html_cleanup(str(data.get("content_html", "")).strip())
    labels = _sanitize_labels(data.get("labels", []))
    image_keyword = str(data.get("image_keyword", "")).strip() or "technology students India"
    meta_description = str(data.get("meta_description", "")).strip()

    if not title:
        raise ValueError("Missing 'title' in model output.")
    if not content_html:
        raise ValueError("Missing 'content_html' in model output.")
    if "<h2" not in content_html.lower():
        raise ValueError("content_html must include H2 sections.")
    if "<p" not in content_html.lower():
        raise ValueError("content_html must include paragraph tags.")

    word_count = _word_count_from_html(content_html)
    if word_count < 450:
        # Too short; likely bad/partial output
        raise ValueError(f"Generated post is too short ({word_count} words).")

    return {
        "title": title,
        "content_html": content_html,
        "labels": labels,
        "image_keyword": image_keyword,
        "meta_description": meta_description,
        "word_count": word_count,
    }


def _build_prompt(topic_title: str, topic_source: str = "", topic_url: str = "") -> str:
    """Create the prompt for Groq."""
    return f"""
You are an expert Indian blogger.

Write a blog post for this topic:
- Topic: {topic_title}
- Source: {topic_source}
- Source URL: {topic_url}

NICHE:
{config.NICHE}

LANGUAGE/TONE (VERY IMPORTANT):
- Write in HINGLISH (Hindi words written in Roman/English script mixed with English words).
- Do NOT use Devanagari script.
- Tone should be friendly, simple, and conversational like young Indians on social media.
- Example style: "Aaj ke time mein AI tools ne students ki life kaafi easy bana di hai."

CONTENT RULES:
- Use the trending news only as inspiration. Write original content.
- Do NOT copy any article text.
- Do NOT invent facts, numbers, prices, dates, or statistics. If unsure, keep it general.
- Make it useful for Indian students/readers.
- Length: {config.TARGET_WORDS_MIN}-{config.TARGET_WORDS_MAX} words.

REQUIRED STRUCTURE:
- Catchy Hinglish title
- Short intro paragraph
- 4 to 6 H2 sections (use <h2> tags)
- Practical tips or examples
- A short FAQ section with 2-3 questions (use <h2>FAQ</h2> and <h3> for questions)
- Conclusion with a call to action
- 3 to 5 labels
- 1 English image keyword for Pixabay

OUTPUT FORMAT (STRICT):
Return ONLY valid JSON with this exact shape:
{{
  "title": "...",
  "content_html": "<p>...</p><h2>...</h2>...",
  "labels": ["...", "...", "..."],
  "image_keyword": "..."
}}

HTML RULES:
- content_html must be clean HTML body only.
- Allowed tags: p, h2, h3, ul, ol, li, strong, em, br, a
- No markdown, no code fences, no <html>, no <head>, no <body>.
""".strip()


def _call_groq(prompt: str, timeout: int = 60) -> str:
    """Call Groq chat completions API and return the raw text response."""
    if not config.GROQ_API_KEY:
        raise BlogWriterError("GROQ_API_KEY is missing in .env")

    headers = {
        "Authorization": f"Bearer {config.GROQ_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": config.GROQ_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a helpful blog writer for an Indian audience. "
                    "Always return strict JSON only when asked."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.7,
        "max_tokens": 2800,
    }

    resp = requests.post(GROQ_CHAT_URL, headers=headers, json=payload, timeout=timeout)
    if resp.status_code >= 400:
        # Show a helpful but safe error
        raise BlogWriterError(f"Groq API error {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def generate_blog_post(topic: Dict[str, str], max_retries: int = 3) -> Dict[str, Any]:
    """
    Generate a blog post for the given topic.

    Args:
        topic: dict with keys title, source, url (from topic_finder)
        max_retries: number of attempts for bad JSON / API hiccups

    Returns:
        Validated blog post dict.
    """
    topic_title = (topic.get("title") or "").strip()
    topic_source = (topic.get("source") or "").strip()
    topic_url = (topic.get("url") or "").strip()
    if not topic_title:
        raise BlogWriterError("Topic title is empty.")

    prompt = _build_prompt(topic_title, topic_source, topic_url)
    last_error: Exception | None = None

    for attempt in range(1, max_retries + 1):
        try:
            logger.info("Generating blog post with Groq (attempt %d/%d)...", attempt, max_retries)
            raw = _call_groq(prompt)
            parsed = _extract_json_object(raw)
            post = _validate_post(parsed)

            # Soft length warning (not a hard fail)
            wc = post["word_count"]
            if wc < config.TARGET_WORDS_MIN or wc > config.TARGET_WORDS_MAX:
                logger.warning("Post word count is %d (target %d-%d).", wc, config.TARGET_WORDS_MIN, config.TARGET_WORDS_MAX)

            logger.info("Blog post generated: '%s' (%d words)", post["title"], wc)
            return post
        except Exception as e:
            last_error = e
            logger.warning("Blog generation attempt %d failed: %s", attempt, e)
            if attempt < max_retries:
                sleep_s = 2 * attempt
                logger.info("Retrying in %d seconds...", sleep_s)
                time.sleep(sleep_s)

    raise BlogWriterError(f"Failed to generate a valid blog post after {max_retries} attempts: {last_error}")
