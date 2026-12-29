"""Bodies and answers of the operations client's routes (ADR 0159).

The status holds counts, codes, versions and times only. The one body with personal data is the
administrator to invite; no answer repeats it.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.domain.backup_age import BackupGrade
from app.domain.data_migrations import MigrationState
from app.domain.staff_directory import AdministratorState
from app.domain.storage import StorageGrade
from app.domain.tls import Finding
from app.domain.updates import LineStatus, UpdateAction, UpdateStatus, UpdateStep

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Address = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]


class UpdateRequestInfo(BaseModel):
    """An update or restore that waits, runs or ended in the last day."""

    action: UpdateAction
    target: str
    status: UpdateStatus
    step: UpdateStep | None = Field(description="The step the updater reported last.")
    reason: str = Field(description="The updater's code of a rollback or failure, else empty.")
    requested_at: datetime
    finished_at: datetime | None


class UpdateInfo(BaseModel):
    """What the installation knows about newer versions."""

    channel: str
    checked_at: datetime | None = Field(description="Last look for releases; `null`: never.")
    available: str | None = Field(description="A newer version that can be installed now.")
    support: LineStatus | None = Field(description="Support of the running line, when known.")
    supported_until: str | None
    open: UpdateRequestInfo | None
    latest: UpdateRequestInfo | None = Field(description="What ended in the last day.")


class DataMigrationInfo(BaseModel):
    """A long data migration that is not finished."""

    name: str
    state: MigrationState
    percent: int | None
    error: str


class WorkerInfo(BaseModel):
    """The process that carries out the jobs."""

    alive: bool
    seen_at: datetime | None
    version: str | None


class QueueInfo(BaseModel):
    """The jobs of the whole installation, as counts."""

    pending: int
    overdue: int
    running: int
    failed: int


class CertificateInfo(BaseModel):
    """The certificate of the public address at the latest check."""

    finding: Finding
    checked_at: datetime
    valid_until: datetime | None


class BackupInfo(BaseModel):
    """The copies the application makes before an update; not the back-ups of the host."""

    count: int
    oldest_at: datetime | None
    grade: BackupGrade


class StorageInfo(BaseModel):
    """The data volume."""

    grade: StorageGrade
    free_percent: int
    database_bytes: int


class InstallationInfo(BaseModel):
    """How the installation stands: counts, codes, versions and times only."""

    verdict: Literal["ok", "attention"]
    attention: list[str] = Field(
        description="Codes of what a person should look at, such as `worker_silent`, "
        "`jobs_failed`, `certificate_expiring` or `storage_low`; new codes may be added."
    )
    at: datetime
    version: str = Field(description="Empty for a build that is no release.")
    commit: str
    maintenance: bool
    update: UpdateInfo
    data_migrations: list[DataMigrationInfo]
    worker: WorkerInfo
    queue: QueueInfo
    certificate: CertificateInfo | None = Field(description="`null` before the first check.")
    update_backups: BackupInfo
    storage: StorageInfo | None = Field(description="`null` when it cannot be measured.")
    client_secret_expires_at: datetime = Field(
        description="From then on the operations client gets no token until the host sets another "
        "secret."
    )


class OrganisationBody(BaseModel):
    """The organisation to create."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    default_locale: str = Field("nl", max_length=20, description="A language that is served.")


class OrganisationInfo(BaseModel):
    """An organisation, without anything about its teams or people."""

    organisation: str = Field(description="Its slug, fixed from the creation on.")
    name: str
    default_locale: str
    administrator: AdministratorState | None = Field(
        description="Where its administrator stands; `null` when the installation has no "
        "directory to ask (another identity provider)."
    )


class AdministratorBody(BaseModel):
    """The person to invite. Never logged, audited or answered."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    first_name: Name = Field(repr=False)
    last_name: Name = Field(repr=False)
    email: Address = Field(repr=False)
    resend: bool = Field(
        False, description="Mail the invitation again to a person who has not logged in yet."
    )


class AdministratorInfo(BaseModel):
    """Where the invited administrator stands."""

    organisation: str
    state: AdministratorState
