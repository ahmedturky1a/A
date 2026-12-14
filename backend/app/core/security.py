"""Password hashing, JWT access tokens, opaque token hashing and HMAC-signed URLs."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import timedelta

import bcrypt
import jwt

from app.core.config import get_settings
from app.core.db import utcnow
from app.core.errors import Unauthorized


def hash_password(password: str) -> str:
    # bcrypt only reads 72 bytes; pre-hash so long passphrases keep full entropy.
    digest = hashlib.sha256(password.encode()).hexdigest().encode()
    return bcrypt.hashpw(digest, bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str) -> bool:
    digest = hashlib.sha256(password.encode()).hexdigest().encode()
    try:
        return bcrypt.checkpw(digest, hashed.encode())
    except ValueError:
        return False


def create_access_token(user_id: str, session_id: str) -> str:
    s = get_settings()
    now = utcnow()
    payload = {"sub": user_id, "sid": session_id, "type": "access",
               "iat": int(now.timestamp()), "exp": int((now + timedelta(minutes=s.access_token_minutes)).timestamp())}
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    try:
        payload = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    except jwt.ExpiredSignatureError as e:
        raise Unauthorized("Access token expired", code="token_expired") from e
    except jwt.PyJWTError as e:
        raise Unauthorized("Invalid access token", code="invalid_token") from e
    if payload.get("type") != "access":
        raise Unauthorized("Invalid token type", code="invalid_token")
    return payload


def new_opaque_token() -> str:
    return secrets.token_urlsafe(40)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def sign(value: str, expires_in: int | None = None) -> tuple[str, int]:
    """Return (signature, expires_unix) for a value, e.g. a storage key + purpose."""
    exp = int(time.time()) + (expires_in or get_settings().signed_url_seconds)
    msg = f"{value}|{exp}".encode()
    sig = hmac.new(get_settings().jwt_secret.encode(), msg, hashlib.sha256).hexdigest()
    return sig, exp


def verify_signature(value: str, sig: str, exp: int) -> bool:
    if exp < int(time.time()):
        return False
    msg = f"{value}|{exp}".encode()
    good = hmac.new(get_settings().jwt_secret.encode(), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, sig)
