"""Inviting children, and what their adults can do. It all shows on Your people."""
from fastapi import APIRouter, HTTPException, Request

from app import auth, family, people
from app.auth import Adult
from app.db import DB
from app.pages import Form, go, render
from app.routes.people import link_address, open_link, people_page
from app.routes.users import create, set_password

router = APIRouter()


# ---------- Joining ----------

@router.post("/people/children")
def invite_child(request: Request, db: DB, user: Adult):
    if not people.setting(db, "child_invites", usually=True):
        raise HTTPException(403, "An admin has turned off inviting children.")
    if len(family.children_of(db, user["id"])) >= family.MOST_CHILDREN:
        return people_page(request, db, user, status=409, error=f"You can look after up to {family.MOST_CHILDREN} child accounts.")
    return people_page(request, db, user, **link_address(request, db, user, "child"))


def someone_signed_in(request, db):
    try:
        return auth.current_user(request, db)
    except auth.NotSignedIn:
        return None


@router.get("/join/{token}")
def show_invite(request: Request, db: DB, token: str):
    """Anyone with the link can open this. It's the only page that makes an account without an admin."""
    return render(request, "join.html", adult=open_link(db, token, "child"), typed={}, signed_in=someone_signed_in(request, db))


@router.post("/join/{token}")
def join(request: Request, db: DB, token: str, form: Form):
    link, signed_in = open_link(db, token, "child"), someone_signed_in(request, db)
    username, password = str(form.get("username", "")).strip(), str(form.get("password", ""))
    error = "The two passwords don't match." if password != form.get("again") else \
        create(db, username, str(form.get("display_name", "")).strip(), password, "child")
    if error:
        return render(request, "join.html", status=422, adult=link, typed=form, signed_in=signed_in, error=error)
    if not people.use_up(db, link):
        raise HTTPException(410, "This link has just been used.")   # also undoes the new account
    child_id = db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()["id"]
    family.look_after(db, link["user_id"], child_id)
    if signed_in:   # most likely the adult, setting it up on their own computer
        return go("/people")
    response = go("/")
    auth.start_session(db, response, child_id)
    return response


# ---------- For a child's adults ----------

def own_child(db, user, child_id):
    child = next((c for c in family.children_of(db, user["id"]) if c["id"] == child_id), None)
    if not child:
        raise HTTPException(404)
    return child


@router.post("/children/{child_id}/password")
def reset_password(request: Request, db: DB, user: Adult, child_id: int, form: Form):
    child = own_child(db, user, child_id)
    if problem := set_password(db, child_id, str(form.get("password", ""))):
        return people_page(request, db, user, status=422, error=f"Password for {child['display_name']}: {problem}")
    return people_page(request, db, user, saved=f"{child['display_name']} has a new password.")


@router.post("/children/{child_id}/active")
def set_active(db: DB, user: Adult, child_id: int, form: Form):
    child, on = own_child(db, user, child_id), form.get("active") == "1"
    if child["locked"]:
        raise HTTPException(403, "An admin turned this account off, so only an admin can turn it on.")
    people.turn(db, child_id, on)
    return go("/people")


@router.post("/children/{child_id}/adults")
def add_adult(request: Request, db: DB, user: Adult, child_id: int, form: Form):
    own_child(db, user, child_id)
    adult = next((p for p in people.known_to(db, user["id"]) if str(p["id"]) == form.get("adult") and p["role"] != "child" and p["active"]), None)
    if not adult:
        return people_page(request, db, user, status=422, error="Choose an adult from your list.")
    if len(family.children_of(db, adult["id"])) >= family.MOST_CHILDREN:
        return people_page(request, db, user, status=409, error=f"{adult['display_name']} can't look after any more child accounts.")
    family.look_after(db, adult["id"], child_id)
    return go("/people")


@router.post("/children/{child_id}/leave")
def stop_looking_after(request: Request, db: DB, user: Adult, child_id: int):
    child = own_child(db, user, child_id)
    if not family.stop_looking_after(db, user["id"], child_id):
        return people_page(request, db, user, status=409, error=f"You're the only adult for {child['display_name']}. Add another one first.")
    return go("/people")


@router.post("/children/{child_id}/graduate")
def graduate(db: DB, user: Adult, child_id: int, form: Form):
    own_child(db, user, child_id)
    family.graduate(db, child_id, bool(form.get("keep_family")))
    return go("/people")


@router.post("/people/{person_id}/family")
def set_family(db: DB, user: Adult, person_id: int, form: Form):
    if person_id not in {p["id"] for p in people.known_to(db, user["id"])}:
        raise HTTPException(404)
    family.set_family(db, user["id"], person_id, form.get("family") == "1")
    return go("/people")
