from __future__ import annotations

import re


def _db():
    from app.core.db import SessionLocal
    return SessionLocal()


def test_register_login_refresh_logout(client):
    r = client.post("/api/v1/auth/register", json={"email": "A@Example.com", "password": "Str0ng-pass!", "full_name": "A"})
    assert r.status_code == 201
    t = r.json()
    h = {"Authorization": f"Bearer {t['access_token']}"}
    me = client.get("/api/v1/users/me", headers=h)
    assert me.status_code == 200 and me.json()["email"] == "a@example.com"

    # duplicate email, wrong password, weak password
    assert client.post("/api/v1/auth/register", json={"email": "a@example.com", "password": "Str0ng-pass!"}).status_code == 409
    bad = client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "nope-nope-1"})
    assert bad.status_code == 401
    err = bad.json()["error"]
    assert err["code"] and err["request_id"]
    assert client.post("/api/v1/auth/register", json={"email": "b@example.com", "password": "short"}).status_code == 422

    # refresh rotates: the old refresh token stops working
    r2 = client.post("/api/v1/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r2.status_code == 200
    replay = client.post("/api/v1/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert replay.status_code == 401 and replay.json()["error"]["code"] == "refresh_reuse"
    # replaying a rotated token is treated as theft: that whole session ends
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": r2.json()["refresh_token"]}).status_code == 401
    r2 = client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "Str0ng-pass!"})

    # a second device, listed in sessions, then signed out remotely
    t2 = client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "Str0ng-pass!"}).json()
    h2 = {"Authorization": f"Bearer {t2['access_token']}"}
    sess = client.get("/api/v1/auth/sessions", headers=h2).json()
    assert len(sess) == 2 and sum(s["current"] for s in sess) == 1
    other = next(s for s in sess if not s["current"])
    assert client.delete(f"/api/v1/auth/sessions/{other['id']}", headers=h2).status_code == 204
    h1 = {"Authorization": f"Bearer {r2.json()['access_token']}"}
    assert client.get("/api/v1/users/me", headers=h1).status_code == 401   # revoked session's token is dead

    assert client.post("/api/v1/auth/logout", headers=h2).status_code == 204
    assert client.get("/api/v1/users/me", headers=h2).status_code == 401


def test_verify_email_and_reset_password(client):
    t = client.post("/api/v1/auth/register", json={"email": "c@example.com", "password": "Str0ng-pass!"}).json()
    h = {"Authorization": f"Bearer {t['access_token']}"}
    from app.modules.notifications.models import OutboundEmail
    db = _db()
    mail = db.query(OutboundEmail).filter_by(to="c@example.com").order_by(OutboundEmail.created_at.desc()).first()
    token = re.search(r"token=([\w\-]+)", mail.body).group(1)
    assert client.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 204
    assert client.get("/api/v1/users/me", headers=h).json()["email_verified"] is True
    assert client.post("/api/v1/auth/verify-email", json={"token": token}).status_code in (400, 401, 404)  # single use

    # unknown email gets the same answer, so accounts can't be discovered
    assert client.post("/api/v1/auth/forgot-password", json={"email": "nobody@example.com"}).status_code == 202
    assert client.post("/api/v1/auth/forgot-password", json={"email": "c@example.com"}).status_code == 202
    db.expire_all()
    mail = db.query(OutboundEmail).filter_by(to="c@example.com", subject="Reset your password").first()
    token = re.search(r"token=([\w\-]+)", mail.body).group(1)
    assert client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": "N3w-strong-pass"}).status_code == 204
    assert client.get("/api/v1/users/me", headers=h).status_code == 401   # every session signed out
    assert client.post("/api/v1/auth/login", json={"email": "c@example.com", "password": "N3w-strong-pass"}).status_code == 200
    db.close()
