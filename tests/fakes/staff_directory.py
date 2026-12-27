from collections.abc import Collection
from dataclasses import replace

from app.domain.staff_directory import DirectoryError, DirectoryUser, NewStaffMember, StaffAction


def directory_user(
    user_id: str,
    *values: str,
    username: str = "",
    enabled: bool = True,
    confirmed: bool = False,
) -> DirectoryUser:
    """A person of the provider with the address ``<id>@x.test`` and ``values`` as rights.

    The user name is that address unless ``username`` is given, as for an account of before
    ADR 0106.
    """
    address = f"{user_id}@x.test"
    return DirectoryUser(
        user_id, username or address, address, "A", "B", enabled, frozenset(values), confirmed
    )


class FakeStaffDirectory:
    """StaffDirectory fake: people in memory, every mail recorded, ``fail`` to break it."""

    def __init__(self, users: Collection[DirectoryUser] = ()) -> None:
        self.users: dict[str, DirectoryUser] = {u.id: u for u in users}
        self.mails: list[tuple[str, frozenset[StaffAction], int]] = []
        self.fail: str | None = None
        self.mail_fails = False
        self._next = 1

    def _check(self) -> None:
        if self.fail:
            raise DirectoryError(self.fail)

    async def reachable(self) -> bool:
        return self.fail is None

    async def list_users(self) -> list[DirectoryUser]:
        self._check()
        return list(self.users.values())

    async def get_user(self, user_id: str) -> DirectoryUser | None:
        self._check()
        return self.users.get(user_id)

    async def user_name_taken(self, username: str) -> bool:
        self._check()
        return any(u.username == username for u in self.users.values())

    async def address_taken(self, address: str) -> bool:
        self._check()
        return any(u.email.casefold() == address.casefold() for u in self.users.values())

    async def create_user(self, new: NewStaffMember, values: Collection[str]) -> DirectoryUser:
        self._check()
        username = new.username or new.email
        if any(u.email == new.email or u.username == username for u in self.users.values()):
            raise DirectoryError("conflict")
        user = DirectoryUser(
            f"kc-{self._next}",
            username,
            new.email,
            new.first_name,
            new.last_name,
            entitlements=frozenset(values),
        )
        self._next += 1
        self.users[user.id] = user
        return user

    async def set_entitlements(self, user_id: str, values: Collection[str]) -> None:
        self._check()
        user = self.users.get(user_id)
        if user is None:
            raise DirectoryError("not_found")
        self.users[user_id] = replace(user, entitlements=frozenset(values))

    async def set_enabled(self, user_id: str, enabled: bool) -> None:
        self._check()
        user = self.users.get(user_id)
        if user is None:
            raise DirectoryError("not_found")
        self.users[user_id] = replace(user, enabled=enabled)

    async def set_email(self, user_id: str, email: str) -> None:
        self._check()
        user = self.users.get(user_id)
        if user is None:
            raise DirectoryError("not_found")
        if any(u.email.lower() == email.lower() for u in self.users.values() if u.id != user_id):
            raise DirectoryError("conflict")
        self.users[user_id] = replace(user, email=email, email_verified=False)

    async def send_actions_email(
        self, user_id: str, actions: Collection[StaffAction], lifespan_seconds: int
    ) -> None:
        self._check()
        if self.mail_fails:
            raise DirectoryError("mail")
        if user_id not in self.users:
            raise DirectoryError("not_found")
        self.mails.append((user_id, frozenset(actions), lifespan_seconds))
