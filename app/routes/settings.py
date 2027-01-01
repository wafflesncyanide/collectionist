"""The first visit, which makes the first admin, and the settings page for admins."""
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request

from app import auth, config, discogs, library, settings, vault
from app.auth import Admin, User
from app.db import DB
from app.facts import LookupFailed
from app.pages import Form, go, render
from app.routes.users import create

router = APIRouter()


def nobody(db):
    return not db.execute("SELECT 1 FROM users").fetchone()


@router.get("/setup", dependencies=[Depends(auth.on_a_server)])
def setup(request: Request, db: DB):
    return render(request, "setup.html", typed={}) if nobody(db) else go("/login")


@router.post("/setup", dependencies=[Depends(auth.on_a_server)])
def make_first_admin(request: Request, db: DB, form: Form):
    db.execute("BEGIN IMMEDIATE")   # so two people can't both be first
    if not nobody(db):
        raise HTTPException(403, "This has already been set up. Sign in, or ask an admin for an account.")
    username, name, password = str(form.get("username", "")).strip(), str(form.get("display_name", "")).strip(), str(form.get("password", ""))
    error = "The two passwords don't match." if password != form.get("again") else create(db, username, name, password, "admin")
    if error:
        return render(request, "setup.html", status=422, typed=form, error=error)
    settings.set_backups(db, settings.BACKUP_HOUR, settings.BACKUP_KEEP)
    response = go("/settings?new=1")
    auth.start_session(db, response, db.execute("SELECT id FROM users").fetchone()["id"])
    return response


def page(request, db, user, **values):
    return render(request, "settings.html", db, user, on_server=config.SET_ON_SERVER, discogs_on=discogs.ready(), can_lock=vault.ready(),
                  hour=config.BACKUP_HOUR, keep=config.BACKUP_KEEP, most=settings.MOST_KEPT, now=datetime.now(), **values)


@router.get("/about")
def about(request: Request, db: DB, user: User):
    """The license asks for people using the app to be told about it and where to get the code."""
    return render(request, "about.html", db, user, VERSION=config.VERSION, WEBSITE=config.WEBSITE, GAMES=library.GAMES.values())


@router.get("/settings")
def show(request: Request, db: DB, user: Admin, new: bool = False):
    return page(request, db, user, new=new)


@router.post("/settings/discogs")
def save_discogs(request: Request, db: DB, user: Admin, form: Form):
    """Checks the token with Discogs, then saves it encrypted. It's never shown again."""
    if "DISCOGS_TOKEN" in config.SET_ON_SERVER or not vault.ready():
        raise HTTPException(409, "This is set on the server, so it can't be changed here.")
    token = str(form.get("token", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9]{20,200}", token):
        return page(request, db, user, status=422, error="That doesn't look like a Discogs token. Copy the whole thing and try again.")
    try:
        username = discogs.whose(token)
    except LookupFailed as error:
        return page(request, db, user, status=422, error=f"Not saved. {error}")
    settings.set_discogs_token(db, token)
    if config.WINDOW_KEY:   # with only one person, the same token is for their want list too
        db.execute("INSERT OR REPLACE INTO discogs_accounts (user_id, username, token) VALUES (?, ?, ?)", (user["id"], username, vault.lock(token)))
    return page(request, db, user, saved="Record lookups are on.")


@router.post("/settings/discogs/remove")
def remove_discogs(request: Request, db: DB, user: Admin):
    settings.set_discogs_token(db, "")
    if config.WINDOW_KEY:
        db.execute("DELETE FROM discogs_accounts WHERE user_id = ?", (user["id"],))
    return page(request, db, user, saved="The Discogs token has been removed.")


@router.post("/settings/backups")
def save_backups(request: Request, db: DB, user: Admin, form: Form):
    hour, keep = str(form.get("hour", "")), str(form.get("keep", ""))
    if hour not in ("", *map(str, range(24))):
        return page(request, db, user, status=422, error="Choose an hour for backups.")
    if not re.fullmatch(r"[0-9]{1,3}", keep) or not 1 <= int(keep) <= settings.MOST_KEPT:
        return page(request, db, user, status=422, error=f"Keep between 1 and {settings.MOST_KEPT} backups.")
    settings.set_backups(db, int(hour) if hour else None, int(keep))
    return page(request, db, user, saved=True)
