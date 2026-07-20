"""
Patreon JSON API client for fetching full-video episode data.
Replaces the RSS feed source to access video attachments not exposed by RSS.

Mirrors the interface of patreon_rss.py so the rest of the pipeline is unchanged.
Based on the approach used by PatreonDownloader (C#) — PatreonPageCrawler.cs.
"""

import logging
import random
import re
import time
from datetime import datetime, timezone
from typing import Optional

import requests

log = logging.getLogger("LemonadeArchiver.PatreonAPI")

_BASE_URL = "https://www.patreon.com/api/posts"
_CREATOR_URL = "https://www.patreon.com/{creator}"
# Multiple patterns for extracting campaign ID from page HTML.
# Patreon embeds this data in different ways depending on JS bundle version.
_CAMPAIGN_ID_PATTERNS = [
    # Plain JSON: "self": "https://www.patreon.com/api/campaigns/12345"
    re.compile(r'"self"\s*:\s*"https://www\.patreon\.com/api/campaigns/(\d+)"'),
    # JSON-escaped slashes: "self": "https:\/\/www.patreon.com\/api\/campaigns\/12345"
    re.compile(r'"self"\s*:\s*"https:\\/\\/www\.patreon\.com\\/api\\/campaigns\\/(\d+)"'),
    # Broad fallback: any /api/campaigns/{id} or \/api\/campaigns\/{id} in page source
    re.compile(r'[/\\]api[/\\]campaigns[/\\](\d{4,})'),
]

# User-Agent from PatreonDownloader Program.cs
_USER_AGENT = "Patreon/126.9.0.15 (Android; Android 14; Scale/2.10)"

# Query parameters matching PatreonDownloader's CrawlStartUrl constant (PatreonPageCrawler.cs:33-41)
_BASE_PARAMS = {
    "include": (
        "user,attachments_media,campaign,"
        "poll.choices,poll.current_user_responses.user,"
        "poll.current_user_responses.choice,poll.current_user_responses.poll,"
        "access_rules.tier.null,images.null,audio.null"
    ),
    "fields[post]": (
        "change_visibility_at,comment_count,content,current_user_can_delete,"
        "current_user_can_view,current_user_has_liked,embed,image,is_paid,like_count,"
        "min_cents_pledged_to_view,post_file,post_metadata,published_at,patron_count,"
        "patreon_url,post_type,pledge_url,thumbnail_url,teaser_text,title,upgrade_url,"
        "url,was_posted_by_campaign_owner,content_json_string"
    ),
    "fields[user]": "image_url,full_name,url",
    "fields[campaign]": (
        "show_audio_post_download_links,avatar_photo_url,earnings_visibility,"
        "is_nsfw,is_monthly,name,url"
    ),
    "fields[access_rule]": "access_rule_type,amount_cents",
    "fields[media]": "id,image_urls,download_url,metadata,file_name",
    "sort": "-published_at",
    "filter[is_draft]": "false",
    "filter[contains_exclusive_posts]": "true",
    "json-api-use-default-includes": "false",
    "json-api-version": "1.0",
}

_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".m3u8"}
_AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".flac", ".wav", ".opus"}


def _build_session(cookies: dict) -> requests.Session:
    session = requests.Session()
    session.cookies.update(cookies)
    session.headers.update({
        "User-Agent": _USER_AGENT,
        "Referer": "https://www.patreon.com",
    })
    return session


