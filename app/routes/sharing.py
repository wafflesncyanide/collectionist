"""Sharing a collection with someone on your list of people. The form is on the collection's settings page."""
import re

from fastapi import APIRouter, HTTPException, Request

from app import people, permissions
from app.auth import Adult, User
from app.db import DB
from app.pages import Form, go
from app.routes.collections import settings_page

router = APIRouter(prefix="/collections/{collection_id}")


@router.post("/shares")
def share(request: Request, db: DB, user: User, collection_id: int, form: Form):
    """Shares with someone new, or changes what someone can already do."""
    collection = permissions.collection(db, user, collection_id)
    person = next((p for p in people.known_to(db, user["id"]) if str(p["id"]) == form.get("person") and p["active"]), None)
    if not person or form.get("permission") not in ("wishlist", "view", "edit"):
        return settings_page(request, db, user, collection, status=422, error="Choose a person, and what they can see or do.")
    db.execute("INSERT OR REPLACE INTO shares (collection_id, user_id, permission) VALUES (?, ?, ?)",
               (collection_id, person["id"], form["permission"]))
    return go(f"/collections/{collection_id}/settings#sharing")


@router.post("/shares/{person_id}/remove")
def stop_sharing(db: DB, user: User, collection_id: int, person_id: int):
    permissions.collection(db, user, collection_id)
    people.stop_sharing(db, collection_id, person_id)
    return go(f"/collections/{collection_id}/settings#sharing")


@router.post("/leave")
def leave(db: DB, user: User, collection_id: int):
    """For someone a collection is shared with, who doesn't want it in their list."""
    permissions.collection(db, user, collection_id, "wishlist")
    people.stop_sharing(db, collection_id, user["id"])
    return go("/")


@router.post("/wants-link")
def link_want_list(request: Request, db: DB, user: Adult, collection_id: int, form: Form):
    """Only makes a link. Discogs' terms don't allow passing on want lists read through its API."""
    collection, name = permissions.collection(db, user, collection_id), str(form.get("name", "")).strip()
    if collection["lookup"] != "discogs":
        raise HTTPException(404)
    if name and not re.fullmatch(r"[\w.-]{1,60}", name):
        return settings_page(request, db, user, collection, status=422, error="Type just your Discogs username, not a link or an email address.")
    db.execute("UPDATE collections SET wants_name = ? WHERE id = ?", (name or None, collection_id))
    return go(f"/collections/{collection_id}/settings#sharing")
