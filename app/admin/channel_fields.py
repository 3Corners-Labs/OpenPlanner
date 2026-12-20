"""What the *Koppelingen* page's cards share: the permission, the page address and the inputs.

The mail, SMS and contact-center cards of an organisation (ADR 0022, ADR 0032 point 9) live on
one page under one permission (ADR 0131 point 9); their write-only secret inputs render the
same way.
"""

from datetime import datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import Depends, Request

from app.admin.authz import AdminContext, RequirePermission
from app.admin.forms import Field, FormData, moment_label
from app.domain.authorization import Permission
from app.domain.webhook_secrets import WebhookSecrets
from app.web.locale import RequestLocale

Manage = Annotated[
    AdminContext,
    Depends(
        RequirePermission(Permission.INTEGRATIONS_MANAGE, organisation_param="org", fresh=True)
    ),
]
"""The permission of the organisation's *Koppelingen* page and of every form on it."""


def integrations_url(org: str) -> str:
    """Return the *Koppelingen* page of organisation ``org``."""
    return f"/admin/organisations/{org}/integrations"


def secret_state(
    request: Request,
    locale: RequestLocale,
    tz: ZoneInfo,
    made: datetime | None,
    *,
    has_previous: bool,
) -> tuple[str, str]:
    """Return when a webhook secret was made and until when the previous one still verifies.

    Both are written in the organisation's timezone, ``""`` for none (ADR 0124 point 8). The card
    never sees a secret: placeholders stand in so that the one rule of ``WebhookSecrets`` answers.
    """
    settings = request.app.state.settings
    overlap = timedelta(minutes=settings.webhook_secret_overlap_minutes)
    shape = WebhookSecrets("", "-" if has_previous else None, made)
    until = shape.previous_valid_until(request.app.state.clock.now(), overlap)
    return (
        moment_label(made, tz, locale.code) if made else "",
        moment_label(until, tz, locale.code) if until else "",
    )


def value_of(form: FormData, name: str, stored: object) -> str:
    """Return the submitted value of ``name``, else the stored one ('' for none)."""
    if name in form.values:
        return form.values[name]
    return "" if stored is None else str(stored)


def secret_field(name: str, label: str, hint: str, form: FormData, required: bool) -> Field:
    """Return a write-only secret input: always empty, never echoed back."""
    return Field(
        name,
        label,
        "password",
        "",
        hint=hint,
        error=form.error_for(name),
        required=required,
        attributes={"autocomplete": "new-password", "spellcheck": "false"},
    )
