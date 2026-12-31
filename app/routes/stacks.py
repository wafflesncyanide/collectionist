"""Adding a stack of cards from one set, and seeing which cards of a set are missing."""
from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request

from app import cards, checklists, fields, library, permissions
from app.auth import User
from app.db import DB
from app.pages import Form, go, render
from app.routes.items import read_form

router = APIRouter()


def for_cards(db, user, collection_id, need):
    """The collection, its fields, and which of them describe a card."""
    collection = permissions.collection(db, user, collection_id, need)
    field_list = fields.load(db, collection_id)
    ids = cards.parts(field_list)
    if not ids:
        raise HTTPException(409, "This collection isn't set up for trading cards. Start one from New, with Trading cards or Card games.")
    return collection, field_list, ids


def chosen_set(db, user, values):
    """The set picked on the first step, or None. `values` is a page address or a form."""
    text = lambda name: " ".join(str(values.get(name) or "").split())[:200]
    parallel = text("parallel")
    if text("checklist").isdecimal():
        checklist = checklists.get(db, user, int(text("checklist")))
        return {"checklist": checklist["id"], "name": checklist["name"], "year": checklist["year"], "parallel": parallel, "size": checklist["size"]}
    if not text("set"):
        return None
    year = text("year")
    return {"checklist": None, "name": text("set"), "year": int(year) if year.isascii() and year.isdecimal() and len(year) == 4 else None, "parallel": parallel}


def address(collection_id, chosen, **more):
    where = {"checklist": chosen["checklist"]} if chosen["checklist"] else {"set": chosen["name"], "year": chosen["year"] or ""}
    return f"/collections/{collection_id}/stack?" + urlencode({**where, "parallel": chosen["parallel"], **more})


def stack_page(request, db, user, collection, ids, chosen, typed=None, **values):
    latest = []
    if chosen:
        latest = [i for i in cards.in_set(db, collection["id"], ids, chosen["name"], chosen["year"]) if not i["wanted"]][:6]
        for item in latest:
            item["photos"] = {row["kind"]: row["id"] for row in db.execute("SELECT * FROM images WHERE item_id = ? ORDER BY position DESC", (item["id"],))}
    return render(request, "stack.html", db, user, collection=collection, ids=ids, chosen=chosen, typed=typed or {}, latest=latest,
                  address=address(collection["id"], chosen) if chosen else None,
                  fields={f["lookup_key"]: f for f in fields.load(db, collection["id"])}, digits=bool(chosen and chosen["checklist"] and all(c["number"].isdecimal() and not c["rarity"] for c in checklists.cards(db, chosen["checklist"]))),
                  **values)


@router.get("/collections/{collection_id}/stack")
def show_stack(request: Request, db: DB, user: User, collection_id: int, added: int = 0, how: str = "", q: str = ""):
    collection, _, ids = for_cards(db, user, collection_id, "edit")
    chosen = chosen_set(db, user, request.query_params)
    item = db.execute("SELECT * FROM items WHERE id = ? AND collection_id = ?", (added, collection_id)).fetchone()
    lists = {}
    if not chosen:   # the sets they already have, and pasted ones, until something is searched for
        games = cards.games_for(ids)
        have = {(cards.plain(s["name"]), s["year"]) for s in cards.sets(db, collection_id, ids)}
        lists = {"found": checklists.search(db, user, q[:200], games)} if q.strip() else {
            "started": [c for c in checklists.choices(db, user, games) if (cards.plain(c["name"]), c["year"]) in have][:50],
            "pasted": [c for c in checklists.choices(db, user, []) if (cards.plain(c["name"]), c["year"]) not in have][:50]}
    return stack_page(request, db, user, collection, ids, chosen, q=q, GAMES=library.GAMES, **lists, typed={"set": request.query_params.get("name", ""), "year": request.query_params.get("year", "")},
                      done=item, how=how)


