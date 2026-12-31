"""Adding, changing and approving checklists."""
import re

from fastapi import APIRouter, HTTPException, Request

from app import cards, checklists, fields, library, permissions
from app.auth import Admin, User
from app.db import DB
from app.pages import Form, go, render

router = APIRouter(prefix="/checklists")


@router.get("")
def show_all(request: Request, db: DB, user: User, q: str = ""):
    found = checklists.pasted(db, user)
    return render(request, "checklists.html", db, user, to_approve=[c for c in found if c["state"] == "suggested"] if user["role"] == "admin" else [],
                  mine=[c for c in found if c["owner_id"] == user["id"]],
                  others=[c for c in checklists.choices(db, user, []) if c["owner_id"] != user["id"]],
                  q=q, found=checklists.search(db, user, q[:200]) if q.strip() else [], GAMES=library.GAMES, loaded=library.loaded(db))


@router.get("/new")
def new(request: Request, db: DB, user: User, name: str = "", year: str = ""):
    return render(request, "checklist_form.html", db, user, typed={"name": name, "year": year})


def read_form(form):
    """Returns the values, the cards, the lines left out, and an error message or None."""
    text = str(form.get("cards", ""))
    typed = {"name": " ".join(str(form.get("name", "")).split()), "year": str(form.get("year", "")).strip(), "cards": text}
    if len(text) > checklists.MOST_TEXT:
        return typed, [], [], "That's too long for one checklist. Split it into smaller sets."
    found, left_out = checklists.read(text)
    error = "Enter the brand and set, up to 200 characters." if not 1 <= len(typed["name"]) <= 200 else \
        "Enter the year as four digits, such as 1991." if typed["year"] and not re.fullmatch(r"[12]\d{3}", typed["year"], re.ASCII) else \
        "None of those lines look like cards. Start each one with the card number." if not found else None
    return typed, found, left_out, error


@router.post("")
def add(request: Request, db: DB, user: User, form: Form):
    typed, found, left_out, error = read_form(form)
    if not error and db.execute("SELECT count(*) FROM checklists WHERE owner_id = ?", (user["id"],)).fetchone()[0] >= checklists.MOST_LISTS:
        error = f"You can add up to {checklists.MOST_LISTS} checklists. Delete one you don't need first."
    if error or not form.get("save"):   # shows how it was read before anything is saved
        return render(request, "checklist_form.html", db, user, status=422 if error else 200, typed=typed, found=found, left_out=left_out, error=error)
    checklist_id = db.execute("INSERT INTO checklists (owner_id, name, year) VALUES (?, ?, ?)", (user["id"], typed["name"], typed["year"] or None)).lastrowid
    checklists.save_cards(db, checklist_id, found)
    return go(f"/checklists/{checklist_id}")


def suits(checklist, ids):
    return ids and (not checklist["game"] or checklist["game"] in cards.games_for(ids))


@router.get("/{checklist_id}")
def show(request: Request, db: DB, user: User, checklist_id: int):
    checklist = checklists.get(db, user, checklist_id)
    same = [c for c in checklists.choices(db, user, []) if c["id"] != checklist_id and c["state"] == "everyone" and c["year"] == checklist["year"]
            and cards.plain(c["name"]) == cards.plain(checklist["name"])]
    return render(request, "checklist.html", db, user, checklist=checklist, cards=checklists.cards(db, checklist_id), can_change=checklists.can_change(user, checklist),
                  source=library.GAMES.get(checklist["game"]), same=same, card_collections=[c for c in permissions.collections(db, user, "edit") if suits(checklist, cards.parts(fields.load(db, c["id"])))])


def changeable(db, user, checklist_id):
    checklist = checklists.get(db, user, checklist_id)
    if not checklists.can_change(user, checklist):
        raise HTTPException(403, "This came from the library, so it can't be changed." if checklist["game"] else
                            "Everyone uses this checklist now, so only an admin can change it." if checklist["owner_id"] == user["id"] else
                            "Only the person who added this checklist can change it.")
    return checklist


@router.get("/{checklist_id}/edit")
def edit(request: Request, db: DB, user: User, checklist_id: int):
    checklist = changeable(db, user, checklist_id)
    return render(request, "checklist_form.html", db, user, checklist=checklist, typed={
        "name": checklist["name"], "year": checklist["year"] or "", "cards": checklists.as_text(checklists.cards(db, checklist_id))})


@router.post("/{checklist_id}/edit")
def save(request: Request, db: DB, user: User, checklist_id: int, form: Form):
    checklist = changeable(db, user, checklist_id)
    typed, found, left_out, error = read_form(form)
    if error or not form.get("save"):
        return render(request, "checklist_form.html", db, user, status=422 if error else 200, checklist=checklist, typed=typed, found=found, left_out=left_out, error=error)
    db.execute("UPDATE checklists SET name = ?, year = ?, revision = revision + 1 WHERE id = ?", (typed["name"], typed["year"] or None, checklist_id))
    checklists.save_cards(db, checklist_id, found)
    return go(f"/checklists/{checklist_id}")


@router.post("/{checklist_id}/delete")
def delete(db: DB, user: User, checklist_id: int):
    changeable(db, user, checklist_id)
    db.execute("DELETE FROM checklists WHERE id = ?", (checklist_id,))
    return go("/checklists")


@router.post("/{checklist_id}/suggest")
def suggest(db: DB, user: User, checklist_id: int, form: Form):
    """Asks an admin to let everyone use it, or takes that back."""
    checklist = checklists.get(db, user, checklist_id)
    if checklist["owner_id"] != user["id"] or checklist["state"] == "everyone":
        raise HTTPException(403, "Only the person who added a checklist can suggest it.")
    db.execute("UPDATE checklists SET state = ? WHERE id = ?", ("suggested" if form.get("suggest") == "1" else "private", checklist_id))
    return go(f"/checklists/{checklist_id}")


@router.post("/{checklist_id}/approve")
def approve(db: DB, user: Admin, checklist_id: int, form: Form):
    checklist = checklists.get(db, user, checklist_id)
    if checklist["state"] == "private" and checklist["owner_id"] != user["id"]:
        raise HTTPException(409, "The person who added this hasn't suggested it for everyone.")
    if form.get("revision") != str(checklist["revision"]):
        raise HTTPException(409, "This checklist changed while you were reading it. Go back, reload the page and check it again.")
    db.execute("UPDATE checklists SET state = 'everyone' WHERE id = ?", (checklist_id,))
    return go("/checklists")


@router.post("/{checklist_id}/decline")
def decline(db: DB, user: Admin, checklist_id: int):
    """Turns down a suggestion, or stops everyone using one. The person who added it keeps it."""
    if checklists.get(db, user, checklist_id)["game"]:
        raise HTTPException(409, "This came from the library. You can remove the whole game there.")
    db.execute("UPDATE checklists SET state = 'private' WHERE id = ?", (checklist_id,))
    return go("/checklists")
