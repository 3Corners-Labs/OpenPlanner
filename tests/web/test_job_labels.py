"""The one table of job type labels covers every job type in both languages."""

from app.domain.job_plan import JobType
from app.i18n import CATALOGUE_DIR, load_catalogues
from app.web.job_labels import JOB_TYPE_LABELS

REQUIRED_LOCALES = ("nl", "en")


def test_every_job_type_has_a_label_in_dutch_and_english() -> None:
    catalogues = load_catalogues(CATALOGUE_DIR)

    assert set(JOB_TYPE_LABELS) == set(JobType)
    for job_type, key in JOB_TYPE_LABELS.items():
        for locale in REQUIRED_LOCALES:
            assert catalogues[locale].get(key, "").strip(), (job_type, locale)
