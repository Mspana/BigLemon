# Improvement Ideas

## Patreon Authentication — Resolved

The original idea was to replace cookie auth with Patreon's official OAuth2 API. **This is not viable**: the public OAuth2 API v2 does not expose post attachments. A Patreon developer confirmed in January 2025 that there is no `include=media` for post endpoints, and `embed_data` only covers external embeds (YouTube/Vimeo links), not uploaded video files.

The project continues to use the internal Patreon JSON API (`/api/posts`) with session-cookie auth. Cookies are auto-extracted from the user's local browser via [browser_cookie3](https://pypi.org/project/browser-cookie3/) on each run — see [patreon_auth.py](patreon_auth.py). The manual `config.json` cookie-paste step is no longer required for normal desktop use.

Fallback paths (in order):
1. `cookie_source == "config"` → literal cookies block in `config.json` (headless/CI)
2. Existing literal cookies block in `config.json` (back-compat)
3. browser_cookie3 (Chrome → Edge → Firefox → Brave by default)
