"""The ``StaffDirectory`` of the bundled Keycloak, over its admin REST API (ADR 0095).

The portal logs in as the service account ``openplanner-directory`` (client credentials)
whose only roles are ``manage-users`` and ``view-realm`` of the realm. It reads and writes
people and their ``entitlements`` attribute, which the realm maps to the claim of ADR 0049.
Every failure is a ``DirectoryError`` with a short code; the provider's own message is never
passed on, because it may quote an address.

    token  POST  {host}/realms/{realm}/protocol/openid-connect/token
    users  GET   {admin}/users                     POST {admin}/users
    user   GET   {admin}/users/{id}                PUT  {admin}/users/{id}
    mail   PUT   {admin}/users/{id}/execute-actions-email?lifespan=N
"""

import time
from collections.abc import Collection
from typing import Any
from urllib.parse import quote

import httpx

from app.config import Settings
from app.domain.identity import PLATFORM, provider_of
from app.domain.ports import StaffDirectory
from app.domain.staff_directory import (
    ADMIN_URL_PATTERN,
    DirectoryError,
    DirectoryUser,
    NewStaffMember,
    StaffAction,
)

ENTITLEMENTS_ATTRIBUTE = "entitlements"
"""The user attribute the realm template maps to ``openplanner_entitlements``."""

_PROFILE_FIELDS = ("username", "email", "firstName", "lastName")
"""What an update of the attributes must repeat, or Keycloak empties it (tried on 26.8)."""


_ACTIONS = {
    StaffAction.UPDATE_PASSWORD: "UPDATE_PASSWORD",
    StaffAction.VERIFY_EMAIL: "VERIFY_EMAIL",
}
_PAGE = 500
"""How many people one request of a listing asks for."""
_TIMEOUT = 10.0
_TOKEN_MARGIN = 10.0


class KeycloakDirectory:
    """Staff of one Keycloak realm, managed through its admin API."""

    def __init__(
        self,
        admin_url: str,
        client_id: str,
        client_secret: str,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """Remember where the realm is and who we are.

        Args:
            admin_url: The realm's admin API, ``…/admin/realms/<realm>``.
            client_id: The service account's client id.
            client_secret: Its secret; never logged.
            client: An HTTP client, for tests.

        Raises:
            ValueError: If ``admin_url`` is not a realm admin URL.
        """
        found = ADMIN_URL_PATTERN.match(admin_url.rstrip("/"))
        if found is None:
            raise ValueError("KEYCLOAK_ADMIN_URL must end in /admin/realms/<realm>")
        self._admin = admin_url.rstrip("/")
        self._token_url = (
            f"{found.group('host')}/realms/{found.group('realm')}/protocol/openid-connect/token"
        )
        self._client_id = client_id
        self._secret = client_secret
        self._http = client or httpx.AsyncClient(timeout=_TIMEOUT)
        self._token: str | None = None
        self._expires = 0.0

    async def _bearer(self) -> dict[str, str]:
        """Return the Authorization header, asking for a token when the last one ran out."""
        if self._token is None or time.monotonic() >= self._expires:
            try:
                response = await self._http.post(
                    self._token_url,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": self._client_id,
                        "client_secret": self._secret,
                    },
                )
            except httpx.HTTPError as error:
                raise DirectoryError("unreachable") from error
            if response.status_code != 200:
                raise DirectoryError("refused")
            body = response.json()
            self._token = str(body["access_token"])
            self._expires = time.monotonic() + float(body.get("expires_in", 60)) - _TOKEN_MARGIN
        return {"Authorization": f"Bearer {self._token}"}

    async def _call(
        self, method: str, path: str, *, ok: tuple[int, ...] = (200, 204), **kwargs: Any
    ) -> httpx.Response:
        """Call the admin API; map every failure to a code."""
        headers = await self._bearer()
        try:
            response = await self._http.request(
                method, f"{self._admin}{path}", headers=headers, **kwargs
            )
        except httpx.HTTPError as error:
            raise DirectoryError("unreachable") from error
        if response.status_code in ok:
            return response
        if response.status_code in (401, 403):
            raise DirectoryError("refused")
        if response.status_code == 404:
            raise DirectoryError("not_found")
        if response.status_code == 409:
            raise DirectoryError("conflict")
        raise DirectoryError("failed")

    async def reachable(self) -> bool:
        """Return whether a one-person listing works with the service account."""
        try:
            await self._call("GET", "/users", params={"max": 1})
        except DirectoryError:
            return False
        return True

    async def list_users(self) -> list[DirectoryUser]:
        """Return every person of the realm, page by page.

        A release of a replaced login suffix (ADR 0106 point 10) rests on this being the whole
        realm, so a full page asks for the next one.
        """
        users: list[DirectoryUser] = []
        while True:
            response = await self._call("GET", "/users", params={"max": _PAGE, "first": len(users)})
            page = response.json()
            users.extend(_user(item) for item in page)
            if len(page) < _PAGE:
                return users

    async def get_user(self, user_id: str) -> DirectoryUser | None:
        """Return one person, or ``None`` when the provider does not know the id."""
        try:
            response = await self._call("GET", _user_path(user_id))
        except DirectoryError as error:
            if error.code == "not_found":
                return None
            raise
        return _user(response.json())

    async def user_name_taken(self, username: str) -> bool:
        """Return whether the realm holds exactly this user name (``exact=true``)."""
        return await self._holds("username", username)

    async def address_taken(self, address: str) -> bool:
        """Return whether a person of the realm holds exactly this address (``exact=true``)."""
        return await self._holds("email", address)

    async def _holds(self, attribute: str, value: str) -> bool:
        """Return whether a person has exactly ``value`` as ``attribute``.

        The provider offers this search only as a query, so the value is in the address of a
        call that stays between the portal and its own provider.
        """
        response = await self._call(
            "GET", "/users", params={attribute: value, "exact": "true", "max": 1}
        )
        return bool(response.json())

    async def create_user(self, new: NewStaffMember, values: Collection[str]) -> DirectoryUser:
        """Create a person who must set a password and confirm the address at first use."""
        response = await self._call(
            "POST",
            "/users",
            ok=(201,),
            json={
                "username": new.username or new.email,
                "email": new.email,
                "firstName": new.first_name,
                "lastName": new.last_name,
                "enabled": True,
                "emailVerified": False,
                "requiredActions": ["UPDATE_PASSWORD", "VERIFY_EMAIL"],
                "attributes": {ENTITLEMENTS_ATTRIBUTE: sorted(values)},
            },
        )
        user_id = response.headers.get("Location", "").rsplit("/", 1)[-1]
        created = await self.get_user(user_id) if user_id else None
        if created is None:
            raise DirectoryError("failed")
        return created

    async def _write(self, user_id: str, **fields: Any) -> None:
        """Write ``fields`` of the person and nothing else.

        Keycloak keeps a field that an update leaves out (tried on 26.8), so a write never
        sends back what it read a moment earlier: a person disabled or given other rights in
        between stays so. The exception is ``attributes``, see ``set_entitlements``.
        """
        await self._call("PUT", _user_path(user_id), json=fields)

    async def set_entitlements(self, user_id: str, values: Collection[str]) -> None:
        """Replace the entitlement attribute, keeping every other attribute.

        An update that names ``attributes`` replaces them all, and the provider then empties
        the names and the address unless they are sent along (``_PROFILE_FIELDS``). So this
        one write is a read followed by a write, and sends those back as read; the enabled
        state is left out and stays the provider's.
        """
        response = await self._call("GET", _user_path(user_id))
        body: dict[str, Any] = response.json()
        attributes = dict(body.get("attributes") or {})
        attributes[ENTITLEMENTS_ATTRIBUTE] = sorted(values)
        profile = {name: body[name] for name in _PROFILE_FIELDS if name in body}
        await self._write(user_id, **profile, attributes=attributes)

    async def set_enabled(self, user_id: str, enabled: bool) -> None:
        """Enable or disable the person."""
        await self._write(user_id, enabled=enabled)

    async def set_email(self, user_id: str, email: str) -> None:
        """Replace the address and mark it unconfirmed; the user name stays as it is."""
        await self._write(user_id, email=email, emailVerified=False)

    async def send_actions_email(
        self, user_id: str, actions: Collection[StaffAction], lifespan_seconds: int
    ) -> None:
        """Mail the person a link; a mail the provider cannot send is code ``mail``."""
        try:
            await self._call(
                "PUT",
                _user_path(user_id) + "/execute-actions-email",
                params={"lifespan": lifespan_seconds},
                json=[_ACTIONS[a] for a in actions],
            )
        except DirectoryError as error:
            if error.code == "failed":
                raise DirectoryError("mail") from error
            raise


