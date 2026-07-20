"""
Patreon cookie loader. Extracts session cookies from the user's local browser
via browser_cookie3, with fallback to a literal cookies block in config.json.
"""

import logging
from typing import Optional

log = logging.getLogger("LemonadeArchiver.PatreonAuth")

_REQUIRED = ("session_id",)
_OPTIONAL = ("patreon_device_id", "__cf_bm")
_ALL = _REQUIRED + _OPTIONAL
_AUTO_ORDER = ("chrome", "edge", "firefox", "brave")
_VALID_SOURCES = ("auto", "chrome", "edge", "firefox", "brave", "config")


class PatreonAuthError(RuntimeError):
    """Raised when no usable Patreon cookies can be found."""


def _is_real_cookie(value: Optional[str]) -> bool:
    """True if value is non-empty and not a 'YOUR_...' placeholder."""
    if not value:
        return False
    s = str(value).strip()
    return bool(s) and not s.startswith("YOUR_")


def _extract_from_browser(name: str) -> Optional[dict]:
    """
    Try one browser; return {cookie_name: value} for patreon.com or None.
    Lazy-imports browser_cookie3 so a missing dep produces a friendly error.
    """
    try:
        import browser_cookie3 as bc3
    except ImportError as e:
        raise PatreonAuthError(
            "browser_cookie3 is not installed. Run: pip install -r requirements.txt"
        ) from e

    loader = getattr(bc3, name, None)
    if loader is None:
        log.warning(f"[PatreonAuth] browser_cookie3 has no loader for '{name}'")
        return None

    try:
        jar = loader(domain_name="patreon.com")
    except Exception as e:
        log.debug(f"[PatreonAuth] {name} extraction failed: {e}")
        return None

    found = {c.name: c.value for c in jar if c.name in _ALL and _is_real_cookie(c.value)}
    return found if found.get("session_id") else None


def _try_browsers(preferred: str) -> tuple[Optional[dict], Optional[str]]:
    """
    Returns (cookies_dict, browser_name_used) or (None, None).
    """
    order = _AUTO_ORDER if preferred == "auto" else (preferred,)
    for browser in order:
        cookies = _extract_from_browser(browser)
        if cookies:
            return cookies, browser
    return None, None


def _literal_cookies_usable(cookies: dict) -> bool:
    return _is_real_cookie(cookies.get("session_id"))


def load_patreon_cookies(patreon_config: dict) -> dict:
    """
    Resolve Patreon cookies. Mutates patreon_config["cookies"] in place and
    returns the resolved dict.

    Precedence:
      1. cookie_source == "config" → require literal cookies block
      2. Literal cookies block with non-placeholder session_id → use it
      3. browser_cookie3 per cookie_source setting (default "auto")
      4. Raise PatreonAuthError
    """
    source = (patreon_config.get("cookie_source") or "auto").lower()
    if source not in _VALID_SOURCES:
        raise PatreonAuthError(
            f"Invalid cookie_source '{source}'. Valid: {', '.join(_VALID_SOURCES)}"
        )

    literal = patreon_config.get("cookies") or {}

    if source == "config":
        if not _literal_cookies_usable(literal):
            raise PatreonAuthError(
                "cookie_source is 'config' but config.patreon.cookies has no usable "
                "session_id. Paste fresh cookies from your browser, or switch "
                "cookie_source to 'auto'."
            )
        log.info("[PatreonAuth] Using literal cookies from config (cookie_source=config)")
        patreon_config["cookies"] = literal
        return literal

    if _literal_cookies_usable(literal):
        log.info("[PatreonAuth] Using literal cookies from config (back-compat path)")
        patreon_config["cookies"] = literal
        return literal

    cookies, browser = _try_browsers(source)
    if cookies:
        log.info(f"[PatreonAuth] Loaded cookies from {browser}: {', '.join(sorted(cookies))}")
        missing_optional = [c for c in _OPTIONAL if c not in cookies]
        if missing_optional:
            log.warning(
                f"[PatreonAuth] Missing optional cookies ({', '.join(missing_optional)}) — "
                f"requests may be rate-limited"
            )
        patreon_config["cookies"] = cookies
        return cookies

    if source == "auto":
        tried = ", ".join(_AUTO_ORDER)
        raise PatreonAuthError(
            f"No Patreon session_id cookie found in any of: {tried}.\n"
            f"  - Log into patreon.com in Chrome, Edge, Firefox, or Brave and re-run.\n"
            f"  - Make sure you're running as the same Windows user as your browser.\n"
            f"  - For headless setups: set 'cookie_source': 'config' and paste fresh "
            f"cookies into config.patreon.cookies."
        )
    raise PatreonAuthError(
        f"No Patreon session_id cookie found in {source}.\n"
        f"  - Log into patreon.com in {source} and re-run, or set cookie_source to "
        f"'auto' to try all browsers."
    )
