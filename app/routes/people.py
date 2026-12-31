"""Your people: who you're connected to, and links for connecting with someone new."""
from fastapi import APIRouter, HTTPException, Request

from app import family, people
from app.auth import Adult, User
from app.db import DB
from app.pages import go, render

router = APIRouter()


def people_page(request, db, user, **values):
    children = [{**dict(child), "adults": family.adults_of(db, child["id"]), "siblings": family.has_siblings(db, child["id"])} for child in family.children_of(db, user["id"])]
    own = {child["id"] for child in children}
    return render(request, "people.html", db, user, known=[p for p in people.known_to(db, user["id"]) if p["id"] not in own], children=children,
                  adults=family.adults_of(db, user["id"]), links=people.links_of(db, user["id"]), LINK_DAYS=people.LINK_DAYS,
                  family={row["person_id"] for row in db.execute("SELECT person_id FROM family WHERE adult_id = ?", (user["id"],))},
                  child_invites=people.setting(db, "child_invites", usually=True), open_to_all=people.open_to_all(db), **values)


def link_address(request, db, user, kind):
    """Makes a link. Returns what the page needs to show it, or an error."""
    token = people.make_link(db, user["id"], kind)
    if not token:
        return {"status": 409, "error": "You have a lot of links waiting. Cancel one you don't need first."}
    # The browser says which address it's using, and main.py has already checked that it's this site.
    return {"link_kind": kind, "new_link": f"{request.headers['origin']}/{'join' if kind == 'child' else 'connect'}/{token}"}


@router.get("/people")
def show_people(request: Request, db: DB, user: User):
    return people_page(request, db, user)


@router.post("/people")
def make_link(request: Request, db: DB, user: Adult):
    return people_page(request, db, user, **link_address(request, db, user, "connect"))


@router.post("/people/links/{link_id}/cancel")
def cancel_link(db: DB, user: User, link_id: int):
    db.execute("DELETE FROM invites WHERE id = ? AND user_id = ?", (link_id, user["id"]))
    return go("/people")


@router.post("/people/{person_id}/disconnect")
def disconnect(db: DB, user: Adult, person_id: int):
    people.disconnect(db, user["id"], person_id)
    return go("/people")


def open_link(db, token, kind):
    link = people.find_link(db, token, kind)
    if not link:
        raise HTTPException(410, "This link has been used or cancelled, or it's too old. Ask for a new one.")
    return link


@router.get("/connect/{token}")
def show_link(request: Request, db: DB, user: Adult, token: str):
    link = open_link(db, token, "connect")
    already = any(person["id"] == link["user_id"] for person in people.known_to(db, user["id"]))
    return render(request, "connect.html", db, user, link_from=link, own=link["user_id"] == user["id"], already=already)


@router.post("/connect/{token}")
def accept_link(db: DB, user: Adult, token: str):
    link = open_link(db, token, "connect")
    if link["user_id"] == user["id"]:
        raise HTTPException(409, "This is your own link. Send it to the person you want to connect with.")
    if people.use_up(db, link):
        people.connect(db, user["id"], link["user_id"])
    return go("/people")
