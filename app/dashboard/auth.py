"""Staff login, sessions, and role checks (design §16.1, requirements §2, §9).

The cookie holds 32 random bytes; the database keeps only their SHA-256. Sessions end after
12 idle hours or 7 days in total. Login failures are limited per email and per IP.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.orm import Session

from app.dashboard import csrf
from app.db.models.users import Session as StaffSession
from app.db.models.users import User, login_attempts
from app.db.session import transaction

COOKIE = "eta_session"
IDLE = timedelta(hours=12)
ABSOLUTE = timedelta(days=7)
WINDOW = timedelta(minutes=15)
MAX_EMAIL_FAILURES = 5
MAX_IP_FAILURES = 20
ROLES = ("admin", "rep")

HASHER = PasswordHasher()  # Argon2id with the library's current parameters
LOGIN_LOCK = 7303  # advisory lock namespace: one login at a time per email and per IP
SLIDE_MIN = timedelta(minutes=1)  # smaller expiry moves are not worth a write


@cache
def _dummy_hash() -> str:
    """Checked when the email is unknown, so a wrong email takes as long as a wrong
    password. Made on first use, not at import."""
    return HASHER.hash(secrets.token_urlsafe(16))


@dataclass(frozen=True)
class Staff:
    id: int
    email: str
    name: str
    role: str
    csrf_token: str


class NotLoggedIn(Exception):
    """No valid session: the app sends the browser to /login."""


class RateLimited(Exception):
    """Too many recent login failures for this email or IP."""


def hash_password(password: str) -> str:
    return HASHER.hash(password)


def password_matches(password_hash: str | None, password: str) -> bool:
    try:
        HASHER.verify(password_hash or _dummy_hash(), password)
    except (VerificationError, InvalidHashError):
        return False
    return password_hash is not None


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def normalize_email(email: str) -> str:
    return email.strip().lower()


def login(session: Session, email: str, password: str, ip: str) -> str | None:
    """A new session token, or None for a wrong email or password. Raises RateLimited."""
    email = normalize_email(email)
    keys = (f"email:{email}", f"ip:{ip}")
    for key in keys:
        # Held until commit, so parallel guesses are counted one after another (§16.1).
        session.execute(
            text("SELECT pg_advisory_xact_lock(:ns, hashtext(:key))"),
            {"ns": LOGIN_LOCK, "key": key},
        )
    if _failures(session, keys[0]) >= MAX_EMAIL_FAILURES:
        raise RateLimited
    if _failures(session, keys[1]) >= MAX_IP_FAILURES:
        raise RateLimited
    # Locked, so a password reset or deactivation running now is seen before deciding.
    user = session.scalars(select(User).where(User.email == email).with_for_update()).one_or_none()
    known = user is not None and user.active
    if not password_matches(user.password_hash if known else None, password):
        session.execute(insert(login_attempts), [{"key": key} for key in keys])
        return None
    if HASHER.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    now = session.scalar(select(func.now()))
    user.last_login_at = now
    token = secrets.token_urlsafe(32)
    session.add(
        StaffSession(
            token_hash=token_hash(token),
            user_id=user.id,
            csrf_token=secrets.token_urlsafe(32),
            expires_at=now + IDLE,
        )
    )
    return token


def current_staff(session: Session, token: str, slide: bool = True) -> Staff | None:
    """The signed-in staff member, sliding the idle expiry forward unless `slide` is False
    (a background poll must not keep an abandoned tab signed in). None if the session is
    unknown, expired, or belongs to a deactivated account."""
    row = session.execute(
        select(StaffSession, User)
        .join(User, User.id == StaffSession.user_id)
        .where(StaffSession.token_hash == token_hash(token))
    ).one_or_none()
    if row is None:
        return None
    staff_session, user = row
    now = session.scalar(select(func.now()))
    last = staff_session.created_at + ABSOLUTE
    if not user.active or staff_session.expires_at <= now or last <= now:
        session.delete(staff_session)
        return None
    if slide:
        slid = min(now + IDLE, last)
        if slid < staff_session.expires_at or slid - staff_session.expires_at >= SLIDE_MIN:
            staff_session.expires_at = slid
    return Staff(user.id, user.email, user.name, user.role, staff_session.csrf_token)


def logout(session: Session, token: str) -> None:
    session.execute(delete(StaffSession).where(StaffSession.token_hash == token_hash(token)))


def end_sessions(session: Session, user_id: int) -> None:
    """Sign a user out everywhere, after deactivation or a password reset."""
    session.execute(delete(StaffSession).where(StaffSession.user_id == user_id))


def _failures(session: Session, key: str) -> int:
    return session.scalar(
        select(func.count())
        .select_from(login_attempts)
        .where(login_attempts.c.key == key, login_attempts.c.at > func.now() - WINDOW)
    )


def _lookup(token: str, slide: bool = True) -> Staff | None:
    with transaction() as session:
        return current_staff(session, token, slide)


def require(role: str = "rep", slide: bool = True):
    """The one role check for every route except /login. Admins pass every check. Every
    request that changes something must also carry the session's CSRF token."""
    if role not in ROLES:
        raise ValueError(role)

    async def dependency(request: Request) -> Staff:
        token = request.cookies.get(COOKIE)
        staff = await run_in_threadpool(_lookup, token, slide) if token else None
        if staff is None:
            raise NotLoggedIn
        await csrf.check(request, staff.csrf_token)
        if role == "admin" and staff.role != "admin":
            raise HTTPException(403, "Administrators only.")
        return staff

    return dependency


# Route parameter types: `staff: Rep` for any signed-in staff, `staff: Admin` for admins.
Rep = Annotated[Staff, Depends(require("rep"))]
Admin = Annotated[Staff, Depends(require("admin"))]
# For the header's background poll: checks the session without extending it.
Watch = Annotated[Staff, Depends(require("rep", slide=False))]
