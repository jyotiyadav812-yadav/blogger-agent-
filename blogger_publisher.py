"""
blogger_publisher.py

Publishes posts to Blogger using Blogger API v3.

Auth priority:
1) .env OAuth credentials (no browser flow):
   - GOOGLE_CLIENT_ID / CLIENT_ID
   - GOOGLE_CLIENT_SECRET / CLIENT_SECRET
   - GOOGLE_REFRESH_TOKEN / REFRESH_TOKEN
   Uses google.oauth2.credentials.Credentials and refreshes via
   https://oauth2.googleapis.com/token
2) Fallback: client_secret.json + token.json browser flow (local/manual use)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import config

logger = logging.getLogger(__name__)

# Blogger scope: allows managing posts
SCOPES = ["https://www.googleapis.com/auth/blogger"]
TOKEN_URI = "https://oauth2.googleapis.com/token"


class BloggerPublisherError(RuntimeError):
    """Raised when publishing to Blogger fails."""


def _load_credentials_from_env() -> Optional[Credentials]:
    """Build Credentials from .env (no browser flow) and refresh access token."""
    client_id = getattr(config, "GOOGLE_CLIENT_ID", "").strip()
    client_secret = getattr(config, "GOOGLE_CLIENT_SECRET", "").strip()
    refresh_token = getattr(config, "GOOGLE_REFRESH_TOKEN", "").strip()

    if not (client_id and client_secret and refresh_token):
        return None

    logger.info("Using Google OAuth credentials from .env (no browser flow).")
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri=TOKEN_URI,
        client_id=client_id,
        client_secret=client_secret,
        scopes=SCOPES,
    )

    try:
        creds.refresh(Request())
        logger.info("Access token refreshed successfully.")
    except Exception as e:
        raise BloggerPublisherError(
            "Failed to refresh Google access token from .env credentials. "
            "Check GOOGLE_CLIENT_ID/GOOGLE_CLIENT_SECRET/GOOGLE_REFRESH_TOKEN (or CLIENT_ID/CLIENT_SECRET/REFRESH_TOKEN). "
            f"Details: {e}"
        ) from e

    return creds


def _load_credentials_from_files(
    client_secret_file: Path = config.CLIENT_SECRET_FILE,
    token_file: Path = config.TOKEN_FILE,
) -> Credentials:
    """
    Fallback: Load OAuth credentials from token.json, refresh if needed, or run browser flow.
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
                "Blogger auth not configured. Either set GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN in .env "
                "or provide client_secret.json/token.json for browser OAuth flow."
            )

        logger.info("Starting OAuth browser flow (fallback)...")
        flow = InstalledAppFlow.from_client_secrets_file(str(client_secret_file), SCOPES)
        creds = flow.run_local_server(port=0)
        token_file.write_text(creds.to_json(), encoding="utf-8")
        logger.info("Saved OAuth token to %s", token_file)

    # If we refreshed, persist the updated token
    if creds and creds.valid and token_file.exists():
        try:
            token_file.write_text(creds.to_json(), encoding="utf-8")
        except Exception:
            pass

    return creds


def _load_credentials() -> Credentials:
    """Load credentials from env first, then fallback to local OAuth files."""
    env_creds = _load_credentials_from_env()
    if env_creds is not None:
        return env_creds
    return _load_credentials_from_files()


def _get_blogger_service(creds: Credentials):
    """Build Blogger API v3 service client."""
    return build("blogger", "v3", credentials=creds, cache_discovery=False)


def _get_service_and_blog_id(blog_id: str = "") -> Tuple[Any, str]:
    """Return an authenticated Blogger service and validated blog id."""
    blog_id = (blog_id or config.BLOG_ID).strip()
    if not blog_id:
        raise BloggerPublisherError("BLOG_ID (or BLOGGER_BLOG_ID) is missing in .env")
    creds = _load_credentials()
    return _get_blogger_service(creds), blog_id


def list_posts(
    *,
    blog_id: str = "",
    max_results: int = 50,
    status: str = "LIVE",
    fetch_bodies: bool = True,
) -> List[Dict[str, Any]]:
    """List Blogger posts (newest first by default) using the Blogger API."""
    try:
        service, bid = _get_service_and_blog_id(blog_id)
        posts: List[Dict[str, Any]] = []
        page_token: Optional[str] = None

        while len(posts) < max_results:
            remaining = max_results - len(posts)
            params: Dict[str, Any] = {
                "blogId": bid,
                "maxResults": min(remaining, 50),
                "fetchBodies": fetch_bodies,
                "status": (status or "LIVE").upper(),
            }
            if page_token:
                params["pageToken"] = page_token

            response = service.posts().list(**params).execute()
            items = response.get("items", []) or []
            posts.extend(items)
            page_token = response.get("nextPageToken")
            if not page_token or not items:
                break

        return posts[:max_results]
    except HttpError as e:
        message = getattr(e, "error_details", None) or str(e)
        raise BloggerPublisherError(f"Blogger API error while listing posts: {message}") from e
    except Exception as e:
        if isinstance(e, BloggerPublisherError):
            raise
        raise BloggerPublisherError(f"Unexpected error while listing posts: {e}") from e


def update_post_content(
    post_id: str,
    content_html: str,
    *,
    blog_id: str = "",
) -> Dict[str, str]:
    """Patch only the content of an existing Blogger post."""
    if not post_id.strip():
        raise BloggerPublisherError("Post id is empty")
    if not content_html.strip():
        raise BloggerPublisherError("Post content is empty")

    try:
        service, bid = _get_service_and_blog_id(blog_id)
        result = service.posts().patch(
            blogId=bid,
            postId=post_id,
            body={"content": content_html},
        ).execute()
        logger.info("Blogger post updated: id=%s url=%s", post_id, result.get("url", ""))
        return {
            "id": str(result.get("id", post_id)),
            "url": str(result.get("url", "")),
            "status": str(result.get("status", "")),
        }
    except HttpError as e:
        message = getattr(e, "error_details", None) or str(e)
        raise BloggerPublisherError(f"Blogger API error while updating post {post_id}: {message}") from e
    except Exception as e:
        if isinstance(e, BloggerPublisherError):
            raise
        raise BloggerPublisherError(f"Unexpected error while updating post {post_id}: {e}") from e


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
        raise BloggerPublisherError("BLOG_ID (or BLOGGER_BLOG_ID) is missing in .env")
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
