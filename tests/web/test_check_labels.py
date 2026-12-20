"""The texts of the group check's findings: every cause of a refused meeting has one."""

import pytest

from app.adapters.group_check import refusal_finding
from app.domain.scheduling_refusal import RefusalCause
from app.i18n import Translator, load_catalogues
from app.web.check_labels import FINDING_LABELS

TRANSLATOR = Translator(load_catalogues())
PARAMS = {
    "host": "host@voorbeeld.nl",
    "error": "rejected_403",
    "reason": "refused",
    "sites": "acme.webex.com",
}


@pytest.mark.parametrize("cause", list(RefusalCause))
def test_every_cause_of_a_refused_meeting_has_a_finding_with_a_text_in_both_languages(
    cause: RefusalCause,
) -> None:
    key = FINDING_LABELS[refusal_finding(cause)]

    for locale in ("nl", "en"):
        text = TRANSLATOR.gettext(locale, key, **PARAMS)
        assert text != key
        assert "{" not in text


def test_an_unknown_cause_keeps_the_general_finding() -> None:
    assert refusal_finding(RefusalCause.UNKNOWN) == "webex.host_refused"
    assert refusal_finding(RefusalCause.HOST_SITE) == "webex.refused.host_site"
