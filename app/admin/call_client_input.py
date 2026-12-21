"""The group settings form's choice of client and what it offers next to the call (ADR 0123 6a).

Next to ``app.admin.task_kind_input``: ``with_call_client_fields`` puts the select for
``join_client`` and the select for ``embedded_call_webex_option`` into the integration inputs, and
``read_call_client`` reads what the form chose, refusing ``embedded`` where the rules of
``app.domain.call_client`` do:

    - it is offered only while ``embedded_call_enabled`` is on; a group that already holds it keeps
      it on the list (saving another setting never resets it) and is told that participants get
      the redirect while the switch is off;
    - choosing it afresh is refused until the Service App check that counts for the group's
      organisation minted a guest token: the organisation's own once its meetings go through its
      own Webex connection, the installation's otherwise (ADR 0131 point 4). The hint and the
      refusal name the page where that check runs.

Nothing is looked up here: the view that renders or saves the form resolves the platform switch,
the guest check that counts (``EmbeddedOffer``, from ``GuestChecks``) and the organisation's value
of the option, and hands them in.

The option's select is shown wherever ``embedded`` is offered or held. Its first choice, "as the
organisation", stores nothing (a service without its own value follows the organisation's), so a
save that did not touch it never pins the organisation's current value; a form without the select
keeps what the group has.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from app.admin.forms import Field, FormData, Option
from app.domain.call_client import EmbeddedBlocker, embedded_blocker, newly_embedded
from app.domain.call_page import OtherWayOffer
from app.domain.guest_access import GuestCheck
from app.domain.planning import GroupSettings
from app.domain.scheduling import JoinClient
from app.i18n import BoundGettext

CLIENT_FIELD = "join_client"
OPTION_FIELD = "embedded_call_webex_option"
AFTER_FIELD = "trial_calls_per_booking"
"""The input the two selects follow: the trial call's last setting, where ``join_client`` sat."""

FOLLOW_ORGANISATION = ""
"""The value of the option's first choice: no value of its own, the organisation's holds."""

CLIENT_LABELS: dict[JoinClient, str] = {
    JoinClient.BROWSER: "admin.group.join_client_browser",
    JoinClient.CHOICE: "admin.group.join_client_choice",
    JoinClient.EMBEDDED: "admin.group.join_client_embedded",
}
"""The label of each client; every client has one (a test checks)."""
OPTION_LABELS: dict[OtherWayOffer, str] = {
    OtherWayOffer.HIDDEN: "admin.group.webex_option_hidden",
    OtherWayOffer.ON_FAILURE: "admin.group.webex_option_on_failure",
    OtherWayOffer.ALWAYS: "admin.group.webex_option_always",
}
"""The label of each value of the option."""
BLOCKER_MESSAGES: dict[EmbeddedBlocker, str] = {
    EmbeddedBlocker.PLATFORM_SWITCH: "admin.form.error.embedded_platform_switch",
    EmbeddedBlocker.GUEST_CHECK: "admin.form.error.embedded_guest_check",
    EmbeddedBlocker.OWN_GUEST_CHECK: "admin.form.error.embedded_own_guest_check",
}
"""The plain sentence of each reason ``embedded`` is refused. The platform switch's is kept for
completeness: the form does not offer ``embedded`` while the switch is off, so only the
configuration package reaches that reason (``EmbeddedBlocker.PLATFORM_SWITCH``)."""
UNCHECKED_HINTS: dict[tuple[bool, EmbeddedBlocker], str] = {
    (False, EmbeddedBlocker.GUEST_CHECK): "admin.field.join_client_embedded_unchecked",
    (True, EmbeddedBlocker.GUEST_CHECK): "admin.field.join_client_embedded_held_unchecked",
    (False, EmbeddedBlocker.OWN_GUEST_CHECK): "admin.field.join_client_embedded_own_unchecked",
    (True, EmbeddedBlocker.OWN_GUEST_CHECK): "admin.field.join_client_embedded_own_held_unchecked",
}
"""The note on the client's select while the switch is on and the check that counts minted no
guest, by whether the group holds ``embedded`` and the reason: each names the page where that
check runs."""


@dataclass(frozen=True)
class EmbeddedOffer:
    """What this installation allows a service to choose (ADR 0123 points 17 and 18).

    Attributes:
        enabled: ``embedded_call_enabled``, the platform switch.
        guest_check: The Service App check that counts for the group's organisation, and
            whether it minted a guest token.
    """

    enabled: bool
    guest_check: GuestCheck

    @property
    def blocker(self) -> EmbeddedBlocker | None:
        """Why ``embedded`` cannot be chosen now, ``None`` when it can."""
        return embedded_blocker(platform_enabled=self.enabled, guest_check=self.guest_check)


