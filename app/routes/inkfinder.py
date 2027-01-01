"""Finding an ink on Fountain Pen Companion before adding it, with your own token from there."""
import json

from fastapi import APIRouter, HTTPException, Request

from app import fields, pencompanion, permissions, vault
from app.auth import Adult
from app.db import DB
from app.facts import LookupFailed
from app.pages import Form, go, render

router = APIRouter()


def has_token(db, user):
    return bool(db.execute("SELECT 1 FROM ink_tokens WHERE user_id = ?", (user["id"],)).fetchone())


def add_page(db, user, collection):
    """Where "Add item" goes: to a search if there's one to use, or straight to the form."""
    if collection["lookup"]:
        return "lookup"
    return "find-ink" if collection["holds"] == "inks" and user["role"] != "child" and has_token(db, user) else "items/new"


def inks_here(db, user, collection_id):
    collection = permissions.collection(db, user, collection_id, "edit")
    if collection["holds"] != "inks":
        raise HTTPException(404)
    return collection


def already_here(db, collection_id):
    """What to say beside inks that are already here, by (brand, name). Owning one comes before wanting one."""
    maker = fields.with_role(fields.load(db, collection_id), "subtitle")
    here = {}
    for row in db.execute("SELECT title, custom, wanted FROM items WHERE collection_id = ? ORDER BY wanted DESC", (collection_id,)):
        brand = json.loads(row["custom"]).get(str(maker["id"]), "") if maker else ""
        here[str(brand).casefold(), row["title"].casefold()] = "On your wishlist" if row["wanted"] else "You have this one"
    return here


def page(request, db, user, collection, name="", brand="", wanted=False, **values):
    return render(request, "find_ink.html", db, user, collection=collection, name=name, brand=brand, wanted=wanted,
                  linked=has_token(db, user), can_lock=vault.ready(), SITE=pencompanion.SITE, **values)


@router.get("/collections/{collection_id}/find-ink")
def find(request: Request, db: DB, user: Adult, collection_id: int, name: str = "", brand: str = "", wanted: bool = False):
    collection = inks_here(db, user, collection_id)
    name, brand, results, problem = name.strip()[:100], brand.strip()[:100], None, None
    row = db.execute("SELECT token FROM ink_tokens WHERE user_id = ?", (user["id"],)).fetchone()
    if name and row:
        if token := vault.ready() and vault.unlock(row["token"]):
            try:
                here = already_here(db, collection_id)
                results = [{**ink, "here": here.get((ink["brand"].casefold(), ink["name"].casefold())) or here.get((ink["brand"].casefold(), ink["short"].casefold()))}
                           for ink in pencompanion.search(name, brand, token)]
            except LookupFailed as error:
                problem = str(error)
        else:
            problem = "Your saved token can't be read any more. Save it again below."
    return page(request, db, user, collection, name, brand, wanted, results=results, problem=problem)


@router.post("/collections/{collection_id}/find-ink/token")
def save_token(request: Request, db: DB, user: Adult, collection_id: int, form: Form):
    """Checks the token with the site, then saves it encrypted. It's never shown again."""
    collection, wanted = inks_here(db, user, collection_id), form.get("wanted") == "1"
    token, problem = str(form.get("token", "")).strip(), None
    if not vault.ready():
        problem = "The server's TOKEN_KEY is too short to keep a token safely."
    elif not pencompanion.TOKEN.fullmatch(token):
        problem = "That doesn't look like a Fountain Pen Companion token. It has a number, a dot, then letters and numbers. Copy the whole thing and try again."
    else:
        try:
            pencompanion.check(token)
        except LookupFailed as error:
            problem = f"Not saved. {error}"
    if problem:
        return page(request, db, user, collection, wanted=wanted, status=422, token_problem=problem)
    db.execute("INSERT OR REPLACE INTO ink_tokens (user_id, token) VALUES (?, ?)", (user["id"], vault.lock(token)))
    return go(f"/collections/{collection_id}/find-ink?wanted={int(wanted)}")


@router.post("/collections/{collection_id}/find-ink/forget")
def forget_token(db: DB, user: Adult, collection_id: int):
    inks_here(db, user, collection_id)
    db.execute("DELETE FROM ink_tokens WHERE user_id = ?", (user["id"],))
    return go(f"/collections/{collection_id}/find-ink")
