"""The redaction of the release scenarios' evidence, ``e2e/release/scrub.mjs`` (ADR 0147 step 1).

Runs the module in node, as the Job does: tokens and the made-up participant's values are
replaced, a folder that is not there fails instead of passing for scrubbed, and the analytics tag
of Allure's pages goes without taking other markup with it.
"""

import json
from pathlib import Path

from tests.support.skill_scripts import needs_node, node

SCRUB = Path(__file__).resolve().parents[1] / "e2e" / "release" / "scrub.mjs"
TOKEN = "AbCdEfGhIjKlMnOpQrStUvWx12"  # gitleaks:allow (a made-up booking-link token)
LOADER = '<script async src="https://www.googletagmanager.com/gtag/js?id=G-X"></script>'

pytestmark = needs_node


def _strip(html: str) -> str:
    script = (
        f"import {{ TRACKER }} from {json.dumps(SCRUB.as_uri())};"
        f"process.stdout.write({json.dumps(html)}.replace(TRACKER, ''));"
    )
    done = node("--input-type=module", "-e", script)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_tokens_and_participant_values_are_replaced(tmp_path: Path) -> None:
    (tmp_path / "deep").mkdir()
    note = tmp_path / "deep" / "error-context.md"
    note.write_text(
        f"at https://x.example/b/{TOKEN}/confirm for Proefdeelnemer Run-20261220-1200-a1 "
        "regressie.20261220-1200-a1@example.org"
    )
    picture = tmp_path / "shot.png"
    picture.write_bytes(b"\x89PNG Proefdeelnemer")
    done = node(str(SCRUB), str(tmp_path))
    assert done.returncode == 0, done.stderr
    assert (
        note.read_text()
        == "at https://x.example/b/<token>/confirm for <first_name> <last_name> <email>"
    )
    assert picture.read_bytes() == b"\x89PNG Proefdeelnemer"


def test_a_missing_folder_fails(tmp_path: Path) -> None:
    done = node(str(SCRUB), str(tmp_path / "ouput"))
    assert done.returncode != 0
    assert "ENOENT" in done.stderr


def test_the_tracker_goes_and_nothing_else() -> None:
    page = f"<p>a</p>{LOADER}\n<script>\n  gtag('js'); gtag('config', 'G-X');\n</script><p>b</p>"
    assert _strip(page) == "<p>a</p><p>b</p>"


def test_the_tracker_pattern_never_runs_past_its_script() -> None:
    page = f"{LOADER}<script>other()</script><main>keep</main><script>gtag('config', 1)</script>"
    assert _strip(page) == page


def test_a_tracker_left_in_the_report_fails(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(f"{LOADER}<script>other()</script>")
    script = (
        f"import {{ stripTrackers }} from {json.dumps(SCRUB.as_uri())};"
        f"stripTrackers({json.dumps(str(site))});"
    )
    done = node("--input-type=module", "-e", script)
    assert done.returncode != 0
    assert "analytics tag is left" in done.stderr
