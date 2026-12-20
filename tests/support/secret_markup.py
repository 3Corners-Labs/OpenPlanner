"""Read a write-only secret input out of a page: set (behind *Replace*) or open for typing."""

import re

REPLACE = re.compile(r'<details class="secret__replace".*?</details>', re.S)


def behind_replace(page: str, name: str) -> bool:
    """Return whether the input ``name`` sits inside a *Replace* disclosure (a secret is set)."""
    return any(f'name="{name}"' in block for block in REPLACE.findall(page))


def open_for_typing(page: str, name: str) -> bool:
    """Return whether the input ``name`` is on the page outside every *Replace* disclosure."""
    outside = REPLACE.sub("", page)
    return f'name="{name}"' in outside
