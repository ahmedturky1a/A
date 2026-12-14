from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db, utcnow
from app.core.errors import NotFound
from app.core.rate_limit import auth_rate_limit, client_ip
from app.core.security import hash_password
from app.modules.audit_logs.service import record
from app.modules.authentication import service
from app.modules.authentication.models import UserSession
from app.modules.authentication.schemas import (ForgotIn, GuestIn, GuestUpgradeIn, LoginIn, RefreshIn, RegisterIn, ResetIn, SessionOut,
                                                TokenIn, TokenOut)
from app.modules.notifications.service import queue_email
from app.modules.tenants.deps import get_current_user
from app.modules.users.models import User

router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post("/register", response_model=TokenOut, status_code=201, dependencies=[Depends(auth_rate_limit)])
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    user = service.register(db, body)
    tokens = service.start_session(db, user, request.headers.get("user-agent", ""), client_ip(request))
    record(db, None, "auth.register", "user", user.id, {}, request, user_id=user.id)
    db.commit()
    return tokens


@router.post("/guest", response_model=TokenOut, status_code=201, dependencies=[Depends(auth_rate_limit)])
def guest(request: Request, body: GuestIn | None = None, db: Session = Depends(get_db)):
    user = service.create_guest(db, (body or GuestIn()).locale)
    tokens = service.start_session(db, user, request.headers.get("user-agent", ""), client_ip(request))
    record(db, None, "auth.guest", "user", user.id, {}, request, user_id=user.id)
    db.commit()
    return tokens


@router.post("/guest/upgrade", status_code=204, dependencies=[Depends(auth_rate_limit)])
def guest_upgrade(body: GuestUpgradeIn, request: Request, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    user = db.merge(user)
    service.upgrade_guest(db, user, body)
    record(db, None, "auth.guest_upgrade", "user", user.id, {}, request, user_id=user.id)
    db.commit()


@router.post("/login", response_model=TokenOut, dependencies=[Depends(auth_rate_limit)])
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    tokens = service.login(db, body.email, body.password, request.headers.get("user-agent", ""), client_ip(request))
    db.commit()
    return tokens


@router.post("/refresh", response_model=TokenOut, dependencies=[Depends(auth_rate_limit)])
def refresh(body: RefreshIn, db: Session = Depends(get_db)):
    tokens = service.refresh(db, body.refresh_token)
    db.commit()
    return tokens


@router.post("/logout", status_code=204)
def logout(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    sess = db.get(UserSession, request.state.session_id)
    sess.revoked_at = utcnow()
    db.commit()


@router.post("/logout-all", status_code=204)
def logout_all(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    service.revoke_all_sessions(db, user.id)
    db.commit()


@router.get("/sessions", response_model=list[SessionOut])
def sessions(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
                      .order_by(UserSession.last_used_at.desc())).all()
    out = []
    for r in rows:
        o = SessionOut.model_validate(r)
        o.current = r.id == request.state.session_id
        out.append(o)
    return out


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_session(session_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    sess = db.get(UserSession, session_id)
    if not sess or sess.user_id != user.id:
        raise NotFound("Session not found")
    sess.revoked_at = utcnow()
    db.commit()


@router.post("/verify-email", status_code=204, dependencies=[Depends(auth_rate_limit)])
def verify_email(body: TokenIn, db: Session = Depends(get_db)):
    user = service.consume_one_time_token(db, body.token, "verify_email")
    user.email_verified = True
    db.commit()


@router.post("/resend-verification", status_code=204, dependencies=[Depends(auth_rate_limit)])
def resend_verification(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user.email_verified:
        raw = service.issue_one_time_token(db, user, "verify_email", hours=48)
        queue_email(db, to=user.email, subject="Confirm your email",
                    body=f"{get_settings().public_base_url}/verify-email?token={raw}")
        db.commit()


@router.post("/forgot-password", status_code=202, dependencies=[Depends(auth_rate_limit)])
def forgot_password(body: ForgotIn, db: Session = Depends(get_db)):
    # Always 202, so the endpoint can't be used to find out which emails have accounts.
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if user:
        raw = service.issue_one_time_token(db, user, "reset_password", hours=1)
        queue_email(db, to=user.email, subject="Reset your password",
                    body=f"{get_settings().public_base_url}/reset-password?token={raw}")
        db.commit()
    return {"status": "accepted"}


@router.post("/reset-password", status_code=204, dependencies=[Depends(auth_rate_limit)])
def reset_password(body: ResetIn, request: Request, db: Session = Depends(get_db)):
    user = service.consume_one_time_token(db, body.token, "reset_password")
    user.password_hash = hash_password(body.new_password)
    service.revoke_all_sessions(db, user.id)
    record(db, None, "auth.password_reset", "user", user.id, {}, request, user_id=user.id)
    db.commit()
