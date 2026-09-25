"""Steam login via OpenID 2.0.

Steam only supports OpenID for authentication (there's no OAuth for identity).
We don't pull in a third-party OpenID library since most aren't maintained for OpenID 2.0 on Python 3 anymore, and the handshake itself is two HTTP round trips:

1. Redirect the user to Steam's OpenID endpoint with a `return_to` URL.
2. Steam redirects back with `openid.*` query params.
   We re-post those params back to Steam with `openid.mode=check_authentication` to confirm they're genuine (rather than trusting a spoofed callback),
   then pull the SteamID64 out of `openid.claimed_id`.

Reference: https://steamcommunity.com/dev (Steam Web API overview, links to the OpenID 2.0 spec Steam implements).
"""

import re

import httpx

STEAM_OPENID_URL = "https://steamcommunity.com/openid/login"

# openid.claimed_id looks like: https://steamcommunity.com/openid/id/76561198000000000
_CLAIMED_ID_RE = re.compile(r"^https://steamcommunity\.com/openid/id/(\d+)$")


def build_login_redirect_url(app_base_url: str, callback_path: str) -> str:
    """Build the URL to send the user to in order to log in with Steam."""
    return_to = f"{app_base_url}{callback_path}"
    params = {
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "checkid_setup",
        "openid.return_to": return_to,
        "openid.realm": app_base_url,
        "openid.identity": "http://specs.openid.net/auth/2.0/identifier_select",
        "openid.claimed_id": "http://specs.openid.net/auth/2.0/identifier_select",
    }
    query = httpx.QueryParams(params)
    return f"{STEAM_OPENID_URL}?{query}"


async def verify_login_callback(query_params: dict[str, str]) -> str | None:
    """Verify a Steam OpenID callback and return the SteamID64, or None if invalid.

    `query_params` should be the raw `openid.*` query params from the callback request, unmodified.
    """
    claimed_id = query_params.get("openid.claimed_id", "")
    match = _CLAIMED_ID_RE.match(claimed_id)
    if not match:
        return None

    # Steam requires mode to be echoed back as check_authentication for verification.
    verify_params = dict(query_params)
    verify_params["openid.mode"] = "check_authentication"

    async with httpx.AsyncClient() as client:
        response = await client.post(STEAM_OPENID_URL, data=verify_params)

    if "is_valid:true" not in response.text:
        return None

    return match.group(1)
