"""
Patreon RSS feed parser for Lemonade Stand podcast episodes.
Fetches and filters episodes from the patron RSS feed.
"""

import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

import requests

log = logging.getLogger("LemonadeArchiver.Patreon")

# RSS namespaces used by Patreon podcast feeds
NS = {
    "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    "media":  "http://search.yahoo.com/mrss/",
    "atom":   "http://www.w3.org/2005/Atom",
}


def _parse_pub_date(raw: str) -> Optional[datetime]:
    """Parse an RFC 2822 pubDate string into a timezone-aware datetime."""
    try:
        return parsedate_to_datetime(raw)
    except Exception:
        return None


def _pick_enclosure(item: ET.Element) -> Optional[dict]:
    """
    Return the best enclosure from an RSS item.
    Prefers video/* over audio/*, falls back to whatever is present.
    Returns dict with 'url' and 'type', or None if no enclosure found.
    """
    enclosures = item.findall("enclosure")
    if not enclosures:
        return None

    video = None
    audio = None
    for enc in enclosures:
        mime = enc.get("type", "")
        entry = {"url": enc.get("url", ""), "type": mime}
        if mime.startswith("video/"):
            video = entry
        elif mime.startswith("audio/"):
            audio = entry

    return video or audio


def _get_thumbnail(item: ET.Element) -> Optional[str]:
    """Extract episode thumbnail/artwork URL."""
    # Try itunes:image first
    itunes_image = item.find("itunes:image", NS)
    if itunes_image is not None:
        href = itunes_image.get("href")
        if href:
            return href

    # Try media:thumbnail
    media_thumb = item.find("media:thumbnail", NS)
    if media_thumb is not None:
        url = media_thumb.get("url")
        if url:
            return url

    return None


def fetch_episodes(rss_url: str, since_date: datetime) -> list[dict]:
    """
    Fetch episodes from the Patreon RSS feed published on or after since_date.

    Args:
        rss_url: Full patron RSS URL including auth token.
        since_date: Timezone-aware datetime; episodes older than this are ignored.

    Returns:
        List of episode dicts sorted oldest-first, each with:
          id, title, pub_date (datetime), media_url, media_type, thumbnail_url, description
    """
    log.info(f"[Patreon] Fetching RSS feed...")

    try:
        resp = requests.get(rss_url, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as e:
        log.error(f"[Patreon] Failed to fetch RSS feed: {e}")
        return []

    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError as e:
        log.error(f"[Patreon] Failed to parse RSS XML: {e}")
        return []

    channel = root.find("channel")
    if channel is None:
        log.error("[Patreon] RSS feed has no <channel> element")
        return []

    items = channel.findall("item")
    log.info(f"[Patreon] Found {len(items)} total items in feed")

    # Make since_date offset-aware if it isn't already
    if since_date.tzinfo is None:
        since_date = since_date.replace(tzinfo=timezone.utc)

    episodes = []
    for item in items:
        title = (item.findtext("title") or "").strip()
        guid  = (item.findtext("guid")  or "").strip()
        pub_raw = item.findtext("pubDate") or ""
        pub_date = _parse_pub_date(pub_raw)

        if not pub_date:
            log.warning(f"[Patreon] Skipping '{title}' — unparseable pubDate: {pub_raw!r}")
            continue

        if pub_date < since_date:
            log.debug(f"[Patreon] Skipping '{title}' — published {pub_date.date()} (before cutoff)")
            continue

        enclosure = _pick_enclosure(item)
        if not enclosure:
            log.warning(f"[Patreon] Skipping '{title}' — no enclosure found")
            continue

        description = (item.findtext("description") or "").strip()

        episodes.append({
            "id":           guid or title,  # guid is the stable unique key
            "title":        title,
            "pub_date":     pub_date,
            "media_url":    enclosure["url"],
            "media_type":   enclosure["type"],
            "thumbnail_url": _get_thumbnail(item),
            "description":  description,
        })

    # Oldest first so we upload in chronological order
    episodes.sort(key=lambda e: e["pub_date"])

    log.info(f"[Patreon] {len(episodes)} episode(s) on or after {since_date.date()}")
    return episodes