def _user_path(user_id: str) -> str:
    """Return the admin API path of one person, with the id as a single path segment.

    The id comes from a form; unencoded, ``./`` and ``../`` in it would be resolved by the HTTP
    client and reach another person's record, and an empty one would name the whole list.

    Raises:
        DirectoryError: With code ``not_found`` for an id that is no path segment of its own.
    """
    if user_id in {"", ".", ".."}:
        raise DirectoryError("not_found")
    return f"/users/{quote(user_id, safe='')}"


def _user(item: dict[str, Any]) -> DirectoryUser:
    """Translate Keycloak's representation of a person."""
    attributes = item.get("attributes") or {}
    return DirectoryUser(
        id=str(item["id"]),
        username=str(item.get("username", "")),
        email=str(item.get("email", "")),
        first_name=str(item.get("firstName", "")),
        last_name=str(item.get("lastName", "")),
        enabled=bool(item.get("enabled", True)),
        entitlements=frozenset(attributes.get(ENTITLEMENTS_ATTRIBUTE, [])),
        email_verified=bool(item.get("emailVerified", False)),
    )


def directory_from_settings(settings: Settings) -> StaffDirectory | None:
    """Return the staff directory of the bundled Keycloak, or ``None`` without its settings."""
    secret = settings.keycloak_directory_client_secret
    if not settings.keycloak_admin_url or secret is None:
        return None
    return KeycloakDirectory(
        settings.keycloak_admin_url,
        settings.keycloak_directory_client_id,
        secret.get_secret_value(),
    )


class DirectoryAddresses:
    """``StaffAddresses`` over the bundled provider's directory (ADR 0117 point 16).

    The fallback of ``StoredAddresses``, for a person whose login stored none. A person it does
    not hold, one who is disabled, one whose address is not confirmed (an admin may have set
    it, ADR 0095 step 6), a provider without a directory or one that does not answer has none:
    the digest skips them rather than fail.

    Args:
        directory: The provider's directory, or ``None`` for a provider without one.
    """

    def __init__(self, directory: StaffDirectory | None) -> None:
        """Store the directory."""
        self._directory = directory

    async def address_of(self, subject: str) -> str | None:
        """Return the address of the person whose provider id is ``subject``, or ``None``."""
        if self._directory is None or provider_of(subject) != PLATFORM:
            return (
                None  # only the bundled provider's own people: another provider's sub is no id here
            )
        try:
            user = await self._directory.get_user(subject)
        except DirectoryError:
            return None
        if user is None or not (user.enabled and user.email_verified):
            return None
        return user.email or None
