"""
blogger_publisher.py

Publishes posts to Blogger using Blogger API v3 + OAuth 2.0 (Desktop app flow).

First run:
- Reads client_secret.json
- Opens browser for Google login/consent
- Saves token.json

Next runs:
- Reuses token.json and auto-refreshes if expired
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import config

logger = logging.getLogger(__name__)

# Blogger scope: allows managing posts
SCOPES = ["https://www.googleapis.com/auth/blogger"]


class BloggerPublisherError(RuntimeError):
    """Raised when publishing to Blogger fails."""


def _load_credentials(
    client_secret_file: Path = config.CLIENT_SECRET_FILE,
    token_file: Path = config.TOKEN_FILE,
) -> Credentials:
    """
    Load OAuth credentials from token.json, refresh if needed, or run browser flow.
    """
    creds: Optional[Credentials] = None

    if token_file.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
            logger.info("Loaded existing OAuth token from %s", token_file)
        except Exception as e:
            logger.warning("Could not read token.json (%s). Will re-authenticate.", e)
            creds = None

    # Refresh or run first-time auth
    if creds and creds.expired and creds.refresh_token:
        try:
            logger.info("Refreshing expired OAuth token...")
            creds.refresh(Request())
        except Exception as e:
            logger.warning("Token refresh failed (%s). Re-authenticating...", e)
            creds = None

    if not creds or not creds.valid:
        if not client_secret_file.exists():
            raise BloggerPublisherError(
                f"Missing {client_secret_file.name}. Download your OAuth Desktop app JSON from Google Cloud "
                f"and save it as '{client_secret_file.name}' in the project folder."
            )

        logger.info("Starting OAuth browser flow (first-time setup)...")
        flow = InstalledAppFlow.from_client_secrets_file(str(client_secret_file), SCOPES)
        # Opens a local server + browser window for consent
        creds = flow.run_local_server(port=0)

        # Save token for future runs / GitHub Actions (as secret later)
        token_file.write_text(creds.to_json(), encoding="utf-8")
        logger.info("Saved OAuth token to %s", token_file)

    # If we refreshed, persist the updated token
    if creds and creds.valid and token_file.exists():
        try:
            token_file.write_text(creds.to_json(), encoding="utf-8")
        except Exception:
            # Non-fatal
            pass

    return creds


def _get_blogger_service(creds: Credentials):
    """Build Blogger API v3 service client."""
    return build("blogger", "v3", credentials=creds, cache_discovery=False)


def publish_post(
    *,
    title: str,
    content_html: str,
    labels: Optional[List[str]] = None,
    draft: bool = False,
    blog_id: str = "",
) -> Dict[str, str]:
    """
    Publish (or draft) a post to Blogger.

    Returns:
        dict with keys: id, url, status
    """
    blog_id = (blog_id or config.BLOG_ID).strip()
    if not blog_id:
        raise BloggerPublisherError("BLOG_ID is missing in .env")
    if not title.strip():
        raise BloggerPublisherError("Post title is empty")
    if not content_html.strip():
        raise BloggerPublisherError("Post content is empty")

    labels = labels or []

    try:
        creds = _load_credentials()
        service = _get_blogger_service(creds)

        body = {
            "kind": "blogger#post",
            "blog": {"id": blog_id},
            "title": title,
            "content": content_html,
            "labels": labels,
        }

        logger.info("Publishing to Blogger (draft=%s)...", draft)
        request = service.posts().insert(blogId=blog_id, body=body, isDraft=draft)
        result = request.execute()

        post_id = str(result.get("id", ""))
        url = str(result.get("url", ""))  # may be empty for drafts depending on API response
        status = "DRAFT" if draft else "LIVE"

        logger.info("Blogger publish success. status=%s id=%s url=%s", status, post_id, url or "(no public URL yet)")
        return {"id": post_id, "url": url, "status": status}

    except HttpError as e:
        # Google API errors can be verbose; show the useful part
        message = getattr(e, "error_details", None) or str(e)
        raise BloggerPublisherError(f"Blogger API error: {message}") from e
    except Exception as e:
        if isinstance(e, BloggerPublisherError):
            raise
        raise BloggerPublisherError(f"Unexpected error while publishing: {e}") from e
