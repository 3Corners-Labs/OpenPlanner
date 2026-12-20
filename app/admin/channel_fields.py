"""What the *Koppelingen* page's cards share: the permission, the page address and the inputs.

The mail, SMS and contact-center cards of an organisation (ADR 0022, ADR 0032 point 9) live on
one page under one permission (ADR 0131 point 9); their write-only secret inputs render the
same way.
"""

from typing import Annotated

from fastapi import Depends

from app.admin.authz import AdminContext, RequirePermission
from app.admin.forms import Field, FormData
from app.domain.authorization import Permission, Principal, Target, decide

Manage = Annotated[
    AdminContext,
    Depends(
        RequirePermission(Permission.INTEGRATIONS_MANAGE, organisation_param="org", fresh=True)
    ),
]
"""The permission of the organisation's *Koppelingen* page and of every form on it."""


View = Annotated[
    AdminContext, Depends(RequirePermission(Permission.INTEGRATIONS_VIEW, organisation_param="org"))
]
"""The permission of the organisation's *Koppelingen* page for who only reads it (ADR 0131 O2);
the page itself shows its forms only to who also holds ``integrations.manage``."""


def may_manage(principal: Principal, org: str) -> bool:
    """Return whether ``principal`` holds ``integrations.manage`` for organisation ``org``."""
    return decide(principal, Permission.INTEGRATIONS_MANAGE, Target.for_organisation(org)).allowed


def integrations_url(org: str) -> str:
    """Return the *Koppelingen* page of organisation ``org``."""
    return f"/admin/organisations/{org}/integrations"


def value_of(form: FormData, name: str, stored: object) -> str:
    """Return the submitted value of ``name``, else the stored one ('' for none)."""
    if name in form.values:
        return form.values[name]
    return "" if stored is None else str(stored)


def secret_field(
    name: str, label: str, hint: str, form: FormData, *, is_set: bool, required: bool
) -> Field:
    """Return a write-only secret input (ADR 0135 point 1): never echoed back.

    Args:
        name: Input name and id.
        label: Visible label.
        hint: What the secret is for; the state ("set" or "not set") is the field's own.
        form: The submitted form, for an error of this field.
        is_set: Whether a secret is stored. Then the input waits behind *Replace*.
        required: Whether a secret is needed; never when one is stored (a blank keeps it).
    """
    return Field(
        name,
        label,
        "secret",
        "",
        hint=hint,
        error=form.error_for(name),
        required=required and not is_set,
        secret_set=is_set,
    )
