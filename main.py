"""
Lemonade Stand Patreon → YouTube Archiver
Main orchestration script: fetches episodes, downloads, and uploads to YouTube.
"""

import json
import time
import sys
import logging
from datetime import datetime, timezone
from pathlib import Path
from logging.handlers import RotatingFileHandler

from patreon_rss import fetch_episodes as fetch_rss_episodes
from patreon_api import fetch_episodes as fetch_api_episodes
from patreon_auth import load_patreon_cookies, PatreonAuthError
from downloader import download_episode, delete_file
from youtube_upload import YouTubeUploader


# On Windows consoles/redirects stdout may be cp1252; unencodable characters
# (episode titles, progress-bar glyphs) must degrade to '?' instead of raising.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(errors="replace")
        except Exception:
            pass


def setup_logging(log_file: str = "archiver.log") -> logging.Logger:
    logger = logging.getLogger("LemonadeArchiver")
    logger.setLevel(logging.INFO)

    file_handler = RotatingFileHandler(log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(logging.Formatter("%(message)s"))

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger


log = setup_logging()


class LemonadeArchiver:
    def __init__(self, config_path: str = "config.json"):
        self.config = self._load_config(config_path)
        try:
            load_patreon_cookies(self.config["patreon"])
        except PatreonAuthError as e:
            log.error(f"[Main] Patreon auth failed:\n{e}")
            sys.exit(1)
        self.processed_file = "processed_episodes.json"
        self.processed = self._load_processed()
        self.playlist_id = None

        yt_cfg = self.config["youtube"]
        self.uploader = YouTubeUploader(
            client_secrets_file=yt_cfg["client_secrets_file"],
            credentials_file=yt_cfg["credentials_file"],
        )

    def _load_config(self, path: str) -> dict:
        with open(path) as f:
            return json.load(f)

    def _load_processed(self) -> dict:
        try:
            with open(self.processed_file) as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save_processed(self):
        with open(self.processed_file, "w") as f:
            json.dump(self.processed, f, indent=2)

    def _mark_processed(self, episode_id: str, youtube_id: str, title: str, pub_date: datetime):
        self.processed[episode_id] = {
            "youtube_id": youtube_id,
            "title": title,
            "pub_date": pub_date.isoformat(),
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
        }
        self._save_processed()

    def _format_description(self, episode: dict) -> str:
        pub = episode["pub_date"].strftime("%B %d, %Y")
        return (
            f"Lemonade Stand — {episode['title']}\n\n"
            f"Originally published: {pub}\n\n"
            f"{episode.get('description', '').strip()}\n\n"
            f"---\nArchived from Patreon for private viewing."
        )

    def process_episode(self, episode: dict) -> bool:
        title = episode["title"]
        episode_id = episode["id"]

        log.info("=" * 60)
        log.info(f"Processing: {title}")
        log.info(f"Published:  {episode['pub_date'].strftime('%Y-%m-%d')}")
        log.info(f"Type:       {episode['media_type']}")
        log.info("=" * 60)

        file_path = download_episode(
            url=episode["media_url"],
            episode_id=episode_id,
            title=title,
            media_type=episode["media_type"],
            download_dir=self.config["settings"]["download_dir"],
            cookies=self.config.get("patreon", {}).get("cookies", {}),
        )
        if not file_path:
            log.error(f"Download failed for: {title}")
            return False

        video_id = self.uploader.upload(
            video_path=file_path,
            title=title,
            description=self._format_description(episode),
            privacy_status=self.config["youtube"]["privacy_status"],
            tags=["Podcast", "Lemonade Stand", "Patreon"],
            playlist_id=self.playlist_id,
        )
        if not video_id:
            log.error(f"Upload failed for: {title}")
            return False

        if self.config["settings"].get("delete_after_upload", True):
            delete_file(file_path)

        self._mark_processed(episode_id, youtube_id=video_id, title=title, pub_date=episode["pub_date"])
        log.info(f"Done: {title} → https://www.youtube.com/watch?v={video_id}")
        return True

    def run_once(self) -> int:
        start_date_str = self.config["settings"].get("start_date", "2026-03-10")
        since_date = datetime.fromisoformat(start_date_str).replace(tzinfo=timezone.utc)

        source = self.config["settings"].get("source", "api")

        if source == "rss":
            rss_url = self.config["patreon"]["rss_url"]
            episodes = fetch_rss_episodes(rss_url, since_date)
        else:
            episodes = fetch_api_episodes(self.config["patreon"], since_date)
            if not episodes and self.config["patreon"].get("rss_url"):
                log.warning("[Main] API returned no episodes, falling back to RSS...")
                episodes = fetch_rss_episodes(self.config["patreon"]["rss_url"], since_date)

        new_episodes = [
            e for e in episodes
            if e["id"] not in self.processed
            and e.get("media_type", "").startswith("video/")
        ]
        if not new_episodes:
            log.info("No new episodes to process.")
            return 0

        log.info(f"Found {len(new_episodes)} new episode(s) to process.")

        if not self.uploader.authenticate():
            log.error("YouTube authentication failed, aborting.")
            return 0

        if not self.playlist_id:
            playlist_name = self.config["youtube"].get("playlist_name", "Lemonade Stand")
            self.playlist_id = self.uploader.get_or_create_playlist(
                playlist_name,
                "Archived Lemonade Stand episodes from Patreon.",
            )
            if not self.playlist_id:
                log.warning("Could not create/get playlist — videos will still upload.")

        success_count = 0
        for episode in new_episodes:
            if self.process_episode(episode):
                success_count += 1
            else:
                log.warning("Stopping after failure. Will retry next cycle.")
                break

        return success_count

    def run_loop(self):
        poll_interval = self.config["settings"].get("poll_interval_minutes", 60)

        log.info("#" * 60)
        log.info("  Lemonade Stand Patreon → YouTube Archiver")
        log.info(f"  Poll interval: {poll_interval} minutes")
        log.info("#" * 60)

        while True:
            try:
                log.info("Starting check cycle...")
                processed = self.run_once()
                if processed > 0:
                    log.info(f"Processed {processed} episode(s) this cycle.")
                log.info(f"Sleeping for {poll_interval} minutes...")
                time.sleep(poll_interval * 60)
            except KeyboardInterrupt:
                log.info("Shutting down.")
                break
            except Exception as e:
                log.exception(f"Error in main loop: {e}")
                log.info(f"Retrying in {poll_interval} minutes...")
                time.sleep(poll_interval * 60)


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Lemonade Stand Patreon → YouTube Archiver")
    parser.add_argument("--once", action="store_true", help="Run once and exit")
    parser.add_argument("--config", default="config.json", help="Path to config file")
    args = parser.parse_args()

    archiver = LemonadeArchiver(config_path=args.config)

    if args.once:
        count = archiver.run_once()
        log.info(f"Processed {count} episode(s).")
    else:
        archiver.run_loop()


if __name__ == "__main__":
    main()
