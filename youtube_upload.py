"""
YouTube Video Uploader for Lemonade Stand archiver.
Adapted from BigVods/youtube_upload.py.
"""

import os
import sys
import json
import time
import logging
from pathlib import Path
from typing import Optional

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError


SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]

log = logging.getLogger("LemonadeArchiver.YouTube")


def format_size(bytes_val: float) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if bytes_val < 1024:
            return f"{bytes_val:.1f}{unit}"
        bytes_val /= 1024
    return f"{bytes_val:.1f}TB"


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
        self.start_time = None
        self.last_update_time = 0
        self.update_interval = 0.5
        self.is_tty = sys.stdout.isatty()
        self.fill_char, self.empty_char = _bar_chars()

    def start(self):
        self.start_time = time.time()
        self.last_update_time = 0

    def update(self, percent: float, uploaded_bytes: int = 0, total_bytes: int = 0, force: bool = False):
        current_time = time.time()
        if not force and percent < 100 and (current_time - self.last_update_time) < self.update_interval:
            return
        self.last_update_time = current_time

        filled = int(self.width * percent / 100)
        bar = self.fill_char * filled + self.empty_char * (self.width - filled)

        extra = ""
        if self.start_time and uploaded_bytes > 0:
            elapsed = current_time - self.start_time
            if elapsed > 0:
                speed = uploaded_bytes / elapsed
                extra = f"| {format_size(uploaded_bytes)}/{format_size(total_bytes)} | {format_size(speed)}/s"
                if 0 < percent < 100:
                    remaining_bytes = total_bytes - uploaded_bytes
                    eta = remaining_bytes / speed if speed > 0 else 0
                    if eta < 60:
                        extra += f" | ETA: {int(eta)}s"
                    elif eta < 3600:
                        extra += f" | ETA: {int(eta // 60)}m"
                    else:
                        extra += f" | ETA: {int(eta // 3600)}h {int((eta % 3600) // 60)}m"

        line = f"[Upload]   [{bar}] {percent:5.1f}% {extra}"
        try:
            if self.is_tty:
                padding = max(0, self.last_line_len - len(line))
                sys.stdout.write(f"\r{line}" + " " * padding)
                sys.stdout.flush()
            else:
                print(line)
        except UnicodeEncodeError:
            pass  # never let a display glyph kill an upload
        self.last_line_len = len(line)

    def finish(self):
        print()


