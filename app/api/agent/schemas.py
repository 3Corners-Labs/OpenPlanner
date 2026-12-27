"""Response models of the machine API; they define the OpenAPI spec (ADR 0023).

No model has a field for personal data. Times are ISO 8601 in UTC, with the group's local date
and time next to them so a bot can speak them without converting time zones.
"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.domain.chain_readiness import Verdict
from app.domain.checks import CheckArea, CheckStatus


class TokenResponse(BaseModel):
    """An access token (RFC 6749 §5.1)."""

    access_token: str = Field(description="Opaque bearer token; send as `Authorization: Bearer`.")
    token_type: str = Field("Bearer", description="Always `Bearer`.")
    expires_in: int = Field(description="Lifetime in seconds; request a new token after it.")
    scope: str = Field(description="Space-separated scopes of this token.")


class ErrorResponse(BaseModel):
    """Every refusal: a machine-readable code, never input or personal data."""

    error: str = Field(
        description="`invalid_request`, `invalid_client`, `invalid_scope`, `invalid_token`, "
        "`insufficient_scope`, `group_not_found`, `invalid_range`, `rate_limited`, "
        "`temporarily_unavailable` (the API is switched off), …"
    )


class ClientInfo(BaseModel):
    """Who the token belongs to and what it may reach."""

    client_id: str
    name: str
    organisation: str | None = Field(
        description="Slug of the client's organisation; `null` for the operations client only."
    )
    groups: list[str] | None = Field(
        description="Group slugs the client is narrowed to; `null` means every group of the "
        "organisation."
    )
    scopes: list[str] = Field(description="Scopes of this token.")
    token_expires_at: datetime


class GroupInfo(BaseModel):
    """A group (team) whose appointments the client may handle."""

    slug: str
    name: str
    timezone: str = Field(description="IANA time zone of the group, e.g. `Europe/Amsterdam`.")
    slot_minutes: int = Field(description="Length of one appointment.")


class SlotInfo(BaseModel):
    """A free appointment time."""

    start: datetime = Field(description="Start in UTC.")
    end: datetime = Field(description="End in UTC.")
    local_date: date = Field(description="Date in the group's time zone.")
    local_time: str = Field(description="Start time in the group's time zone, `HH:MM`.")
    label: str = Field(description="Date and time as text in the requested language.")
    remaining: int = Field(description="Places left at this time.")


class AvailabilityResponse(BaseModel):
    """The free times of one group between two local dates."""

    group: str
    timezone: str
    slots: list[SlotInfo]


class PlanChange(BaseModel):
    """One object a configuration document would create, change or delete: no value."""

    action: str = Field(description="`create`, `update` or `delete`.")
    kind: str = Field(description="The kind of object, as the document names it.")
    path: str = Field(description="Where the object is in the document.")
    fields: list[str] = Field(description="The names of the fields written; none for a delete.")


class PlanRefusal(BaseModel):
    """One thing that stops a plan: where, why and which field, never a value."""

    path: str = Field(description="Where in the document the offending object is.")
    code: str = Field(description="The refusal code, for example `configuration_object_in_use`.")
    field: str | None = Field(description="The offending field, when the refusal is about one.")


class ConfigurationPlan(BaseModel):
    """What applying a configuration document would do (ADR 0099): names, never values."""

    ok: bool = Field(description="Whether the plan can be applied: nothing refuses it.")
    plan_hash: str = Field(description="Send it as `X-Plan-Hash` to apply exactly this plan.")
    changes: list[PlanChange]
    refusals: list[PlanRefusal]


class ConfigurationApplied(BaseModel):
    """What applying a configuration document did (ADR 0099)."""

    applied: bool = Field(description="Whether the plan was written; false when it was refused.")
    settings_version: int | None = Field(
        description="The new settings version, or null when nothing was written."
    )
    plan: ConfigurationPlan


class UsageRow(BaseModel):
    """One hourly figure of a group: a metric, its cuts and the count (ADR 0117)."""

    hour: str = Field(description="The UTC hour, RFC 3339, e.g. `2026-11-04T10:00:00Z`.")
    organisation: str = Field(description="Slug of the organisation.")
    group: str = Field(description="Slug of the group.")
    metric: str = Field(description="Metric id from `docs/reporting.md`, e.g. `U1`.")
    booking_kind: str | None = None
    dispatch_kind: str | None = None
    subject: str | None = None
    locale: str | None = None
    channel: str | None = None
    outcome: str | None = None
    actor_class: str | None = None
    reason: str | None = None
    bucket: int | None = Field(None, description="Duration bucket 0 to 9 (-10 to -1 when signed).")
    count: int = Field(
        description="How many facts fell in this hour and cut; at least the "
        "installation's threshold, smaller cells are not returned."
    )
    sum: int | None = Field(None, description="What the metric adds up (seconds or a number).")
    max: int | None = Field(None, description="The largest value in the cell (metric Q9).")


class UsagePageResponse(BaseModel):
    """A page of usage rows (JSON format); `csv` and `ndjson` carry the same rows."""

    schema_: str = Field(
        "openplanner.usage/1", alias="schema", description="The version of the row layout."
    )
    as_of: datetime | None = Field(description="When the rollup last ran; `null` if it never did.")
    next_cursor: str | None = Field(
        description="Pass as `cursor` for the next page; `null` at the end."
    )
    rows: list[UsageRow]

    model_config = {"populate_by_name": True}


class ChangeRequestBody(BaseModel):
    """A caller's request to cancel or move their appointment (ADR 0023 step 2)."""

    action: Literal["cancel", "reschedule"] = Field(description="What the caller asks for.")
    phone: str = Field(
        min_length=6,
        max_length=32,
        description="The caller's phone number as they gave it; the group's country is assumed "
        "without a `+` prefix. Never stored or returned.",
    )
    code: str = Field(
        min_length=8,
        max_length=16,
        description="The appointment code from the participant's messages: eight digits, spaces "
        "and dashes allowed. Never stored or returned.",
    )
    start: datetime | None = Field(
        None,
        description="For `reschedule`: the new start, a `start` from the availability call. "
        "Leave it out for `cancel`.",
    )


