"""Steam login via OpenID 2.0.

Steam only supports OpenID for authentication (there's no OAuth for identity).
We don't pull in a third-party OpenID library since most aren't maintained for OpenID 2.0 on Python 3 anymore, and the handshake itself is two HTTP round trips:

1. Redirect the user to Steam's OpenID endpoint with a `return_to` URL.
2. Steam redirects back with `openid.*` query params.
   We re-post those params back to Steam with `openid.mode=check_authentication` to confirm they're genuine (rather than trusting a spoofed callback),
   then pull the SteamID64 out of `openid.claimed_id`.

Reference: https://steamcommunity.com/dev (Steam Web API overview, links to the OpenID 2.0 spec Steam implements).
"""

import datetime
import re
from urllib.parse import urlsplit

import httpx

from app.steam.client import STEAM_TIMEOUT, SteamUnavailableError, describe_failure, is_steam_outage

STEAM_OPENID_URL = "https://steamcommunity.com/openid/login"

# openid.claimed_id looks like: https://steamcommunity.com/openid/id/76561198000000000
_CLAIMED_ID_RE = re.compile(r"^https://steamcommunity\.com/openid/id/(\d+)$")


# An assertion is accepted for this long after Steam issued it.
# A person signing in takes seconds;
# the rest is slack for slow networks and for Steam's clock and ours not agreeing exactly.
# It exists so a login URL that leaks later (browser history, a log, a screenshot) is useless,
# instead of relying only on Steam refusing to confirm the same assertion twice, which we cannot test here.
NONCE_MAX_AGE = datetime.timedelta(minutes=10)
# How far in the future an assertion may appear to be, i.e. Steam's clock running ahead of ours.
NONCE_MAX_CLOCK_SKEW = datetime.timedelta(minutes=2)
# `openid.response_nonce` is a UTC timestamp in this fixed format followed by random characters, e.g. 2026-10-09T06:30:49Zabc...
_NONCE_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_NONCE_TIME_LENGTH = 20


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


def _same_location(url_a: str, url_b: str) -> bool:
    """True if two URLs have the same scheme, host and path (case-insensitive host, trailing slash ignored)."""
    a, b = urlsplit(url_a), urlsplit(url_b)
    return (a.scheme, a.netloc.lower(), a.path.rstrip("/")) == (b.scheme, b.netloc.lower(), b.path.rstrip("/"))


def _nonce_is_fresh(nonce: str, now: datetime.datetime) -> bool:
    """True if the timestamp at the start of an OpenID response nonce is recent enough (see NONCE_MAX_AGE)."""
    try:
        issued = datetime.datetime.strptime(nonce[:_NONCE_TIME_LENGTH], _NONCE_TIME_FORMAT).replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return False
    return -NONCE_MAX_CLOCK_SKEW <= now - issued <= NONCE_MAX_AGE


async def verify_login_callback(
    query_params: dict[str, str], expected_return_to: str, now: datetime.datetime | None = None
) -> str | None:
    """Verify a Steam OpenID callback and return the SteamID64, or None if invalid.

    `query_params` should be the raw `openid.*` query params from the callback request, unmodified.
    `expected_return_to` is the full callback URL this site sent to Steam in build_login_redirect_url().
    `now` is injectable for tests; it must be timezone-aware (UTC).

    Steam's check_authentication only proves the assertion is genuine, NOT that it was issued for this site.
    Without the return_to checks below, a malicious site could take a genuine assertion from a visitor who signed in there and replay it to our callback,
    logging in as that visitor (OpenID 2.0 spec: the relying party must verify return_to).
    Raises SteamUnavailableError if Steam can't be reached to confirm the assertion (timeout, network, 429, 5xx).
    That is different from returning None: None means "this login is not valid", the exception means "we couldn't tell",
    and the user should be told to try again rather than that their login failed.

    So we require that:
      - the response is a positive assertion (mode id_res),
      - return_to points at our own callback, and
      - return_to is among the fields Steam signed - otherwise it could have been altered without invalidating the signature,
      - response_nonce is signed too and recent (NONCE_MAX_AGE): a replayed or leaked assertion stops working after a few minutes.
        This is a time window, not one-time use: within it, we rely on Steam refusing to confirm the same assertion twice
        (the OpenID spec requires that of the provider; I could not test Steam's behavior from the sandbox, so treat it as an assumption).
        A table of seen nonces would make it strict; not done, see docs/ARCHITECTURE.md, section 2.
    """
    if query_params.get("openid.mode") != "id_res":
        return None
    if not _same_location(query_params.get("openid.return_to", ""), expected_return_to):
        return None
    signed_fields = query_params.get("openid.signed", "").split(",")
    if "return_to" not in signed_fields or "response_nonce" not in signed_fields:
        return None
    if not _nonce_is_fresh(query_params.get("openid.response_nonce", ""), now or datetime.datetime.now(datetime.timezone.utc)):
        return None  # checked before the network call: a stale assertion costs us nothing

    claimed_id = query_params.get("openid.claimed_id", "")
    match = _CLAIMED_ID_RE.match(claimed_id)
    if not match:
        return None

    # Steam requires mode to be echoed back as check_authentication for verification.
    verify_params = dict(query_params)
    verify_params["openid.mode"] = "check_authentication"

    try:
        async with httpx.AsyncClient(timeout=STEAM_TIMEOUT) as client:
            response = await client.post(STEAM_OPENID_URL, data=verify_params)
            response.raise_for_status()
    except httpx.HTTPError as exc:
        if is_steam_outage(exc):
            raise SteamUnavailableError(describe_failure(exc)) from None
        return None  # any other 4xx: Steam rejected the request, so the login is not valid

    if "is_valid:true" not in response.text:
        return None

    return match.group(1)