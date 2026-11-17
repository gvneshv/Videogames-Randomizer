"""Constants and builders shared by test files in different folders.

Fixtures live in conftest.py; this module is for plain values and functions a test imports by name.
Nothing here may import `app.*` before tests/conftest.py has pinned the test settings: conftest is loaded first by pytest, so importing this module from a test is safe.
"""

import datetime

from app.config import settings
from app.routers.auth import CALLBACK_PATH

#: The two people of the shared `world` fixture (conftest.py): the one whose data is looked at, and somebody else whose data must never show up.
STEAMID = "76561198000000001"
OTHER = "76561198000000002"

OUR_CALLBACK = f"{settings.app_base_url}{CALLBACK_PATH}"
LOGIN_STEAMID = "76561198000000000"


def nonce_issued(minutes_ago: float = 0.0, suffix: str = "abc") -> str:
    """A response nonce as Steam writes it: the UTC issue time, then random characters.
    `minutes_ago` backdates it (negative = future)."""
    issued = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
    return issued.strftime("%Y-%m-%dT%H:%M:%SZ") + suffix


def callback_params(**overrides):
    """What Steam sends back after a genuine login for OUR callback;
       override fields to build attacks."""
    params = {
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "id_res",
        "openid.op_endpoint": "https://steamcommunity.com/openid/login",
        "openid.claimed_id": f"https://steamcommunity.com/openid/id/{LOGIN_STEAMID}",
        "openid.identity": f"https://steamcommunity.com/openid/id/{LOGIN_STEAMID}",
        "openid.return_to": OUR_CALLBACK,
        "openid.response_nonce": nonce_issued(),
        "openid.assoc_handle": "1234567890",
        "openid.signed": "signed,op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle",
        "openid.sig": "abc=",
    }
    params.update(overrides)
    return params
