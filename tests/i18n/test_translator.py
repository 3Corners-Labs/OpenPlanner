import io
import json
import logging

import pytest
import structlog

from app.i18n.translator import Translator
from app.logging import configure_logging
from tests.fakes.overrides import DictOverrides

CATALOGS = {
    "nl": {"greeting": "Hallo {name}", "only.nl": "Alleen NL"},
    "en": {"greeting": "Hello {name}"},
}


@pytest.fixture
def log_stream() -> io.StringIO:
    out = io.StringIO()
    configure_logging("DEBUG", stream=out)
    yield out
    structlog.reset_defaults()
    logging.getLogger().handlers.clear()


def test_requested_locale_from_catalogue() -> None:
    assert Translator(CATALOGS).gettext("en", "greeting", name="Ada") == "Hello Ada"


def test_falls_back_to_default_locale() -> None:
    assert Translator(CATALOGS).gettext("en", "only.nl") == "Alleen NL"


def test_unknown_locale_falls_back_to_default() -> None:
    assert Translator(CATALOGS).gettext("de", "greeting", name="Ada") == "Hallo Ada"


def test_missing_key_returns_key_and_logs_once(log_stream: io.StringIO) -> None:
    translator = Translator(CATALOGS)

    assert translator.gettext("en", "no.such.key") == "no.such.key"
    translator.gettext("en", "no.such.key")

    records = [json.loads(line) for line in log_stream.getvalue().splitlines()]
    assert records == [
        {
            "@timestamp": records[0]["@timestamp"],
            "log.level": "warning",
            "event.category": "operations",
            "event.action": "i18n.missing_key",
            "message": "Text no.such.key is missing in en.",
            "schema": "openplanner.event/3",
            "labels.key": "no.such.key",
            "labels.locale": "en",
        }
    ]


def test_global_override_beats_catalogue() -> None:
    overrides = DictOverrides({(None, "en", "greeting"): "Hi {name}"})

    assert Translator(CATALOGS, overrides).gettext("en", "greeting", name="Ada") == "Hi Ada"


def test_organisation_override_beats_global_override() -> None:
    overrides = DictOverrides(
        {(None, "en", "greeting"): "Hi {name}", (7, "en", "greeting"): "Welcome {name}"}
    )
    translator = Translator(CATALOGS, overrides)

    assert translator.gettext("en", "greeting", organisation_id=7, name="Ada") == "Welcome Ada"
    assert translator.gettext("en", "greeting", organisation_id=8, name="Ada") == "Hi Ada"


def test_override_in_requested_locale_beats_default_catalogue() -> None:
    overrides = DictOverrides({(None, "en", "only.nl"): "Only EN"})

    assert Translator(CATALOGS, overrides).gettext("en", "only.nl") == "Only EN"


def test_bind_returns_a_gettext_for_one_locale() -> None:
    _ = Translator(CATALOGS).bind("en")

    assert _("greeting", name="Ada") == "Hello Ada"
    assert _.locale == "en"


def test_bind_applies_organisation_overrides() -> None:
    overrides = DictOverrides({(7, "en", "greeting"): "Welcome {name}"})

    _ = Translator(CATALOGS, overrides).bind("en", organisation_id=7)

    assert _("greeting", name="Ada") == "Welcome Ada"


def test_locales_lists_catalogues_default_first() -> None:
    assert Translator({"en": {}, "de": {}, "nl": {}}).locales == ("nl", "de", "en")


def test_default_locale_catalogue_is_required() -> None:
    with pytest.raises(ValueError, match="nl"):
        Translator({"en": {}})


def test_has_key() -> None:
    translator = Translator(CATALOGS)

    assert translator.has_key("greeting")
    assert not translator.has_key("nope")


async def test_refresh_without_overrides_does_nothing() -> None:
    await Translator(CATALOGS).refresh()


async def test_refresh_goes_to_the_override_source() -> None:
    source = DictOverrides()
    called: list[bool] = []

    async def refresh() -> None:
        called.append(True)

    source.refresh = refresh  # type: ignore[method-assign]

    await Translator(CATALOGS, source).refresh()

    assert called == [True]


def test_a_language_added_in_the_portal_is_served_without_a_catalogue() -> None:
    overrides = DictOverrides(
        {(None, "de", "greeting"): "Hallo {name}!"}, languages={"de": "Deutsch"}
    )
    translator = Translator(CATALOGS, overrides)

    assert translator.locales == ("nl", "de", "en")
    assert translator.autonym("de") == "Deutsch"
    assert translator.gettext("de", "greeting", name="Ada") == "Hallo Ada!"
    assert translator.gettext("de", "only.nl") == "Alleen NL"  # what it lacks falls back to Dutch


def test_the_name_of_a_shipped_language_comes_from_its_catalogue() -> None:
    translator = Translator(
        {"nl": {"language.autonym": "Nederlands"}, "en": {"language.autonym": "English"}}
    )

    assert [translator.autonym(code) for code in translator.locales] == ["Nederlands", "English"]


def test_a_service_built_once_sees_a_language_switched_on_later() -> None:
    overrides = DictOverrides()
    translator = Translator(CATALOGS, overrides)
    live = translator.live_locales
    assert list(live) == ["nl", "en"]
    assert "de" not in live

    overrides.added["de"] = "Deutsch"

    assert list(live) == ["nl", "de", "en"]
    assert "de" in live
    assert len(live) == 3
    assert live[1] == "de"
    assert live[:2] == ("nl", "de")
