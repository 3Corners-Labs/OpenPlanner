"""Whether a page was opened in the browser built into another app (ADR 0123 step 5e).

A link tapped in a mail or social app often opens in that app's own web view, where the camera
and the microphone are refused or missing. The call page then tells the participant how to open
the emailed link in Safari or Chrome instead. The answer is a hint, read from the ``User-Agent``
header alone: it never refuses anything, and a browser it misses still gets the page's sentence
that says what the call needs. The header is read, never stored or logged.
"""

import re

_MARKERS = re.compile(
    r"; wv\)"  # Android WebView
    r"|FBAN/|FBAV/|FB_IAB/"  # Facebook, Messenger
    r"|Instagram|LinkedInApp|Line/|MicroMessenger|Snapchat|Pinterest"
    r"|GSA/"  # the Google app on iOS
    r"|Outlook-iOS|Outlook-Android"
    r"|Gmail"
)
"""Tokens that the web views of common apps put in their ``User-Agent``."""

# An iPad sends the header of a Mac; a web view on either has AppleWebKit and no browser token.
_IOS = re.compile(r"\((?:iPhone|iPad|iPod);|\(Macintosh;.*AppleWebKit/")
_IOS_BROWSER = re.compile(r"Safari/|CriOS/|FxiOS/|EdgiOS/|OPiOS/")


def opened_in_app(user_agent: str) -> bool:
    """Return whether ``user_agent`` looks like the web view of another app.

    Besides the tokens of known apps, an iPhone or iPad whose header names no browser (no
    ``Safari/`` and none of the browsers on iOS) is a web view: Safari and every browser on iOS
    add their own token. An iPad sends the header of a Mac, so a Mac's WebKit without a browser
    token counts as well.
    """
    if _MARKERS.search(user_agent):
        return True
    return bool(_IOS.search(user_agent)) and not _IOS_BROWSER.search(user_agent)