@router.post("/collections/{collection_id}/stack")
def add_card(request: Request, db: DB, user: User, collection_id: int, form: Form):
    collection, field_list, ids = for_cards(db, user, collection_id, "edit")
    chosen = chosen_set(db, user, form)
    if not chosen:
        return stack_page(request, db, user, collection, ids, None, status=422, error="Choose a set first.")
    typed = dict(form)
    ask = lambda message, status=422, **values: stack_page(request, db, user, collection, ids, chosen, typed=typed, status=status, ask=message, **values)

    number = str(form.get("pick") or form.get("number", "")).strip().lstrip("# ")
    if not checklists.key(number):
        return ask("Type a card number.")
    if chosen["checklist"] and not form.get("player") and not checklists.card(db, chosen["checklist"], number):   # it may be a name
        matches = checklists.named(db, chosen["checklist"], number)
        if len(matches) > 1:
            return ask("Which one is it?", matches=matches)
        number = matches[0]["number"] if matches else number
    typed["number"] = number
    same = [i for i in cards.in_set(db, collection_id, ids, chosen["name"], chosen["year"])
            if i["key"] == checklists.key(number) and cards.plain(i["custom"].get(ids.get("card_parallel"))) == cards.plain(chosen["parallel"])]
    owned, wanted = next((i for i in same if not i["wanted"]), None), next((i for i in same if i["wanted"]), None)
    if owned and form.get("again") == "more":
        db.execute("UPDATE items SET quantity = quantity + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (owned["id"],))
        return go(address(collection_id, chosen, added=owned["id"], how="more"))
    if owned and form.get("again") != "separate":
        return ask(None, status=409, owned=owned)
    if wanted and not owned:   # any gift mark on it stays, unseen, as it does with "Got it"
        db.execute("UPDATE items SET wanted = 0, acquired = ? WHERE id = ?", (date.today().isoformat(), wanted["id"]))
        return go(address(collection_id, chosen, added=wanted["id"], how="wanted"))

    known = checklists.card(db, chosen["checklist"], number) if chosen["checklist"] else None
    player = str(form.get("player", "")).strip() or (known["player"] if known else owned["title"] if owned else "")
    if not player:
        return ask(f"Card {number} isn't in this checklist. Check the number, or type the {collection['title_label'].lower()} to add it anyway." if chosen["checklist"] else (f"What's card {number} called?" if "card_rarity" in ids else f"Who's on card {number}?"), need_player=True)
    item_id, problem = save_card(db, collection, field_list, cards.form_for(
        ids, player, chosen["name"], chosen["year"], known["number"] if known else number,
        str(form.get("team", "")).strip() or (known["team"] if known else ""), chosen["parallel"], bool(form.get("rookie") or (known and known["rookie"])),
        str(form.get("rarity", "")).strip() or (known["rarity"] or known["team"] if known else "")))
    return ask(problem) if problem else go(address(collection_id, chosen, added=item_id, how="new"))


def save_card(db, collection, field_list, form, wanted=False):
    """Returns the new item's ID, or a message saying what's wrong."""
    values, errors = read_form(form, collection, [{**f, "required": f["required"] and not wanted} for f in field_list], {})
    if errors:
        labels = {f"f{f['id']}": f["label"] for f in field_list} | {"title": collection["title_label"]}
        return None, " ".join(f"{labels.get(name, name)}: {message}" for name, message in errors.items()) + " Use Add item for this card instead."
    return db.execute("""INSERT INTO items (collection_id, title, notes, price_cents, acquired, quantity, custom, wanted)
                         VALUES (:collection_id, :title, :notes, :price_cents, :acquired, :quantity, :custom, :wanted)""",
                      {**values, "collection_id": collection["id"], "wanted": wanted}).lastrowid, None


# ---------- What's missing ----------

@router.get("/collections/{collection_id}/sets")
def show_sets(request: Request, db: DB, user: User, collection_id: int):
    collection, _, ids = for_cards(db, user, collection_id, "view")
    lists = {}
    for checklist in checklists.choices(db, user, cards.games_for(ids)):
        lists.setdefault((cards.plain(checklist["name"]), checklist["year"] if "card_year" in ids else None), checklist)
    found = []
    for one in cards.sets(db, collection_id, ids):
        checklist = lists.get((cards.plain(one["name"]), one["year"]))
        have = len(one["keys"] & {c["key"] for c in checklists.cards(db, checklist["id"])}) if checklist else len(one["keys"])
        found.append({**one, "checklist": checklist, "have": have})
    return render(request, "sets.html", db, user, collection=collection, sets=found)


@router.get("/collections/{collection_id}/sets/{checklist_id}")
def show_missing(request: Request, db: DB, user: User, collection_id: int, checklist_id: int):
    collection, _, ids = for_cards(db, user, collection_id, "view")
    checklist = checklists.get(db, user, checklist_id)
    mine = cards.in_set(db, collection_id, ids, checklist["name"], checklist["year"])
    owned = {i["key"]: i["id"] for i in mine if not i["wanted"] and i["quantity"] > 0}
    return render(request, "missing.html", db, user, collection=collection, checklist=checklist, cards=checklists.cards(db, checklist_id),
                  owned=owned, wanted={i["key"]: i["id"] for i in mine if i["wanted"]})


@router.post("/collections/{collection_id}/sets/{checklist_id}/want")
def want(db: DB, user: User, collection_id: int, checklist_id: int, form: Form):
    collection, field_list, ids = for_cards(db, user, collection_id, "edit")
    checklist = checklists.get(db, user, checklist_id)
    card = checklists.card(db, checklist_id, form.get("number", ""))
    if not card:
        raise HTTPException(404)
    if not any(i["key"] == card["key"] and i["wanted"] for i in cards.in_set(db, collection_id, ids, checklist["name"], checklist["year"])):
        _, problem = save_card(db, collection, field_list, cards.form_for(
            ids, card["player"], checklist["name"], checklist["year"], card["number"], card["team"], rookie=card["rookie"], rarity=card["rarity"] or card["team"]), wanted=True)
        if problem:
            raise HTTPException(422, problem)
    return go(f"/collections/{collection_id}/sets/{checklist_id}#card-{card['position']}")
