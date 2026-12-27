"""Passwords (scrypt), signed tokens (JWT), and the 'who is calling?' dependency."""
import base64
import hashlib
import hmac
import os
import time
from collections import defaultdict, deque

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import config
from .db import get_db
from .models import User

COOKIE = "twiggy_session"


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


# Checked when the email is unknown, so both failures take the same time and
# an attacker cannot learn which emails have accounts.
_DUMMY_HASH = hash_password("not-a-real-password")


def check_password(password: str, stored: str | None) -> bool:
    salt, digest = (base64.b64decode(part) for part in (stored or _DUMMY_HASH).split("$"))
    actual = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return hmac.compare_digest(actual, digest) and stored is not None


def make_token(user: User) -> str:
    claims = {"sub": user.id, "ver": user.token_version, "exp": int(time.time()) + config.TOKEN_DAYS * 86400}
    return jwt.encode(claims, config.JWT_SECRET, algorithm="HS256")


def user_from_token(db: Session, token: str) -> User | None:
    try:
        claims = jwt.decode(token, config.JWT_SECRET, algorithms=["HS256"], options={"require": ["exp", "sub"]})
    except jwt.InvalidTokenError:
        return None
    user = db.get(User, claims["sub"])
    # Raising token_version ("log out everywhere") kills every older token.
    return user if user and user.token_version == claims.get("ver") else None


def request_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(COOKIE, "")


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = user_from_token(db, request_token(request))
    if not user:
        raise HTTPException(401, "Please log in.")
    return user


_attempts: dict[str, deque] = defaultdict(deque)


def limit_attempts(key: str, limit: int = 10, window: int = 300) -> None:
    """Simple in-memory limit to slow down password guessing."""
    now, attempts = time.time(), _attempts[key]
    while attempts and attempts[0] < now - window:
        attempts.popleft()
    if len(attempts) >= limit:
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")
    attempts.append(now)