class ChangeRequestInfo(BaseModel):
    """A change request: what was asked and where it stands; never which appointment."""

    id: str = Field(description="Ask the status with it.")
    action: str = Field(description="`cancel` or `reschedule`.")
    start: datetime | None = Field(description="The requested new start (UTC), or `null`.")
    status: str = Field(
        description="`pending` (waiting for the participant, also when nothing matched), "
        "`confirmed` or `expired`."
    )
    expires_at: datetime = Field(description="Until when the participant can confirm it.")


class ReadinessReason(BaseModel):
    """One link of a group's chain that is not as it should be: a code, never a name."""

    code: str = Field(
        description="A stable code such as `no_provider`, `check_never_run`, "
        "`webex.host.not_found` or `worker.stale`. The code carries no host address, queue name "
        "or personal data."
    )
    area: CheckArea = Field(description="Which part of the chain it is about.")
    status: CheckStatus = Field(
        description="`fail` keeps video appointments from being made, `warn` is worth a look."
    )


class ReadinessResponse(BaseModel):
    """Whether a group can take video appointments right now (ADR 0139)."""

    group: str = Field(description="The group's slug.")
    verdict: Verdict = Field(
        description="`ready`: nothing blocks. `not_ready`: a link failed. `unverified`: nothing "
        "failed but the group was never checked. `not_applicable`: the group has no Webex host."
    )
    reasons: list[ReadinessReason] = Field(
        description="Everything that is not fine, failures first; empty when there is none."
    )
    checked_at: datetime | None = Field(
        description="When the group's connection was last checked (UTC), `null` when never."
    )
    check_age_minutes: int | None = Field(
        description="Minutes since that check, `null` when never. A caller that wants a freshness "
        "limit of its own decides on this."
    )
