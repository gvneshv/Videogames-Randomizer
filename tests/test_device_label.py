"""The short browser label shown in the signed-in devices list (app/account/device_label.py)."""

import pytest

from app.account.device_label import MAX_HEADER_LENGTH, UNKNOWN, describe_browser

# Real-world shaped headers (abridged where the tail carries nothing the code looks at).
FIREFOX_LINUX = "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"
CHROME_WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
EDGE_WINDOWS = CHROME_WINDOWS + " Edg/130.0.0.0"
OPERA_WINDOWS = CHROME_WINDOWS + " OPR/115.0.0.0"
SAFARI_MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15"
SAFARI_IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
CHROME_ANDROID = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36"
SAMSUNG_ANDROID = "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/25.0 Chrome/121.0.0.0 Mobile Safari/537.36"
FIREFOX_IOS = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) FxiOS/130.0 Mobile/15E148 Safari/605.1.15"
CHROME_CHROMEOS = "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"


@pytest.mark.parametrize(
    ("header", "label"),
    [
        (FIREFOX_LINUX, "Firefox on Linux"),
        (CHROME_WINDOWS, "Chrome on Windows"),
        (EDGE_WINDOWS, "Edge on Windows"),  # says Chrome and Safari too: the most specific name wins
        (OPERA_WINDOWS, "Opera on Windows"),
        (SAFARI_MAC, "Safari on macOS"),
        (SAFARI_IPHONE, "Safari on iOS"),  # "like Mac OS X" must not read as a Mac
        (CHROME_ANDROID, "Chrome on Android"),  # "Linux" in an Android header must not read as Linux
        (SAMSUNG_ANDROID, "Samsung Internet on Android"),
        (FIREFOX_IOS, "Firefox on iOS"),
        (CHROME_CHROMEOS, "Chrome on ChromeOS"),  # "X11" in a ChromeOS header must not read as Linux
    ],
)
def test_common_browsers_are_recognised(header, label):
    assert describe_browser(header) == label


@pytest.mark.parametrize(
    ("header", "label"),
    [
        (None, UNKNOWN),
        ("", UNKNOWN),
        ("curl/8.5.0", UNKNOWN),
        ("Mozilla/5.0 (Windows NT 10.0)", "Browser on Windows"),  # a system but no known browser
        ("Safari/605.1.15", "Safari"),  # a browser but no known system
    ],
)
def test_partial_and_missing_information_still_gives_a_label(header, label):
    assert describe_browser(header) == label


def test_a_huge_header_is_cut_before_it_is_searched():
    """A browser name that appears only after the limit is not seen, and the work is bounded."""
    header = "x" * MAX_HEADER_LENGTH + " Firefox/130.0"

    assert describe_browser(header) == UNKNOWN


def test_the_label_is_short_for_every_input():
    assert len(describe_browser("Mozilla " * 500)) < 40