def shown_client(form: FormData, current: GroupSettings, offer: EmbeddedOffer) -> JoinClient:
    """Return the client the form shows: the submitted one when it is offered, else the group's.

    The task kind's select follows it (``group_routes``), so the two agree on a refused form.
    """
    try:
        submitted = JoinClient(form.values.get(CLIENT_FIELD, current.join_client.value))
    except ValueError:
        return current.join_client
    return (
        submitted
        if submitted in offered_clients(current.join_client, offer)
        else current.join_client
    )


def offered_clients(held: JoinClient | None, offer: EmbeddedOffer) -> tuple[JoinClient, ...]:
    """Return the clients a select offers: ``embedded`` only while the switch is on or held.

    ``held`` is the client stored now (a service's, or a flow's own; ``None`` for none). The
    service form and the flow editor (ADR 0123 step 12) offer the same clients.
    """
    return tuple(
        client
        for client in JoinClient
        if client is not JoinClient.EMBEDDED or offer.enabled or held is client
    )


def lower_first(label: str) -> str:
    """Return ``label`` with a lower-case first letter, to stand inside a sentence ("as ...")."""
    return label[:1].lower() + label[1:]


def _option_offered(current: GroupSettings, offer: EmbeddedOffer) -> bool:
    """Return whether the option's select is shown: ``embedded`` is offered or held.

    The same test decides what is read back, so a post that names a field the page did not show
    is ignored.
    """
    return offer.enabled or current.join_client is JoinClient.EMBEDDED


def with_call_client_fields(
    fields: Sequence[Field],
    form: FormData,
    current: GroupSettings,
    offer: EmbeddedOffer,
    organisation_option: OtherWayOffer,
    _: BoundGettext,
) -> list[Field]:
    """Return ``fields`` with the client's select and the option's, after the trial call's input.

    The hint of the client's select says what a held ``embedded`` does while the switch is off
    (participants get the redirect) and, while the switch is on and the check has not passed, why
    choosing it will be refused, or, for a group that holds it, what to do about it. The option's
    select is there whenever ``embedded`` is offered or held; its first choice names
    ``organisation_option``, the value that holds for a service without its own.
    """
    held = current.join_client is JoinClient.EMBEDDED
    hint = _("admin.field.join_client_hint")
    blocker = offer.blocker
    note = UNCHECKED_HINTS.get((held, blocker)) if blocker is not None else None
    if held and not offer.enabled:
        hint = f"{hint} {_('admin.field.join_client_embedded_off')}"
    elif note is not None:
        hint = f"{hint} {_(note)}"
    extra = [
        Field(
            CLIENT_FIELD,
            _("admin.field.join_client"),
            "select",
            shown_client(form, current, offer).value,
            hint=hint,
            error=form.error_for(CLIENT_FIELD),
            options=tuple(
                Option(c.value, _(CLIENT_LABELS[c]))
                for c in offered_clients(current.join_client, offer)
            ),
        )
    ]
    if _option_offered(current, offer):
        own = current.embedded_call_webex_option
        value = (
            form.values[OPTION_FIELD]
            if OPTION_FIELD in form.values
            else (own.value if own else FOLLOW_ORGANISATION)
        )
        named = _(OPTION_LABELS[organisation_option])
        follow = _("admin.group.webex_option_follow", value=lower_first(named))
        extra.append(
            Field(
                OPTION_FIELD,
                _("admin.field.embedded_call_webex_option"),
                "select",
                value,
                hint=_("admin.field.embedded_call_webex_option_hint"),
                error=form.error_for(OPTION_FIELD),
                options=(
                    Option(FOLLOW_ORGANISATION, follow),
                    *(Option(o.value, _(OPTION_LABELS[o])) for o in OtherWayOffer),
                ),
            )
        )
    after = next((n for n, f in enumerate(fields) if f.name == AFTER_FIELD), len(fields) - 1) + 1
    return [*fields[:after], *extra, *fields[after:]]


def read_call_client(
    form: FormData, current: GroupSettings, offer: EmbeddedOffer
) -> tuple[JoinClient | None, OtherWayOffer | None]:
    """Return the client and the option the form chose; a refused choice is a field error.

    ``embedded`` is accepted when the group already holds it, or when the switch is on and the
    guest check passed; otherwise the select gets a plain sentence and nothing is saved. The
    option is ``None`` for "as the organisation" (and while the form refused, when nothing is
    saved anyway); a form without the option's select keeps the group's value.
    """
    allowed = {client.value for client in offered_clients(current.join_client, offer)}
    chosen = form.choice(CLIENT_FIELD, allowed)
    client = JoinClient(chosen) if chosen else None
    if newly_embedded(client, current.join_client):
        blocker = offer.blocker
        if blocker is not None:
            form.reject(CLIENT_FIELD, BLOCKER_MESSAGES[blocker])
            client = None
    option = current.embedded_call_webex_option
    if _option_offered(current, offer) and OPTION_FIELD in form.values:
        picked = (
            None
            if form.values[OPTION_FIELD] == FOLLOW_ORGANISATION
            else form.choice(OPTION_FIELD, {o.value for o in OtherWayOffer})
        )
        option = OtherWayOffer(picked) if picked else None
    return client, option
