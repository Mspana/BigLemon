# BigLemon

Automatically downloads Lemonade Stand podcast episodes from Patreon and uploads them as private YouTube videos, grouped in a playlist.

## How it works

1. Fetches episodes from your patron RSS feed
2. Filters to episodes published on or after the configured `start_date`
3. Downloads the video file directly from the Patreon CDN
4. Uploads to YouTube as private, added to a "Lemonade Stand" playlist
5. Tracks processed episodes to avoid re-uploads

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Google Cloud / YouTube credentials

1. Go to [Google Cloud Console](https://console.cloud.google.com/) and create a project
2. Enable the **YouTube Data API v3**
3. Create an **OAuth 2.0 Client ID** (Desktop app)
4. Download the JSON and save it as `client_secrets.json` in this directory

### 3. Config file

```bash
cp config.json.example config.json
```

Edit `config.json`:

- **`patreon.rss_url`** — your patron RSS URL. Find it on Patreon under *Settings → Memberships → RSS*.
- **`youtube.privacy_status`** — `"private"` (recommended), `"unlisted"`, or `"public"`
- **`youtube.playlist_name`** — name of the YouTube playlist to create/use
- **`settings.start_date`** — only episodes on or after this date are processed
- **`settings.delete_after_upload`** — delete local file after successful upload

### 4. Authenticate with YouTube

```bash
python scripts/authenticate_youtube.py
```

This opens a browser window. Sign in and grant access. Credentials are saved to `youtube_credentials.json` for future runs.

## Usage

**Run once** (process any new episodes and exit):

```bash
python main.py --once
```

**Run continuously** (polls every `poll_interval_minutes`):

```bash
python main.py
```

**Custom config path:**

```bash
python main.py --config /path/to/config.json
```

## Files

| File | Purpose |
|------|---------|
| `main.py` | Orchestrator |
| `patreon_rss.py` | RSS feed parser — prefers video enclosures over audio |
| `downloader.py` | Streams episode files from Patreon CDN with a progress bar |
| `youtube_upload.py` | YouTube Data API v3 uploader with resumable uploads |
| `scripts/authenticate_youtube.py` | Interactive YouTube OAuth setup |
| `config.json.example` | Config template |
| `processed_episodes.json` | Auto-generated — tracks uploaded episodes |
| `archiver.log` | Auto-generated — rotating log file |

## Notes

- Patreon CDN URLs include an auth token, so no Patreon OAuth is required — just the RSS URL.
- YouTube uploads are resumable; a failed upload can be retried without re-downloading.
- The YouTube Data API has a daily quota. Each upload costs ~1600 quota units; the default daily quota is 10,000 (≈6 uploads/day). Request a quota increase in Google Cloud Console if needed.
