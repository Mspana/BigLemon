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
- **`patreon.creator`** — Patreon creator vanity (e.g. `lemonadestand`). Used by the JSON API source.
- **`patreon.cookie_source`** — how Patreon session cookies are obtained. Default `"auto"`. See **Patreon access** below.
- **`youtube.privacy_status`** — `"private"` (recommended), `"unlisted"`, or `"public"`
- **`youtube.playlist_name`** — name of the YouTube playlist to create/use
- **`settings.start_date`** — only episodes on or after this date are processed
- **`settings.delete_after_upload`** — delete local file after successful upload

### 4. Patreon access

The archiver reads your Patreon session cookies automatically. As long as you're logged into Patreon in your browser on this Windows account, no manual setup is needed.

`cookie_source` values:

| Value | Behavior |
|---|---|
| `"auto"` (default) | Try Chrome → Edge → Firefox → Brave; first one with a `session_id` wins |
| `"chrome"` / `"edge"` / `"firefox"` / `"brave"` | Read only the named browser |
| `"config"` | Read from `config.patreon.cookies` (manual override for headless setups) |

To verify which browser is being read:
```
python scripts/refresh_patreon_cookies.py
```

**Troubleshooting 403s**: re-run the refresh helper. If it can't find cookies in any browser:
- Make sure you're logged into Patreon in at least one supported browser
- Chrome 127+ and recent Edge use app-bound cookie encryption that requires running as administrator. Firefox does not. Either run the archiver as admin, or use Firefox.
- As a last resort: manually paste cookies into `config.patreon.cookies` and set `"cookie_source": "config"`.

### 5. Authenticate with YouTube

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

**Run automatically (Windows scheduled task):**

```powershell
# Run as Administrator
powershell -ExecutionPolicy Bypass -File scripts\windows\setup_task.ps1
```

Registers a `LemonadeArchiver` task that starts the archiver hidden at boot (same pattern as BigVods). Without admin rights, register it with a logon trigger instead — it then runs only while you're logged in.

## Files

| File | Purpose |
|------|---------|
| `main.py` | Orchestrator |
| `patreon_rss.py` | RSS feed parser — prefers video enclosures over audio |
| `downloader.py` | Streams episode files from Patreon CDN with a progress bar |
| `youtube_upload.py` | YouTube Data API v3 uploader with resumable uploads |
| `patreon_auth.py` | Loads Patreon cookies from local browser (or config.json) |
| `scripts/authenticate_youtube.py` | Interactive YouTube OAuth setup |
| `scripts/refresh_patreon_cookies.py` | Verifies which browser Patreon cookies are being read from |
| `config.json.example` | Config template |
| `processed_episodes.json` | Auto-generated — tracks uploaded episodes |
| `archiver.log` | Auto-generated — rotating log file |

## Notes

- Patreon access uses session cookies auto-extracted from your local browser. The official Patreon OAuth2 API does not expose post attachments, so this is the only viable approach.
- YouTube uploads are resumable; a failed upload can be retried without re-downloading.
- The YouTube Data API has a daily quota. Each upload costs ~1600 quota units; the default daily quota is 10,000 (≈6 uploads/day). Request a quota increase in Google Cloud Console if needed.
