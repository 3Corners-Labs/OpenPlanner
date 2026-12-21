"""The interface texts the skill scripts and the release scenarios drive are the app's texts.

``.claude/skills/verify-openplanner/scripts/labels.json`` is the one home of the Dutch texts the
scripts of ``verify-openplanner`` and ``role-manuals`` wait for, fill in or cover;
``e2e/release/labels.json`` adds, in the same format, the texts that only the release scenarios of
ADR 0147 drive. No CI job runs those scripts or that suite, so this test holds each text against
the catalogue: a pull request that renames a text they use fails here, and updates the handle in
the same pull request.
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from babel.dates import get_day_names

from app.i18n.formatting import format_message
from app.i18n.po import load_catalogues
from app.i18n.terms import AgentTermPlaceholders

ROOT = Path(__file__).resolve().parents[1]
LABEL_FILES = (
    ROOT / ".claude" / "skills" / "verify-openplanner" / "scripts" / "labels.json",
    ROOT / "e2e" / "release" / "labels.json",
)
NL = load_catalogues()["nl"]
SEED = (ROOT / "app" / "adapters" / "db" / "seed.py").read_text()
REALM = json.loads((ROOT / "dev" / "keycloak" / "openplanner-realm.json").read_text())
NAMES = {f"{u.get('firstName', '')} {u.get('lastName', '')}".strip() for u in REALM["users"]}
"""The display names of the development users, as the portal shows them."""


def _entries() -> Iterator[tuple[str, dict[str, str]]]:
    """Yield every label of every file as ``file:group.name`` with its entry."""
    for path in LABEL_FILES:
        for group, entries in json.loads(path.read_text()).items():
            if isinstance(entries, dict):
                for name, entry in entries.items():
                    yield f"{path.parent.name}:{group}.{name}", entry


class _Keep(dict[str, str]):
    """Placeholder values that leave every other ``{name}`` as it is, for templates and patterns."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


AGENT_TERMS = _Keep(AgentTermPlaceholders().values(NL.__getitem__))
"""The default agent term as the app fills it in (ADR 0077)."""


def _shown(key: str) -> str:
    """Return the catalogue text of ``key`` as the app shows it with the default agent term."""
    return re.sub(r"\s+", " ", format_message(NL[key], AGENT_TERMS)).strip()


ENTRIES = list(_entries())


@pytest.mark.parametrize(("name", "entry"), ENTRIES, ids=[name for name, _ in ENTRIES])
def test_a_label_is_the_text_the_app_shows(name: str, entry: dict[str, str]) -> None:
    """Each label matches its catalogue text, or the seed, realm or locale it comes from."""
    source = entry.get("source")
    if source == "locale":
        assert entry["text"] in get_day_names("wide", locale="nl").values(), name
        return
    if source == "seed":
        assert entry["text"] in SEED, f"{name}: not in the demo seed"
        return
    if source == "realm":
        assert entry["text"] in NAMES, f"{name}: no development user has this name"
        return
    assert entry["key"] in NL, f"{name}: the catalogue has no key {entry['key']}"
    shown = _shown(entry["key"])
    if "template" in entry:
        assert shown == entry["template"], f"{name}: the catalogue says {shown!r}"
    elif "pattern" in entry:
        assert re.search(entry["pattern"], shown), f"{name}: the catalogue says {shown!r}"
    else:
        text = entry["text"]
        matches = {
            "exact": shown == text,
            "prefix": shown.startswith(text),
            "contains": text in shown,
        }
        assert matches[entry.get("match", "exact")], f"{name}: the catalogue says {shown!r}"


def test_every_label_says_where_its_text_comes_from() -> None:
    """A label names a catalogue key or a known source, and carries something to match."""
    for name, entry in ENTRIES:
        assert ("key" in entry) != ("source" in entry), name
        assert {"text", "pattern", "template"} & entry.keys(), name
        assert entry.get("source") in (None, "seed", "realm", "locale"), name
        assert entry.get("match", "exact") in ("exact", "prefix", "contains"), name
