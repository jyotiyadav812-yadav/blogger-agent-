"""
config.py

Central place for loading settings from .env and storing simple constants.
Beginner tip: keep settings here so other files stay clean and easy to read.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List

from dotenv import load_dotenv

# Project paths
BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
IMAGES_DIR = BASE_DIR / "images"
USED_TOPICS_FILE = BASE_DIR / "used_topics.json"
TOKEN_FILE = BASE_DIR / "token.json"
CLIENT_SECRET_FILE = BASE_DIR / "client_secret.json"

# Load environment variables from .env in the project root
load_dotenv(BASE_DIR / ".env")

# --- Required settings (from .env) ---
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant").strip()
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY", "").strip()
UNSPLASH_ACCESS_KEY = os.getenv("UNSPLASH_ACCESS_KEY", "").strip()
# Support both names
BLOG_ID = (os.getenv("BLOG_ID", "") or os.getenv("BLOGGER_BLOG_ID", "")).strip()

# Google OAuth credentials (preferred: no browser flow)
GOOGLE_CLIENT_ID = (os.getenv("GOOGLE_CLIENT_ID", "") or os.getenv("CLIENT_ID", "")).strip()
GOOGLE_CLIENT_SECRET = (os.getenv("GOOGLE_CLIENT_SECRET", "") or os.getenv("CLIENT_SECRET", "")).strip()
GOOGLE_REFRESH_TOKEN = (os.getenv("GOOGLE_REFRESH_TOKEN", "") or os.getenv("REFRESH_TOKEN", "")).strip()

# --- Optional settings ---
# Google Custom Search (used only if BOTH are present)
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "").strip()
GOOGLE_CX = os.getenv("GOOGLE_CX", "").strip()



# Niche text (can be edited in .env)
NICHE = os.getenv(
    "NICHE",
    "AI tools, technology news, and student career tips for an Indian audience",
).strip()

# Language/style setting (blog_writer uses Hinglish regardless, but we keep it configurable)
BLOG_LANGUAGE = os.getenv("BLOG_LANGUAGE", "hinglish").strip().lower()

# --- Topic discovery settings ---
# Google Trends daily trending RSS for India
GOOGLE_TRENDS_IN_RSS = "https://trends.google.com/trending/rss?geo=IN"

# Google News RSS (India English). You can also use hl=hi&gl=IN&ceid=IN:hi for Hindi headlines.
GOOGLE_NEWS_RSS = "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"

# Keywords used to keep only niche-related trending topics.
# Edit this list any time to tune filtering.
NICHE_KEYWORDS: List[str] = [
    # AI / tech
    "ai",
    "artificial intelligence",
    "chatgpt",
    "gemini",
    "copilot",
    "machine learning",
    "tech",
    "technology",
    "gadget",
    "smartphone",
    "phone",
    "laptop",
    "app",
    "software",
    "coding",
    "programming",
    "developer",
    "python",
    "google",
    "microsoft",
    "openai",
    # career / students / education (India-focused)
    "student",
    "students",
    "career",
    "job",
    "jobs",
    "internship",
    "internships",
    "placement",
    "resume",
    "interview",
    "skill",
    "skills",
    "course",
    "courses",
    "exam",
    "exams",
    "college",
    "university",
    "scholarship",
    "government job",
    "sarkari",
    "free tool",
    "free tools",
]

# Fallback search keywords for Google News RSS search (max 2 used per run)
FALLBACK_SEARCH_QUERIES: List[str] = [
    "AI tools for students India",
    "technology news India students careers",
    "free AI tools India",
]

# --- Writing settings ---
TARGET_WORDS_MIN = 700
TARGET_WORDS_MAX = 1000
MAX_TOPIC_HISTORY = 300  # keep used_topics.json from growing forever

# Portfolio link to include in selected posts
PORTFOLIO_URL = os.getenv("PORTFOLIO_URL", "https://my-portfolio-portfolio-psi.vercel.app/").strip()
# "odd" = 1st,3rd,5th... posts get link; "even" = 2nd,4th...
PORTFOLIO_LINK_RULE = os.getenv("PORTFOLIO_LINK_RULE", "odd").strip().lower()
PORTFOLIO_LINK_TEXT = os.getenv("PORTFOLIO_LINK_TEXT", "Mera Portfolio Dekho").strip()
POST_STATS_FILE = BASE_DIR / "post_stats.json"


def ensure_directories() -> None:
    """Create folders that the app expects to exist."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)


def validate_required_settings(*, require_pixabay: bool = True, require_blog: bool = True) -> None:
    """
    Validate required .env values. We validate only what the current command needs.
    For --dry-run, Blogger settings are not required.
    """
    missing = []
    if not GROQ_API_KEY:
        missing.append("GROQ_API_KEY")
    if not GROQ_MODEL:
        missing.append("GROQ_MODEL")
    if require_pixabay and not PIXABAY_API_KEY:
        # Image is optional in behavior, but key is expected by project setup.
        # We warn in code paths instead of hard-failing.
        pass
    if require_blog and not BLOG_ID:
        missing.append("BLOG_ID (or BLOGGER_BLOG_ID)")
    if require_blog:
        oauth_from_env = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET and GOOGLE_REFRESH_TOKEN)
        oauth_from_files = TOKEN_FILE.exists() or CLIENT_SECRET_FILE.exists()
        if not oauth_from_env and not oauth_from_files:
            missing.append(
                "Google OAuth credentials: either GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET + "
                "GOOGLE_REFRESH_TOKEN (or CLIENT_ID/CLIENT_SECRET/REFRESH_TOKEN), "
                "or client_secret.json/token.json"
            )

    if missing:
        raise ValueError(
            "Missing required .env settings: "
            + ", ".join(missing)
            + ". Please copy .env.example to .env and fill the values."
        )


def has_google_custom_search() -> bool:
    """Return True if optional Google Custom Search credentials are available."""
    return bool(GOOGLE_API_KEY and GOOGLE_CX)
