"""Staff accounts, for admins (plan S13.4, requirements §2).

Every change is audited with the admin who made it (T12). The last active admin can never
be demoted or deactivated, so the dashboard cannot lock itself out.
"""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.dashboard.auth import ROLES, Admin, Staff, end_sessions, hash_password, normalize_email
from app.dashboard.templating import templates
from app.db.models.system import AuditLog
from app.db.models.users import User
from app.db.session import transaction

MIN_PASSWORD = 12
MAX_PASSWORD = 1024
MAX_NAME = 100

router = APIRouter()


class AccountError(ValueError):
    """Shown to the admin as is."""


def check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"Passwords need at least {MIN_PASSWORD} characters.")
    if len(password) > MAX_PASSWORD:
        raise AccountError(f"Passwords can have at most {MAX_PASSWORD} characters.")


def create_user(session: Session, email: str, name: str, role: str, password: str,
                actor_id: int | None) -> User:  # fmt: skip
    email, name = normalize_email(email), name.strip()
    local, _, domain = email.partition("@")
    if not local or "." not in domain or len(email) > 254:
        raise AccountError("Enter a valid email address.")
    if not name or len(name) > MAX_NAME:
        raise AccountError(f"Enter a name of at most {MAX_NAME} characters.")
    if role not in ROLES:
        raise AccountError("Choose a role.")
    check_password(password)
    if session.scalar(select(User.id).where(User.email == email)) is not None:
        raise AccountError("That email already has an account.")
    user = User(email=email, name=name, role=role, password_hash=hash_password(password))
    session.add(user)
    try:
        session.flush()
    except IntegrityError as exc:  # added at the same moment by another request
        raise AccountError("That email already has an account.") from exc
    _audit(session, actor_id, "user_create", user.id, {"role": role})
    return user


def change_user(session: Session, user_id: int, action: str, actor_id: int,
                role: str = "", password: str = "") -> None:  # fmt: skip
    """role, deactivate, activate, or password. Raises AccountError."""
    # Lock order: the active admins by id, then the account. Two admins changing each
    # other at once then wait in turn instead of deadlocking.
    admins = session.scalars(
        select(User.id)
        .where(User.role == "admin", User.active.is_(True))
        .order_by(User.id)
        .with_for_update()
    ).all()
    user = session.get(User, user_id, with_for_update=True)
    if user is None:
        raise AccountError("No such account.")
    if action == "role":
        if role not in ROLES:
            raise AccountError("Choose a role.")
        if role != "admin":
            _keep_an_admin(user, admins)
        user.role = role
        details = {"role": role}
    elif action == "deactivate":
        _keep_an_admin(user, admins)
        user.active = False
        end_sessions(session, user.id)
        details = {}
    elif action == "activate":
        user.active = True
        details = {}
    elif action == "password":
        check_password(password)
        user.password_hash = hash_password(password)
        end_sessions(session, user.id)
        details = {}  # never the password
    else:
        raise AccountError("Unknown action.")
    _audit(session, actor_id, f"user_{action}", user.id, details)


def _keep_an_admin(user: User, admins: list[int]) -> None:
    if user.role != "admin" or not user.active:
        return
    if len(admins) <= 1:
        raise AccountError("Keep at least one active administrator.")


def _audit(session: Session, actor_id: int | None, action: str, user_id: int, details) -> None:
    session.add(
        AuditLog(
            actor_id=actor_id, action=action, target_type="user", target_id=str(user_id),
            details=details,
        )
    )  # fmt: skip


def _page(request: Request, staff: Staff, error: str | None = None, status: int = 200):
    with transaction() as session:
        users = session.scalars(select(User).order_by(func.lower(User.name), User.id)).all()
        rows = [(u.id, u.email, u.name, u.role, u.active, u.last_login_at) for u in users]
    return templates.TemplateResponse(
        request,
        "users.html",
        {"staff": staff, "users": rows, "roles": ROLES, "error": error, "min": MIN_PASSWORD},
        status_code=status,
    )


@router.get("/users", response_class=HTMLResponse)
def users_page(request: Request, staff: Admin):
    return _page(request, staff)


@router.post("/users")
def add_user(
    request: Request,
    staff: Admin,
    email: Annotated[str, Form()] = "",
    name: Annotated[str, Form()] = "",
    role: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
):
    try:
        with transaction() as session:
            create_user(session, email, name, role, password, staff.id)
    except AccountError as exc:
        return _page(request, staff, str(exc), 400)
    return RedirectResponse("/users", status_code=303)


@router.post("/users/{user_id}")
def edit_user(
    request: Request,
    user_id: int,
    staff: Admin,
    action: Annotated[str, Form()] = "",
    role: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
):
    try:
        with transaction() as session:
            change_user(session, user_id, action, staff.id, role, password)
    except AccountError as exc:
        return _page(request, staff, str(exc), 400)
    return RedirectResponse("/users", status_code=303)
