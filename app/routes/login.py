"""Signing in and out, and your own account: password and Discogs token."""
import re

from fastapi import APIRouter, Request

from app import auth, discogs, vault
from app.auth import Adult, User
from app.db import DB
from app.facts import LookupFailed
from app.pages import Form, go, render

router = APIRouter()


def safe_next(path):
    """Only ever send people back to a page on this site."""
    ok = path.startswith("/") and not path.startswith("//") and "\\" not in path and path.isprintable()
    return path if ok else "/"


@router.get("/login")
def login_page(request: Request, db: DB, next: str = "/"):
    if not db.execute("SELECT 1 FROM users").fetchone():
        return go("/setup")
    return render(request, "login.html", next=safe_next(next))


@router.post("/login")
def login(request: Request, db: DB, form: Form):
    username, next = str(form.get("username", "")).strip(), safe_next(str(form.get("next", "/")))
    user, error = auth.check_login(db, username, str(form.get("password", ""))[:200])
    if error:
        return render(request, "login.html", status=401, next=next, username=username, error=error)
    response = go(next)
    auth.start_session(db, response, user["id"])
    return response


@router.post("/logout")
def logout(request: Request, db: DB):
    response = go("/login")
    auth.end_session(db, request, response)
    return response


def account_page(request, db, user, **values):
    linked = db.execute("SELECT username FROM discogs_accounts WHERE user_id = ?", (user["id"],)).fetchone()
    return render(request, "account.html", db, user, linked=linked and linked["username"], tokens_on=vault.ready(), **values)


@router.get("/account")
def account(request: Request, db: DB, user: User):
    return account_page(request, db, user)


@router.post("/account/discogs")
def save_discogs_token(request: Request, db: DB, user: Adult, form: Form):
    """Checks the token with Discogs, then saves it encrypted. It's never shown again."""
    token = str(form.get("token", "")).strip()
    if not vault.ready():
        return account_page(request, db, user, status=422, error="Want lists are off. The server's TOKEN_KEY needs 32 or more characters.")
    if not re.fullmatch(r"[A-Za-z0-9]{20,200}", token):
        return account_page(request, db, user, status=422, error="That doesn't look like a Discogs token. Copy the whole thing and try again.")
    try:
        username = discogs.whose(token)
    except LookupFailed as error:
        return account_page(request, db, user, status=422, error=f"Not saved. {error}")
    db.execute("INSERT OR REPLACE INTO discogs_accounts (user_id, username, token) VALUES (?, ?, ?)",
               (user["id"], username, vault.lock(token)))
    return account_page(request, db, user, saved=f"Connected to {username} on Discogs.")


@router.post("/account/discogs/remove")
def remove_discogs_token(request: Request, db: DB, user: Adult):
    db.execute("DELETE FROM discogs_accounts WHERE user_id = ?", (user["id"],))
    return account_page(request, db, user, saved="Your Discogs token has been removed.")


@router.post("/account")
def change_password(request: Request, db: DB, user: User, form: Form):
    new = str(form.get("new", ""))
    error = auth.password_problem(new)
    if not auth.password_matches(user["password_hash"], str(form.get("current", ""))[:200]):
        error = "Your current password isn't right."
    elif new != form.get("again"):
        error = "The two new passwords don't match."
    if error:
        return account_page(request, db, user, status=422, error=error)
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (auth.hash_password(new), user["id"]))
    db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))   # signs out other devices
    response = account_page(request, db, user, saved=True)
    auth.start_session(db, response, user["id"])
    return response