class YouTubeUploader:
    def __init__(
        self,
        client_secrets_file: str = "client_secrets.json",
        credentials_file: str = "youtube_credentials.json",
        playlist_id_file: str = "youtube_playlist_id.txt",
    ):
        self.client_secrets_file = client_secrets_file
        self.credentials_file = credentials_file
        self.playlist_id_file = playlist_id_file
        self.youtube = None

    def authenticate(self) -> bool:
        credentials = None

        if os.path.exists(self.credentials_file):
            try:
                credentials = Credentials.from_authorized_user_file(self.credentials_file, SCOPES)
            except Exception as e:
                log.error(f"[YouTube] Failed to load credentials: {e}")

        if not credentials or not credentials.valid:
            if credentials and credentials.expired and credentials.refresh_token:
                log.info("[YouTube] Refreshing expired credentials...")
                try:
                    credentials.refresh(Request())
                except Exception as e:
                    log.error(f"[YouTube] Failed to refresh credentials: {e}")
                    credentials = None

            if not credentials:
                if not os.path.exists(self.client_secrets_file):
                    log.error(f"[YouTube] {self.client_secrets_file} not found")
                    log.error("[YouTube] Download OAuth client secrets JSON from Google Cloud Console.")
                    return False

                if not sys.stdout.isatty():
                    log.error("[YouTube] Cannot open browser in background service.")
                    log.error("[YouTube] Run 'python scripts/authenticate_youtube.py' interactively first.")
                    return False

                log.info("[YouTube] Opening browser for authentication...")
                flow = InstalledAppFlow.from_client_secrets_file(self.client_secrets_file, SCOPES)
                credentials = flow.run_local_server(port=0)

            try:
                with open(self.credentials_file, "w") as f:
                    f.write(credentials.to_json())
                log.info(f"[YouTube] Credentials saved to {self.credentials_file}")
            except Exception as e:
                log.error(f"[YouTube] Failed to save credentials: {e}")

        try:
            current_scopes = set(credentials.scopes or [])
            missing = set(SCOPES) - current_scopes
            if missing:
                log.warning(
                    f"[YouTube] Stored credentials missing scopes: {', '.join(sorted(missing))}. "
                    f"Delete '{self.credentials_file}' and re-authenticate if playlist ops fail."
                )
        except Exception:
            pass

        try:
            self.youtube = build("youtube", "v3", credentials=credentials)
            log.info("[YouTube] Authenticated successfully")
            return True
        except Exception as e:
            log.error(f"[YouTube] Failed to build API client: {e}")
            return False

    def upload(
        self,
        video_path: str,
        title: str,
        description: str = "",
        privacy_status: str = "private",
        tags: Optional[list] = None,
        playlist_id: Optional[str] = None,
    ) -> Optional[str]:
        if not self.youtube:
            if not self.authenticate():
                return None

        if not os.path.exists(video_path):
            log.error(f"[YouTube] File not found: {video_path}")
            return None

        file_size = os.path.getsize(video_path)
        title = title[:100]
        description = description[:5000]

        log.info(f"[YouTube] Uploading: {title}")
        log.info(f"[YouTube] File: {video_path} ({format_size(file_size)})")
        log.info(f"[YouTube] Privacy: {privacy_status}")

        body = {
            "snippet": {
                "title": title,
                "description": description,
                "tags": tags or [],
                "categoryId": "22",  # People & Blogs
            },
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": False,
            },
        }

        media = MediaFileUpload(video_path, mimetype="video/*", resumable=True, chunksize=5 * 1024 * 1024)
        progress_bar = ProgressBar()
        progress_bar.start()

        try:
            request = self.youtube.videos().insert(part="snippet,status", body=body, media_body=media)
            response = None
            while response is None:
                status, response = request.next_chunk()
                if status:
                    percent = status.progress() * 100
                    uploaded = int(status.resumable_progress)
                    progress_bar.update(percent, uploaded, file_size)

            progress_bar.update(100, file_size, file_size, force=True)
            progress_bar.finish()

            video_id = response["id"]
            log.info(f"[YouTube] Upload complete! Video ID: {video_id}")
            log.info(f"[YouTube] URL: https://www.youtube.com/watch?v={video_id}")

            if playlist_id:
                self.add_to_playlist(video_id, playlist_id)

            return video_id

        except HttpError as e:
            progress_bar.finish()
            error_reason = "unknown"
            error_message = str(e)
            try:
                error_content = json.loads(e.content.decode())
                error_info = error_content.get("error", {})
                error_reason = error_info.get("errors", [{}])[0].get("reason", "unknown")
                error_message = error_info.get("message", error_message)
            except Exception:
                error_content = None

            if error_reason == "quotaExceeded":
                log.error("[YouTube] Daily quota exceeded. Try again tomorrow.")
            elif error_reason == "uploadLimitExceeded":
                log.error("[YouTube] Upload limit exceeded.")
            else:
                log.error(f"[YouTube] API Error (reason={error_reason}, message={error_message})")
            if error_content:
                log.debug(f"[YouTube] Full error: {json.dumps(error_content)}")
            return None

        except Exception as e:
            progress_bar.finish()
            log.error(f"[YouTube] Upload failed: {e}")
            return None

    def get_or_create_playlist(self, playlist_title: str, playlist_description: str = "") -> Optional[str]:
        if not self.youtube:
            if not self.authenticate():
                return None

        if os.path.exists(self.playlist_id_file):
            try:
                with open(self.playlist_id_file) as f:
                    saved_id = f.read().strip()
                if saved_id:
                    try:
                        resp = self.youtube.playlists().list(part="id,snippet", id=saved_id, maxResults=1).execute()
                        if resp.get("items"):
                            log.info(f"[YouTube] Using existing playlist: {playlist_title}")
                            return saved_id
                    except HttpError as e:
                        log.warning(f"[YouTube] Saved playlist not usable, creating new: {e}")
            except Exception as e:
                log.warning(f"[YouTube] Failed to read saved playlist ID: {e}")

        log.info(f"[YouTube] Creating playlist: {playlist_title}")
        try:
            body = {
                "snippet": {"title": playlist_title, "description": playlist_description},
                "status": {"privacyStatus": "private"},
            }
            resp = self.youtube.playlists().insert(part="snippet,status", body=body).execute()
            playlist_id = resp["id"]
            with open(self.playlist_id_file, "w") as f:
                f.write(playlist_id)
            log.info(f"[YouTube] Playlist created! ID: {playlist_id}")
            log.info(f"[YouTube] URL: https://www.youtube.com/playlist?list={playlist_id}")
            return playlist_id
        except HttpError as e:
            log.error(f"[YouTube] Failed to create playlist: {e}")
            return None
        except Exception as e:
            log.error(f"[YouTube] Failed to create playlist: {e}")
            return None

    def add_to_playlist(self, video_id: str, playlist_id: str) -> bool:
        if not self.youtube:
            if not self.authenticate():
                return False
        try:
            body = {
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            }
            self.youtube.playlistItems().insert(part="snippet", body=body).execute()
            log.info("[YouTube] Added video to playlist")
            return True
        except HttpError as e:
            log.error(f"[YouTube] Failed to add to playlist: {e}")
            return False
        except Exception as e:
            log.error(f"[YouTube] Failed to add to playlist: {e}")
            return False


if __name__ == "__main__":
    uploader = YouTubeUploader()
    if uploader.authenticate():
        print("Authentication successful!")
    else:
        print("Authentication failed!")
