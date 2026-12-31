"""Inking and cleaning pens, and the list of what's inked now. The history itself shows on each pen and ink."""
from fastapi import APIRouter, Request

from app import inking, permissions
from app.auth import User
from app.db import DB
from app.pages import Form, go, render
from app.routes.items import item_page

router = APIRouter()


@router.get("/inked")
def inked_now(request: Request, db: DB, user: User, cleaned: int = 0):
    """Your own pens. Ones shared with you show their ink in their own collection."""
    link = permissions.link(db, user, cleaned) if cleaned else None
    return render(request, "inked.html", db, user, links=inking.now(db, user, permissions.collections(db, user, "owner")),
                  pens=inking.everything(db, user, "pens", "owner"),
                  cleaned=link if link and link["ended"] else None)


@router.post("/items/{item_id}/ink")
def ink_pen(request: Request, db: DB, user: User, item_id: int, form: Form):
    permissions.item(db, user, item_id, "edit")
    ink = str(form.get("ink", ""))
    try:
        if not (ink.isascii() and ink.isdecimal() and len(ink) < 16):
            raise inking.CannotInk("Choose an ink.")
        inking.fill(db, user, item_id, int(ink), form.get("day"))
    except inking.CannotInk as error:
        return item_page(request, db, user, item_id, status=422, error=str(error))
    return go(f"/items/{item_id}#inking")


@router.post("/items/{item_id}/ink/{ink_id}")
def accept_pair(db: DB, user: User, item_id: int, ink_id: int):
    """"Go with this" for a suggested pen and ink."""
    pen, ink = permissions.item(db, user, item_id, "edit"), permissions.item(db, user, ink_id, "edit")
    try:
        link = inking.fill(db, user, item_id, ink_id)
    except inking.CannotInk as error:
        return {"message": str(error)}
    return {"message": f"{pen['title']} is now inked with {ink['title']}.", "undo": f"/links/{link}/undo"}


@router.post("/links/{link_id}/clean")
def clean_pen(request: Request, db: DB, user: User, link_id: int, form: Form):
    link = permissions.link(db, user, link_id, "edit")
    try:
        inking.clean(db, link, form.get("day"))
    except inking.CannotInk as error:
        return item_page(request, db, user, link["item_id"], status=422, error=str(error))
    return go(f"/inked?cleaned={link_id}" if form.get("from") == "list" else f"/items/{link['item_id']}#inking")


@router.post("/links/{link_id}/reopen")
def not_cleaned(request: Request, db: DB, user: User, link_id: int, form: Form):
    link = permissions.link(db, user, link_id, "edit")
    try:
        inking.reopen(db, link)
    except inking.CannotInk as error:
        return item_page(request, db, user, link["item_id"], status=422, error=str(error))
    return go("/inked" if form.get("from") == "list" else f"/items/{link['item_id']}#inking")


@router.post("/links/{link_id}/undo")
def undo_pair(db: DB, user: User, link_id: int):
    """Straight after "Go with this"."""
    db.execute("DELETE FROM item_links WHERE id = ?", (permissions.link(db, user, link_id, "edit")["id"],))
    return {"message": "Undone."}


@router.post("/links/{link_id}/delete")
def forget(db: DB, user: User, link_id: int, form: Form):
    link = permissions.link(db, user, link_id, "edit")
    db.execute("DELETE FROM item_links WHERE id = ?", (link_id,))
    return go(f"/items/{link['other_id'] if form.get('from') == 'ink' else link['item_id']}#inking")
