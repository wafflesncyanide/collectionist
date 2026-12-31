"""Accounts. Admins only."""
import re

from fastapi import APIRouter, HTTPException, Request

from app import auth, family, people
from app.auth import Admin
from app.db import DB
from app.pages import Form, go, render

router = APIRouter(prefix="/users")


def page(request, db, user, typed=None, **values):
    accounts = db.execute("SELECT * FROM users ORDER BY display_name COLLATE NOCASE").fetchall()
    return render(request, "users.html", db, user, accounts=accounts, open_to_all=people.open_to_all(db),
                  child_invites=people.setting(db, "child_invites", usually=True),
                  adults_of={p["id"]: family.adults_of(db, p["id"]) for p in accounts if p["role"] == "child"},
                  has_siblings={p["id"] for p in accounts if p["role"] == "child" and family.has_siblings(db, p["id"])},
                  has_children={row["adult_id"] for row in db.execute("SELECT adult_id FROM guardians")}, typed=typed or {}, **values)


def create(db, username, display_name, password, role):
    """Adds an account and returns an error message, or None if it worked. Also used by manage.py."""
    if not re.fullmatch(r"[A-Za-z0-9._-]{2,40}", username):
        return "Use 2 to 40 letters, numbers, dots, dashes or underscores for the username."
    if not 1 <= len(display_name) <= 80:
        return "Enter a name of up to 80 characters."
    if problem := auth.password_problem(password):
        return f"Password: {problem}"
    if db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
        return "That username is taken."
    db.execute("INSERT INTO users (username, display_name, password_hash, role) VALUES (?, ?, ?, ?)",
               (username, display_name, auth.hash_password(password), role))


def set_password(db, user_id, password):
    """Sets it and signs them out everywhere. Returns an error message, or None if it worked."""
    if problem := auth.password_problem(password):
        return problem
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (auth.hash_password(password), user_id))
    db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def someone(db, user_id):
    row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    return row


@router.get("")
def list_users(request: Request, db: DB, user: Admin):
    return page(request, db, user)


@router.post("")
def add_user(request: Request, db: DB, user: Admin, form: Form):
    username, name = str(form.get("username", "")).strip(), str(form.get("display_name", "")).strip()
    role = "admin" if form.get("role") == "admin" else "member"
    if error := create(db, username, name, str(form.get("password", "")), role):
        return page(request, db, user, status=422, error=error, typed=form)
    if form.get("connect"):
        people.connect(db, user["id"], db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()["id"])
    return go("/users")


@router.post("/sharing")
def choose_sharing(db: DB, user: Admin, form: Form):
    if form.get("who") in ("everyone", "connected"):
        people.set_open_to_all(db, form["who"] == "everyone")
    return go("/users#sharing")


@router.post("/invites")
def choose_invites(db: DB, user: Admin, form: Form):
    on = form.get("child_invites") == "1"
    people.change_setting(db, "child_invites", on)
    if not on:
        db.execute("DELETE FROM invites WHERE kind = 'child'")
    return go("/users#invites")


@router.post("/{user_id}/password")
def reset_password(request: Request, db: DB, user: Admin, user_id: int, form: Form):
    person, password = someone(db, user_id), str(form.get("password", ""))
    if problem := auth.password_problem(password):
        return page(request, db, user, status=422, error=f"Password for {person['display_name']}: {problem}")
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (auth.hash_password(password), user_id))
    if user_id != user["id"]:
        db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    return page(request, db, user, saved=f"{person['display_name']} has a new password.")


@router.post("/{user_id}/active")
def set_active(request: Request, db: DB, user: Admin, user_id: int, form: Form):
    someone(db, user_id)
    if user_id == user["id"]:
        return page(request, db, user, status=422, error="You can't turn off your own account.")
    on = form.get("active") == "1"
    people.turn(db, user_id, on)
    db.execute("UPDATE users SET locked = ? WHERE id = ?", (not on, user_id))
    return go("/users")


@router.post("/{user_id}/graduate")
def graduate(db: DB, user: Admin, user_id: int, form: Form):
    if someone(db, user_id)["role"] != "child":
        raise HTTPException(409, "That's already a regular account.")
    family.graduate(db, user_id, bool(form.get("keep_family")))
    return go("/users")


@router.post("/{user_id}/child")
def make_child(request: Request, db: DB, user: Admin, user_id: int, form: Form):
    """Makes it a child's account, or changes which adult looks after one."""
    person = someone(db, user_id)
    adult = db.execute("SELECT * FROM users WHERE CAST(id AS TEXT) = ? AND id != ? AND role != 'child' AND active", (str(form.get("adult", "")), user_id)).fetchone()
    error = "Choose an adult to look after the account." if not adult else \
        "An admin's account can't be a child's." if person["role"] == "admin" else \
        f"{person['display_name']} looks after a child account, so this can't be one." if family.children_of(db, user_id) else \
        f"{adult['display_name']} can't look after any more child accounts." if len(family.children_of(db, adult["id"])) >= family.MOST_CHILDREN else None
    if error:
        return page(request, db, user, status=422, error=error)
    family.make_child(db, user_id, adult["id"])
    return go("/users")
