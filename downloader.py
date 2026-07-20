"""
Episode downloader for Lemonade Stand.
Downloads media files from Patreon CDN URLs with a progress bar.
"""

import os
import re
import sys
import logging
import tempfile
from pathlib import Path
from typing import Optional

import requests
import yt_dlp

log = logging.getLogger("LemonadeArchiver.Downloader")


def format_size(bytes_val: float) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if bytes_val < 1024:
            return f"{bytes_val:.1f}{unit}"
        bytes_val /= 1024
    return f"{bytes_val:.1f}TB"


def format_time(seconds: float) -> str:
    if seconds < 60:
        return f"{int(seconds)}s"
    elif seconds < 3600:
        return f"{int(seconds // 60)}m {int(seconds % 60)}s"
    else:
        return f"{int(seconds // 3600)}h {int((seconds % 3600) // 60)}m"


def _bar_chars() -> tuple[str, str]:
    """Unicode block chars if stdout can encode them, ASCII otherwise (e.g. cp1252 console)."""
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        "█░".encode(enc)
        return "█", "░"
    except (UnicodeEncodeError, LookupError):
        return "#", "-"


class ProgressBar:
    def __init__(self, width: int = 40):
        self.width = width
        self.last_line_len = 0
        self.fill_char, self.empty_char = _bar_chars()

    def update(self, percent: float, extra: str = ""):
        filled = int(self.width * percent / 100)
        bar = self.fill_char * filled + self.empty_char * (self.width - filled)
        line = f"\r[Download] [{bar}] {percent:5.1f}% {extra}"
        try:
            padding = max(0, self.last_line_len - len(line))
            sys.stdout.write(line + " " * padding)
            sys.stdout.flush()
        except UnicodeEncodeError:
            pass  # never let a display glyph kill a download
        self.last_line_len = len(line)

    def finish(self):
        print()


def sanitize_filename(title: str) -> str:
    sanitized = re.sub(r'[<>:"/\\|?*]', "", title)
    sanitized = re.sub(r"\s+", " ", sanitized)
    return sanitized[:200].strip()


def _extension_for(media_type: str, url: str) -> str:
    """Derive a file extension from MIME type or URL."""
    mime_map = {
        "video/mp4":  ".mp4",
        "video/webm": ".webm",
        "audio/mpeg": ".mp3",
        "audio/mp4":  ".m4a",
        "audio/ogg":  ".ogg",
    }
    ext = mime_map.get(media_type)
    if ext:
        return ext
    # Fall back to URL extension
    path = url.split("?")[0]
    suffix = Path(path).suffix
    return suffix if suffix else ".mp4"


def _is_hls_url(url: str) -> bool:
    """Return True if the URL points to an HLS playlist (.m3u8)."""
    return url.split("?")[0].lower().endswith(".m3u8")


def _download_hls(url: str, output_path: Path, cookies: dict) -> Optional[str]:
    """
    Download an HLS stream to output_path using yt-dlp.
    Writes a temporary Netscape cookie file so yt-dlp applies auth to all
    requests (manifest + every segment), and matches the User-Agent/Referer
    that the Patreon API session uses.
    Returns the absolute path string on success, None on failure.
    """
    # Write a temporary Netscape-format cookie file (yt-dlp's preferred method)
    cookie_lines = ["# Netscape HTTP Cookie File"]
    for k, v in cookies.items():
        if v and not str(v).startswith("YOUR_"):
            # domain, include_subdomains, path, secure, expiry, name, value
            cookie_lines.append(f".patreon.com\tTRUE\t/\tTRUE\t0\t{k}\t{v}")

    tmp_cookie_file = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
            f.write("\n".join(cookie_lines))
            tmp_cookie_file = f.name

        ydl_opts = {
            "outtmpl": str(output_path),
            "format": "bestvideo+bestaudio/best",
            "quiet": True,
            "logger": log,
            "cookiefile": tmp_cookie_file,
            "http_headers": {
                "Referer": "https://www.patreon.com",
                "User-Agent": "Patreon/126.9.0.15 (Android; Android 14; Scale/2.10)",
            },
        }

        log.info("[Downloader] yt-dlp HLS download starting...")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

    except yt_dlp.utils.DownloadError as e:
        log.error(f"[Downloader] yt-dlp download failed: {e}")
        if output_path.exists():
            output_path.unlink()
        return None
    finally:
        if tmp_cookie_file:
            os.unlink(tmp_cookie_file)

    if not output_path.exists() or output_path.stat().st_size == 0:
        log.error("[Downloader] yt-dlp produced no output file")
        return None

    log.info(f"[Downloader] Saved to: {output_path}")
    return str(output_path)


def download_episode(
    url: str,
    episode_id: str,
    title: str,
    media_type: str,
    download_dir: str = "downloads",
    cookies: Optional[dict] = None,
) -> Optional[str]:
    """
    Download an episode from a direct URL.

    Args:
        url: Direct media URL (Patreon CDN, auth token embedded in URL).
        episode_id: Stable unique ID (used as filename prefix).
        title: Human-readable episode title (used in filename).
        media_type: MIME type of the media (e.g. 'video/mp4').
        download_dir: Local directory to save files.

    Returns:
        Absolute path to the downloaded file, or None on failure.
    """
    dest_dir = Path(download_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    # HLS streams always get a .mp4 output regardless of the .m3u8 source URL
    ext = ".mp4" if _is_hls_url(url) else _extension_for(media_type, url)
    safe_title = sanitize_filename(title)
    # Prefix with a short hash of the ID so filenames stay unique but readable
    short_id = episode_id[:8].replace("/", "_").replace(":", "_")
    filename = f"{short_id}_{safe_title}{ext}"
    dest_path = dest_dir / filename

    if dest_path.exists() and dest_path.stat().st_size > 0:
        log.info(f"[Downloader] Already exists, skipping: {dest_path.name}")
        return str(dest_path)

    log.info(f"[Downloader] Downloading: {title}")
    log.info(f"[Downloader] Destination: {dest_path}")

    if _is_hls_url(url):
        return _download_hls(url, dest_path, cookies or {})

    progress = ProgressBar()
    import time
    start = time.time()

    try:
        with requests.get(url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0))

            downloaded = 0
            with open(dest_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 256):  # 256 KB chunks
                    if not chunk:
                        continue
                    f.write(chunk)
                    downloaded += len(chunk)

                    elapsed = time.time() - start
                    speed = downloaded / elapsed if elapsed > 0 else 0
                    if total > 0:
                        pct = downloaded / total * 100
                        remaining = (total - downloaded) / speed if speed > 0 else 0
                        extra = (
                            f"| {format_size(downloaded)}/{format_size(total)}"
                            f" | {format_size(speed)}/s"
                            f" | ETA: {format_time(remaining)}"
                        )
                    else:
                        pct = 0
                        extra = f"| {format_size(downloaded)} | {format_size(speed)}/s"

                    progress.update(pct, extra)

        progress.update(100, f"| {format_size(downloaded)}/{format_size(downloaded)}", )
        progress.finish()
        log.info(f"[Downloader] Saved to: {dest_path}")
        return str(dest_path)

    except Exception as e:
        progress.finish()
        log.error(f"[Downloader] Download failed: {e}")
        # Remove incomplete file
        if dest_path.exists():
            dest_path.unlink()
        return None


def delete_file(file_path: str) -> bool:
    try:
        os.remove(file_path)
        log.info(f"[Downloader] Deleted: {file_path}")
        return True
    except Exception as e:
        log.warning(f"[Downloader] Failed to delete {file_path}: {e}")
        return False
