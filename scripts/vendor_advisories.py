"""Fail when a vendored front-end package has a known advisory at its pinned version (ADR 0123).

A vendored file is one bundle that carries its own dependencies, which no scan of our packages
sees (``pip-audit`` reads Python packages; ``grype`` reads the SBOM, where the bundle is one npm
component). This asks the OSV database (https://osv.dev, which carries the GitHub advisories for
npm) whether the package of each manifest has an advisory at the version the manifest pins, and
fails when it does, so a vulnerable SDK is found within a week and not at the next upgrade.

Run weekly from ``.github/workflows/freshness.yml`` (ADR 0123 point 3, step 2b) and by hand::

    python3 -m scripts.vendor_advisories

Exit 0 when no manifest has an advisory, 1 when one has (the advisories are named), 2 when the
database could not be asked (no answer is not "no advisory"). Standard library only.
"""

import http.client
import json
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path

from scripts.vendor import ROOT, manifests

OSV_QUERY = "https://api.osv.dev/v1/query"
"""The OSV query endpoint: one package at one version per request."""
MAX_PAGES = 20
"""How many pages of one answer are followed (OSV's ``next_page_token``); more is no answer."""
TIMEOUT_SECONDS = 30
"""How long one question may take; a weekly job, so patience is cheap."""

Ask = Callable[[dict[str, object]], dict[str, object]]
"""Send one OSV query and return its decoded answer."""


def ask_osv(query: dict[str, object]) -> dict[str, object]:
    """Send ``query`` to the OSV database and return its answer.

    Raises:
        OSError: The database could not be reached or answered badly.
        ValueError: The answer is not JSON.
    """
    request = urllib.request.Request(  # the fixed https address above, never a variable one
        OSV_QUERY,
        data=json.dumps(query).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - fixed https address
        answer: dict[str, object] = json.loads(response.read())
    return answer


def advisories(name: str, version: str, ask: Ask = ask_osv) -> list[str]:
    """Return the identifiers of the advisories of npm package ``name`` at ``version``.

    A withdrawn advisory (OSV's ``withdrawn`` field) no longer applies and is left out. A long
    answer comes in pages; every page is read, up to ``MAX_PAGES``.

    Raises:
        ValueError: The answer has the wrong shape or more pages than ``MAX_PAGES``.
    """
    query: dict[str, object] = {"package": {"name": name, "ecosystem": "npm"}, "version": version}
    found: list[object] = []
    for _ in range(MAX_PAGES):
        answer = ask(query)
        if not isinstance(answer, dict):
            raise ValueError("the answer is not an object")
        page = answer.get("vulns", [])
        if not isinstance(page, list):
            raise ValueError("the answer's vulns is not a list")
        found.extend(page)
        token = answer.get("next_page_token")
        if not token:
            break
        query = {**query, "page_token": token}
    else:
        raise ValueError("the answer has more pages than are read")
    current = [item for item in found if not (isinstance(item, dict) and item.get("withdrawn"))]
    ids = [item.get("id") if isinstance(item, dict) else None for item in current]
    if not all(isinstance(found_id, str) for found_id in ids):
        raise ValueError("an advisory of the answer has no identifier")
    return sorted(str(found_id) for found_id in ids)


def main(root: Path = ROOT, ask: Ask = ask_osv) -> int:
    """Ask for every vendored manifest under ``root``; return the exit status.

    Every manifest is asked, also after one fails. A known advisory (1) outweighs a question
    without an answer (2), so one unreachable answer never hides an advisory found.
    """
    found_any = False
    unanswered = False
    for manifest in manifests(root):
        try:
            found = advisories(manifest.name, manifest.version, ask)
        except (OSError, ValueError, http.client.HTTPException) as error:
            print(
                f"{manifest.name}@{manifest.version}: no answer ({type(error).__name__})",
                file=sys.stderr,
            )
            unanswered = True
            continue
        if found:
            print(
                f"{manifest.name}@{manifest.version}: advisories {', '.join(found)}; move to a "
                "version without them (docs/runbook.md, the call page's SDK)",
                file=sys.stderr,
            )
            found_any = True
        else:
            print(f"{manifest.name}@{manifest.version}: no known advisory")
    return 1 if found_any else 2 if unanswered else 0


if __name__ == "__main__":
    sys.exit(main())