def _resolve_campaign_id(session: requests.Session, creator: str) -> Optional[str]:
    # Method 1: Patreon's API with vanity filter (most reliable)
    api_url = f"https://www.patreon.com/api/campaigns?filter[vanity]={creator}&json-api-version=1.0"
    log.info(f"[PatreonAPI] Resolving campaign ID via API for creator: {creator}")
    try:
        resp = session.get(api_url, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        entries = data.get("data", [])
        if entries:
            campaign_id = entries[0].get("id")
            if campaign_id:
                log.info(f"[PatreonAPI] Discovered campaign ID: {campaign_id}")
                log.info(
                    f"[PatreonAPI] Tip: add \"campaign_id\": \"{campaign_id}\" to config.json "
                    f"to skip this lookup."
                )
                return str(campaign_id)
    except Exception as e:
        log.warning(f"[PatreonAPI] API vanity lookup failed: {e}")

    # Method 2: Scrape the creator's public page HTML
    page_url = _CREATOR_URL.format(creator=creator)
    log.info(f"[PatreonAPI] Falling back to HTML scrape: {page_url}")
    try:
        resp = session.get(page_url, timeout=30)
        resp.raise_for_status()
        html = resp.text
    except requests.RequestException as e:
        log.error(f"[PatreonAPI] Failed to fetch creator page: {e}")
        return None

    for pattern in _CAMPAIGN_ID_PATTERNS:
        match = pattern.search(html)
        if match:
            campaign_id = match.group(1)
            log.info(f"[PatreonAPI] Discovered campaign ID from HTML: {campaign_id}")
            log.info(
                f"[PatreonAPI] Tip: add \"campaign_id\": \"{campaign_id}\" to config.json "
                f"to skip this lookup."
            )
            return campaign_id

    log.error(
        "[PatreonAPI] Could not find campaign ID via API or HTML scrape. "
        "Set config.json > patreon > campaign_id manually."
    )
    return None


def _get_campaign_id(config: dict, session: requests.Session) -> Optional[str]:
    campaign_id = config.get("campaign_id")
    if campaign_id:
        return str(campaign_id)
    creator = config.get("creator", "")
    if not creator:
        log.error("[PatreonAPI] Neither campaign_id nor creator is set in config.patreon")
        return None
    return _resolve_campaign_id(session, creator)


def _build_included_index(included: list) -> dict:
    """Build {(type, id): attributes} for O(1) lookups into the sideloaded data."""
    return {
        (entry["type"], entry["id"]): entry.get("attributes", {})
        for entry in (included or [])
    }


def _infer_media_type(filename: str, url: str) -> str:
    import os
    # Strip query string before checking extension
    name = (filename or url or "").split("?")[0].lower()
    ext = os.path.splitext(name)[1]
    if ext in _VIDEO_EXTS:
        return "video/mp4"
    if ext in _AUDIO_EXTS:
        return "audio/mpeg"
    return "application/octet-stream"


def _extract_urls_from_post(post: dict, included_index: dict) -> list[dict]:
    """
    Extract candidate download URLs from a post in priority order:
    1. attachments_media (where video files are most likely)
    2. post_file (the primary file on the post)
    3. images media (lower priority)
    """
    candidates = []
    attrs = post.get("attributes", {})
    rels = post.get("relationships", {})

    # 1. attachments_media
    attachments_data = (rels.get("attachments_media") or {}).get("data") or []
    for ref in attachments_data:
        if ref.get("type") != "media":
            continue
        media_attrs = included_index.get(("media", ref["id"]), {})
        dl_url = media_attrs.get("download_url")
        filename = media_attrs.get("file_name", "")
        if dl_url:
            candidates.append({
                "url": dl_url,
                "filename": filename,
                "media_type": _infer_media_type(filename, dl_url),
            })

    # 2. post_file
    post_file = attrs.get("post_file")
    if post_file and post_file.get("url"):
        filename = post_file.get("name", "")
        candidates.append({
            "url": post_file["url"],
            "filename": filename,
            "media_type": _infer_media_type(filename, post_file["url"]),
        })

    # 3. images media
    images_data = (rels.get("images") or {}).get("data") or []
    for ref in images_data:
        if ref.get("type") != "media":
            continue
        media_attrs = included_index.get(("media", ref["id"]), {})
        dl_url = media_attrs.get("download_url")
        filename = media_attrs.get("file_name", "")
        if dl_url:
            candidates.append({
                "url": dl_url,
                "filename": filename,
                "media_type": _infer_media_type(filename, dl_url),
            })

    return candidates


def _pick_best_url(candidates: list[dict]) -> Optional[dict]:
    """Prefer video, then audio, then anything."""
    for c in candidates:
        if c["media_type"].startswith("video/"):
            return c
    for c in candidates:
        if c["media_type"].startswith("audio/"):
            return c
    return candidates[0] if candidates else None


def _parse_post(post: dict, included_index: dict) -> Optional[dict]:
    """Parse a single post into an episode dict. Returns None if the post should be skipped."""
    attrs = post.get("attributes", {})
    post_id = post.get("id", "")

    if not attrs.get("current_user_can_view", False):
        log.warning(f"[PatreonAPI] Skipping post {post_id} — account cannot view it (not subscribed?)")
        return None

    # External embeds (Vimeo, YouTube) have no downloadable file
    if attrs.get("post_type") == "video_external_url":
        log.debug(f"[PatreonAPI] Skipping post {post_id} — external video embed, no downloadable file")
        return None

    title = (attrs.get("title") or "").strip()

    published_raw = attrs.get("published_at", "")
    try:
        pub_date = datetime.fromisoformat(published_raw.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        log.warning(f"[PatreonAPI] Skipping post {post_id} '{title}' — unparseable date: {published_raw!r}")
        return None

    candidates = _extract_urls_from_post(post, included_index)
    best = _pick_best_url(candidates)
    if not best:
        log.warning(f"[PatreonAPI] Skipping post {post_id} '{title}' — no downloadable URL found")
        return None

    # Thumbnail: prefer dedicated thumbnail_url, fall back to image
    thumbnail_url = attrs.get("thumbnail_url")
    if not thumbnail_url:
        image = attrs.get("image") or {}
        thumbnail_url = image.get("large_url") or image.get("url")

    description = (attrs.get("content") or attrs.get("teaser_text") or "").strip()

    return {
        "id": post_id,
        "title": title,
        "pub_date": pub_date,
        "media_url": best["url"],
        "media_type": best["media_type"],
        "thumbnail_url": thumbnail_url,
        "description": description,
    }


def _fetch_page(
    session: requests.Session,
    url: str,
    params: Optional[dict] = None,
) -> tuple[list, list, Optional[str]]:
    """
    Fetch one page from the Patreon API.
    Returns (posts_data, included_data, next_page_url_or_none).
    """
    try:
        resp = session.get(url, params=params, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as e:
        log.error(f"[PatreonAPI] Request failed: {e}")
        if hasattr(e, "response") and e.response is not None and e.response.status_code == 403:
            log.error(
                "[PatreonAPI] 403 Forbidden — your Patreon session is invalid.\n"
                "  - If you're logged into Patreon in your browser, run:\n"
                "      python scripts/refresh_patreon_cookies.py\n"
                "    to verify which browser is being read.\n"
                "  - If logged out, log into patreon.com and re-run.\n"
                "  - For headless setups: set 'cookie_source': 'config' and paste\n"
                "    fresh cookies into config.patreon.cookies."
            )
        return [], [], None

    try:
        data = resp.json()
    except ValueError as e:
        log.error(f"[PatreonAPI] Failed to parse JSON: {e}")
        return [], [], None

    posts = data.get("data", [])
    included = data.get("included", [])
    next_url = (data.get("links") or {}).get("next")
    return posts, included, next_url


def fetch_episodes(config: dict, since_date: datetime) -> list[dict]:
    """
    Fetch episodes from the Patreon JSON API published on or after since_date.

    Args:
        config: The config["patreon"] dict, containing cookies, creator/campaign_id.
        since_date: Timezone-aware datetime; episodes older than this are ignored.

    Returns:
        List of episode dicts sorted oldest-first, each with:
          id, title, pub_date (datetime), media_url, media_type, thumbnail_url, description
    """
    cookies = config.get("cookies") or {}
    if not cookies.get("session_id"):
        log.error(
            "[PatreonAPI] No session_id cookie available. "
            "main.py should call load_patreon_cookies before fetch_episodes."
        )
        return []

    if since_date.tzinfo is None:
        since_date = since_date.replace(tzinfo=timezone.utc)

    session = _build_session(cookies)
    campaign_id = _get_campaign_id(config, session)
    if not campaign_id:
        return []

    first_page_params = dict(_BASE_PARAMS)
    first_page_params["filter[campaign_id]"] = campaign_id

    log.info(f"[PatreonAPI] Fetching posts for campaign {campaign_id} since {since_date.date()}")

    episodes = []
    page = 0
    next_url: Optional[str] = None
    next_params: Optional[dict] = first_page_params
    done = False

    while not done:
        page += 1
        log.debug(f"[PatreonAPI] Page {page}")

        # First page uses base URL + params dict; subsequent pages follow next_url directly
        fetch_url = next_url or _BASE_URL
        posts, included, next_url = _fetch_page(session, fetch_url, params=next_params)
        next_params = None  # only pass params on the first call

        if not posts:
            break

        included_index = _build_included_index(included)

        for post in posts:
            episode = _parse_post(post, included_index)
            if episode is None:
                continue

            # API returns newest-first; stop once we're past the cutoff
            if episode["pub_date"] < since_date:
                log.debug(f"[PatreonAPI] Reached posts older than {since_date.date()}, stopping")
                done = True
                break

            episodes.append(episode)

        if next_url and not done:
            time.sleep(random.uniform(0.5, 1.0))

    # Return chronological order (oldest first) for sequential uploading
    episodes.sort(key=lambda e: e["pub_date"])
    log.info(f"[PatreonAPI] {len(episodes)} episode(s) on or after {since_date.date()}")
    return episodes


if __name__ == "__main__":
    import json
    import sys

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    from patreon_auth import load_patreon_cookies, PatreonAuthError

    config_path = sys.argv[1] if len(sys.argv) > 1 else "config.json"
    with open(config_path) as f:
        full_config = json.load(f)

    patreon_cfg = full_config["patreon"]
    try:
        load_patreon_cookies(patreon_cfg)
    except PatreonAuthError as e:
        print(f"Patreon auth failed:\n{e}")
        sys.exit(1)

    start_date_str = full_config["settings"].get("start_date", "2026-03-10")
    since = datetime.fromisoformat(start_date_str).replace(tzinfo=timezone.utc)

    episodes = fetch_episodes(patreon_cfg, since)
    print(f"\nFound {len(episodes)} episode(s):")
    for ep in episodes:
        print(f"  [{ep['pub_date'].date()}] {ep['title']} — {ep['media_type']} — {ep['media_url'][:80]}...")
