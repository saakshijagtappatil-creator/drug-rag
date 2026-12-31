"""Users, passwords and logins.

Passwords and login tokens are stored only as hashes, so a copy of the database logs nobody in.
"""

import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import Engine, delete, func, insert, select
from sqlalchemy.dialects.postgresql import insert as upsert

from app.access.roles import Role
from app.db.models import LoginSession, UserAccount

SESSION_LENGTH = timedelta(hours=12)
MIN_PASSWORD, MAX_PASSWORD = 12, 200
EMPLOYEE_ID = re.compile(r"EMP-\d{4}")
MAX_FAILURES, FAILURE_SECONDS = 5, 15 * 60

# 64 MB and two rounds for each guess, one of the settings that OWASP recommends.
_SCRYPT = {"n": 2**16, "r": 8, "p": 2, "maxmem": 2**27}


@dataclass(frozen=True)
class User:
    id: UUID
    name: str
    role: Role
    # Set by a login, to notice a password that changes at the same moment.
    password_hash: str = field(default="", repr=False, compare=False)


class TooManyTries(Exception):
    pass


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT).hex()}"


def password_fits(password: str, stored: str) -> bool:
    salt, _, expected = stored.partition(":")
    found = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    return hmac.compare_digest(found, bytes.fromhex(expected))


# For names that don't exist, so they take as long to refuse as a wrong password.
_NOBODY = hash_password(secrets.token_hex())


def save_user(
    engine: Engine, name: str, role: Role, password: str, employee_id: str | None = None
) -> User:
    """Adds a user, or changes one with the same name and ends their logins."""
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError(f"A password needs {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
    employee_id = _plain_id(employee_id)
    if (role is Role.PHARMACIST) != (employee_id is not None):
        raise ValueError("A pharmacist needs an employee ID, and nobody else has one.")
    if employee_id and not EMPLOYEE_ID.fullmatch(employee_id):
        raise ValueError("An employee ID looks like EMP-1001.")
    values = {
        "password_hash": hash_password(password),
        "role": role.value,
        "employee_id": employee_id,
    }
    with engine.begin() as connection:
        user_id = connection.scalar(
            upsert(UserAccount)
            .values(id=uuid4(), name=_plain_name(name), **values)
            .on_conflict_do_update(index_elements=["name"], set_=values)
            .returning(UserAccount.id)
        )
        assert user_id  # noqa: S101
        connection.execute(delete(LoginSession).where(LoginSession.user_id == user_id))
    return User(user_id, _plain_name(name), role)


class Logins:
    """Checks login details, one at a time, and slows down guessing."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = defaultdict(list)

    def check(self, name: str, password: str, employee_id: str | None) -> User | None:
        """None when anything is wrong. It never says which part."""
        name = _plain_name(name)
        with self._lock:
            self._forget_old_failures()
            if len(self._failures.get(name, ())) >= MAX_FAILURES:
                raise TooManyTries
            with self._engine.connect() as connection:
                row = connection.execute(
                    select(
                        UserAccount.id,
                        UserAccount.name,
                        UserAccount.role,
                        UserAccount.password_hash,
                        UserAccount.employee_id,
                    ).where(UserAccount.name == name)
                ).one_or_none()
            # Every part is checked, whatever the others say, so the time gives nothing away.
            fits = password_fits(
                password[: MAX_PASSWORD + 1], row.password_hash if row else _NOBODY
            )
            same_id = hmac.compare_digest(
                (_plain_id(employee_id) or "").encode(),
                ((row.employee_id if row else None) or "").encode(),
            )
            if row and fits and same_id:
                self._failures.pop(name, None)
                return User(row.id, row.name, Role(row.role), row.password_hash)
            self._failures[name].append(time.monotonic())
            return None

    def _forget_old_failures(self) -> None:
        since = time.monotonic() - FAILURE_SECONDS
        for name, times in list(self._failures.items()):
            if times[-1] < since:
                del self._failures[name]
            else:
                self._failures[name] = [moment for moment in times if moment >= since]


def start_session(engine: Engine, user: User) -> str | None:
    """Returns the token. Only its hash is stored, so it can't be shown again.

    None when the password changed since it was checked.
    """
    token = secrets.token_urlsafe(32)
    with engine.begin() as connection:
        connection.execute(delete(LoginSession).where(LoginSession.expires_at < func.now()))
        # Locked, so a new password waits and then ends this login too.
        if not connection.scalar(
            select(UserAccount.id)
            .where(UserAccount.id == user.id, UserAccount.password_hash == user.password_hash)
            .with_for_update()
        ):
            return None
        connection.execute(
            insert(LoginSession).values(
                token_hash=_token_hash(token),
                user_id=user.id,
                expires_at=func.now() + SESSION_LENGTH,
            )
        )
    return token


def user_of(engine: Engine, token: str) -> User | None:
    """The role is read from the database each time, never from the token or the request."""
    with engine.connect() as connection:
        row = connection.execute(
            select(UserAccount.id, UserAccount.name, UserAccount.role)
            .join(LoginSession, LoginSession.user_id == UserAccount.id)
            .where(
                LoginSession.token_hash == _token_hash(token),
                LoginSession.expires_at > func.now(),
            )
        ).one_or_none()
    return User(row.id, row.name, Role(row.role)) if row else None


def end_session(engine: Engine, token: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            delete(LoginSession).where(LoginSession.token_hash == _token_hash(token))
        )


def _token_hash(token: str) -> str:
    # A token is long and random, so a fast hash is enough.
    return hashlib.sha256(token.encode()).hexdigest()


def _plain_name(name: str) -> str:
    return name.strip().casefold()


def _plain_id(employee_id: str | None) -> str | None:
    return (employee_id or "").strip().upper() or None
