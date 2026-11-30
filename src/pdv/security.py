from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdv.config import settings
from pdv.models import AuthSession, LoginAttempt, Role, User, utcnow

password_hasher = PasswordHasher()

ALL_PERMISSIONS = frozenset(
    {
        "users:manage",
        "roles:manage",
        "products:read",
        "products:create",
        "products:update",
        "tables:view",
        "tables:manage",
        "tables:open",
        "tables:assign",
        "tables:transfer",
        "tables:close",
        "orders:create",
        "orders:view",
        "orders:cancel",
        "orders:deliver",
        "kitchen:view",
        "kitchen:update",
        "printers:configure",
        "printers:view",
        "printers:retry",
        "printers:reprint",
        "reports:view",
        "system:diagnose",
    }
)

WAITER_PERMISSIONS = [
    "products:read",
    "tables:view",
    "tables:open",
    "tables:assign",
    "tables:transfer",
    "tables:close",
    "orders:create",
    "orders:view",
    "orders:deliver",
]


ROLE_PRESETS: dict[str, tuple[str, list[str]]] = {
    "admin": ("Administrador", sorted(ALL_PERMISSIONS)),
    "manager": (
        "Gerente",
        [
            "products:read",
            "products:create",
            "products:update",
            "tables:view",
            "tables:manage",
            "tables:open",
            "tables:assign",
            "tables:transfer",
            "tables:close",
            "orders:view",
            "orders:deliver",
            "kitchen:view",
            "kitchen:update",
            "printers:configure",
            "printers:view",
            "printers:retry",
            "printers:reprint",
            "reports:view",
        ],
    ),
    "waiter": ("Garçom", WAITER_PERMISSIONS),
    "waiter_leader": (
        "Garçom Líder",
        sorted([*WAITER_PERMISSIONS, "orders:cancel"]),
    ),
    "kitchen": ("Cozinha", ["products:read", "kitchen:view", "kitchen:update"]),
}


def hash_token(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


@dataclass(frozen=True)
class Principal:
    user_id: str
    restaurant_id: str
    username: str
    display_name: str
    role_id: str
    role_code: str
    permissions: frozenset[str]
    station_id: str | None
    session_id: str
    csrf_hash: str

    def has(self, permission: str) -> bool:
        return permission in self.permissions


def create_session(db: Session, user: User) -> tuple[AuthSession, str, str]:
    now = utcnow()
    token = secrets.token_urlsafe(48)
    csrf = secrets.token_urlsafe(32)
    session = AuthSession(
        user_id=user.id,
        token_hash=hash_token(token),
        csrf_hash=hash_token(csrf),
        expires_at=now + timedelta(hours=settings.session_absolute_hours),
        last_seen_at=now,
        credential_version=user.credential_version,
    )
    db.add(session)
    return session, token, csrf


def authenticate(db: Session, raw_token: str | None) -> Principal | None:
    if not raw_token:
        return None
    auth = db.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(raw_token)))
    now = datetime.now(UTC)
    expires_at = normalize_utc(auth.expires_at) if auth else None
    last_seen_at = normalize_utc(auth.last_seen_at) if auth else None
    if (
        auth is None
        or auth.revoked_at is not None
        or expires_at is None
        or last_seen_at is None
        or expires_at <= now
        or last_seen_at <= now - timedelta(hours=settings.session_idle_hours)
    ):
        return None
    user = db.get(User, auth.user_id)
    if user is None or not user.active or user.credential_version != auth.credential_version:
        return None
    role = db.get(Role, user.role_id)
    if role is None or not role.active:
        return None
    auth.last_seen_at = now
    db.commit()
    return Principal(
        user_id=user.id,
        restaurant_id=user.restaurant_id,
        username=user.username,
        display_name=user.display_name,
        role_id=role.id,
        role_code=role.code,
        permissions=frozenset(role.permissions),
        station_id=role.station_id,
        session_id=auth.id,
        csrf_hash=auth.csrf_hash,
    )


def valid_csrf(principal: Principal, provided_token: str | None) -> bool:
    if provided_token is None:
        return False
    return hmac.compare_digest(principal.csrf_hash, hash_token(provided_token))


def revoke_user_sessions(db: Session, user_id: str) -> None:
    now = utcnow()
    for session in db.scalars(
        select(AuthSession).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
    ):
        session.revoked_at = now


def login_rate_key(username: str, client_host: str) -> str:
    return hash_token(f"{username.casefold()}:{client_host}")


def login_allowed(db: Session, key_hash: str) -> bool:
    attempt = db.scalar(select(LoginAttempt).where(LoginAttempt.key_hash == key_hash))
    if attempt is None or attempt.locked_until is None:
        return True
    return normalize_utc(attempt.locked_until) <= datetime.now(UTC)


def record_login_failure(db: Session, key_hash: str) -> None:
    attempt = db.scalar(select(LoginAttempt).where(LoginAttempt.key_hash == key_hash))
    if attempt is None:
        attempt = LoginAttempt(key_hash=key_hash, failures=0)
        db.add(attempt)
    attempt.failures += 1
    if attempt.failures >= 5:
        attempt.locked_until = utcnow() + timedelta(minutes=15)


def reset_login_failures(db: Session, key_hash: str) -> None:
    attempt = db.scalar(select(LoginAttempt).where(LoginAttempt.key_hash == key_hash))
    if attempt is not None:
        attempt.failures = 0
        attempt.locked_until = None
