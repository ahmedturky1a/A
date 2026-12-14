from __future__ import annotations

from datetime import timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import utcnow
from app.core.errors import AppError, Conflict, Unauthorized
from app.core.security import (create_access_token, hash_password, hash_token, new_opaque_token,
                               verify_password)
from app.modules.authentication.models import OneTimeToken, UserSession
from app.modules.authentication.schemas import GuestUpgradeIn, RegisterIn, TokenOut
from app.modules.notifications.service import queue_email
from app.modules.organizations.service import create_org
from app.modules.users.models import User


def _aware(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def issue_one_time_token(db: Session, user: User, purpose: str, hours: int) -> str:
    raw = new_opaque_token()
    db.add(OneTimeToken(user_id=user.id, purpose=purpose, token_hash=hash_token(raw),
                        expires_at=utcnow() + timedelta(hours=hours)))
    return raw


def consume_one_time_token(db: Session, raw: str, purpose: str) -> User:
    tok = db.scalar(select(OneTimeToken).where(OneTimeToken.token_hash == hash_token(raw),
                                               OneTimeToken.purpose == purpose))
    if not tok or tok.used_at is not None or _aware(tok.expires_at) < utcnow():
        raise AppError("This link is invalid or has expired", code="invalid_token")
    tok.used_at = utcnow()
    return db.get(User, tok.user_id)


def register(db: Session, body: RegisterIn) -> User:
    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise Conflict("An account with this email already exists", code="email_taken")
    user = User(email=email, password_hash=hash_password(body.password), full_name=body.full_name,
                locale=body.locale)
    db.add(user)
    db.flush()
    create_org(db, name=body.org_name or (body.full_name or email.split("@")[0]), kind=body.org_kind,
               owner_id=user.id)
    raw = issue_one_time_token(db, user, "verify_email", hours=48)
    url = f"{get_settings().public_base_url}/verify-email?token={raw}"
    queue_email(db, to=email, subject="Confirm your email", body=f"Confirm your Claude Creative Studio email: {url}")
    return user


GUEST_EMAIL_DOMAIN = "guest.ccs.local"


def create_guest(db: Session, locale: str = "ar") -> User:
    """A ready-to-use account with no email or password, for "continue without an account"."""
    tag = new_opaque_token()[:16].lower()
    user = User(email=f"guest-{tag}@{GUEST_EMAIL_DOMAIN}", password_hash=hash_password(new_opaque_token()),
                full_name="", locale=locale, is_guest=True)
    db.add(user)
    db.flush()
    create_org(db, name="ضيف" if locale == "ar" else "Guest", kind="individual", owner_id=user.id)
    return user


def upgrade_guest(db: Session, user: User, body: GuestUpgradeIn) -> User:
    if not user.is_guest:
        raise Conflict("This account already has an email and password", code="not_guest")
    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email, User.id != user.id)):
        raise Conflict("An account with this email already exists", code="email_taken")
    user.email = email
    user.password_hash = hash_password(body.password)
    if body.full_name:
        user.full_name = body.full_name
    user.is_guest = False
    user.email_verified = False
    raw = issue_one_time_token(db, user, "verify_email", hours=48)
    url = f"{get_settings().public_base_url}/verify-email?token={raw}"
    queue_email(db, to=email, subject="Confirm your email", body=f"Confirm your Claude Creative Studio email: {url}")
    return user


def start_session(db: Session, user: User, user_agent: str, ip: str) -> TokenOut:
    s = get_settings()
    raw = new_opaque_token()
    sess = UserSession(user_id=user.id, refresh_hash=hash_token(raw), user_agent=user_agent[:300], ip=ip,
                       expires_at=utcnow() + timedelta(days=s.refresh_token_days))
    db.add(sess)
    db.flush()
    return TokenOut(access_token=create_access_token(user.id, sess.id), refresh_token=f"{sess.id}.{raw}",
                    expires_in=s.access_token_minutes * 60, session_id=sess.id)


def login(db: Session, email: str, password: str, user_agent: str, ip: str) -> TokenOut:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if not user or not verify_password(password, user.password_hash):
        raise Unauthorized("Email or password is incorrect", code="invalid_credentials")
    if not user.is_active:
        raise Unauthorized("Account disabled")
    return start_session(db, user, user_agent, ip)


def refresh(db: Session, token: str) -> TokenOut:
    s = get_settings()
    sid, _, raw = token.partition(".")
    sess = db.get(UserSession, sid)
    if not sess or sess.revoked_at is not None or _aware(sess.expires_at) < utcnow():
        raise Unauthorized("Session has ended", code="session_revoked")
    if sess.refresh_hash != hash_token(raw):
        # A rotated token was replayed: treat as theft and end the session.
        sess.revoked_at = utcnow()
        db.commit()
        raise Unauthorized("Refresh token reuse detected; session ended", code="refresh_reuse")
    new_raw = new_opaque_token()
    sess.refresh_hash = hash_token(new_raw)
    sess.last_used_at = utcnow()
    return TokenOut(access_token=create_access_token(sess.user_id, sess.id), refresh_token=f"{sess.id}.{new_raw}",
                    expires_in=s.access_token_minutes * 60, session_id=sess.id)


def revoke_all_sessions(db: Session, user_id: str) -> None:
    db.execute(update(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
               .values(revoked_at=utcnow()))
