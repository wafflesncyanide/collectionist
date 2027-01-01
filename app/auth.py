"""Passwords, sign-in cookies and "who is this?"."""
import hashlib
import secrets
import sqlite3
import threading
import time
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request

from app import config
from app.db import DB

COOKIE = "session"
MIN_PASSWORD = 10
MAX_FAILURES, FAILURE_WINDOW = 10, 15 * 60

hasher = PasswordHasher()
_few = threading.Semaphore(2)   # each check uses 64 MB, so a flood of sign-ins can't be allowed to run at once
_unknown_user_hash = hasher.hash(secrets.token_hex())
_failures: dict[str, list[float]] = {}   # username: times of recent wrong passwords


class NotSignedIn(Exception):
    pass


def password_problem(password):
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if len(password) > 200:
        return "Use 200 characters or fewer."
    return None


def password_matches(password_hash, password):
    try:
        with _few:
            return hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def hash_password(password):
    with _few:
        return hasher.hash(password)


def check_login(db, username, password):
    """Returns (user, error message)."""
    key, now = username.casefold()[:100], time.monotonic()
    for name in list(_failures):
        _failures[name] = [t for t in _failures[name] if now - t < FAILURE_WINDOW]
        if not _failures[name]:
            del _failures[name]
    if len(_failures.get(key, [])) >= MAX_FAILURES:
        return None, "Too many wrong passwords. Try again in 15 minutes."

    user = db.execute("SELECT * FROM users WHERE username = ? AND active", (username,)).fetchone()
    # Check a password even for unknown names, so timing doesn't reveal which names exist.
    if password_matches(user["password_hash"] if user else _unknown_user_hash, password) and user:
        _failures.pop(key, None)
        return user, None
    _failures.setdefault(key, []).append(now)
    return None, "That username and password don't match."


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db, response, user_id):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires_at < datetime('now')")
    db.execute("INSERT INTO sessions VALUES (?, ?, datetime('now', ?))",
               (hash_token(token), user_id, f"+{config.SESSION_DAYS} days"))
    response.set_cookie(COOKIE, token, max_age=config.SESSION_DAYS * 86400,
                        httponly=True, secure=config.COOKIE_SECURE, samesite="lax")


def end_session(db, request, response):
    db.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(request.cookies.get(COOKIE, "")),))
    response.delete_cookie(COOKIE)


def sign_out_everywhere(db, user_id):
    """Every browser, and every connected computer."""
    db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM computers WHERE user_id = ?", (user_id,))


def owner(db):
    """The one person using the desktop app."""
    return db.execute("SELECT * FROM users WHERE role = 'admin' AND active ORDER BY id LIMIT 1").fetchone()


def current_user(request: Request, db: DB):
    if config.WINDOW_KEY:   # main.py has already checked that it's the app's own window asking
        return owner(db)
    user = db.execute(
        """SELECT users.* FROM sessions JOIN users ON users.id = sessions.user_id
           WHERE token_hash = ? AND expires_at > datetime('now') AND active""",
        (hash_token(request.cookies.get(COOKIE, "")),)).fetchone()
    if not user:
        raise NotSignedIn
    return user


def on_a_server():
    """For pages about accounts and other people, which the desktop app doesn't have."""
    if config.WINDOW_KEY:
        raise HTTPException(404)


def admin_user(user: Annotated[sqlite3.Row, Depends(current_user)]):
    if user["role"] != "admin":
        raise HTTPException(403, "Only an admin can do that.")
    return user


def adult_user(user: Annotated[sqlite3.Row, Depends(current_user)]):
    if user["role"] == "child":
        raise HTTPException(403, "This isn't part of a child's account.")
    return user


User = Annotated[sqlite3.Row, Depends(current_user)]
Adult = Annotated[sqlite3.Row, Depends(adult_user)]   # anyone but a child
Admin = Annotated[sqlite3.Row, Depends(admin_user)]
