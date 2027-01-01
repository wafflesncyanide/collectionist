"""Collections: the shelf page, starting one, and its settings and fields."""
import json
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from app import cards, fields, images, inking, people, permissions, search, shelves, spines
from app.auth import User
from app.db import DB
from app.pages import Form, go, render
from app.routes.inkfinder import add_page
from app.routes.lookup import SOURCES

router = APIRouter()
STARTERS = {f.stem: json.loads(f.read_text("utf-8")) for f in sorted((Path(__file__).parent.parent / "starters").glob("*.json"))}
SHAPES = {"portrait": "Tall, like a book", "square": "Square, like a record", "wide": "Wide, like a swatch"}
LOOKS = {"shelf": "Bookshelf", "spines": "Book spines", "grid": "Plain grid", "tray": "Pen tray", "binder": "Card binder", "crate": "Record crate", "bottles": "Ink bottles"}
VIEWS = {"spines": "Spines", "tray": "Tray", "binder": "Binder", "crate": "Crate", "bottles": "Bottles"}   # looks that aren't covers, so they get their own button
POCKETS = 9        # on one binder page
PICK_EVENTS = {"picked": "Picked", "started": "Started", "played": "Played", "inked": "Inked"}


# ---------- The shelf ----------

@router.get("/")
def home(request: Request, db: DB, user: User):
    first = permissions.collections(db, user, "wishlist")[:1]
    return go(f"/collections/{first[0]['id']}" if first else "/collections/new")


@router.get("/collections/new")
def new_collection(request: Request, db: DB, user: User):
    return render(request, "collection_new.html", db, user, starters=STARTERS)


@router.post("/collections")
def create_collection(request: Request, db: DB, user: User, form: Form):
    starter = STARTERS.get(str(form.get("starter")))
    if not starter:
        raise HTTPException(422, "Choose what to start from.")
    name = str(form.get("name", "")).strip()[:80] or starter["name"]
    # The starter is copied, so changing this collection never affects anyone else's.
    collection_id = db.execute(
        "INSERT INTO collections (owner_id, name, title_label, cover_shape, look, pick_event, lookup, holds) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (user["id"], name, starter["title_label"], starter["cover_shape"], starter["look"], starter["pick_event"],
         starter.get("lookup"), starter.get("holds"))).lastrowid
    for position, f in enumerate(starter["fields"], start=1):
        db.execute("""INSERT INTO fields (collection_id, label, type, options, position, role, pick_value, lookup_key)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                   (collection_id, f["label"], f["type"], json.dumps(f.get("options", [])), position, f.get("role"), f.get("pick_value"),
                    f.get("lookup")))
    return go(f"/collections/{collection_id}")


@router.get("/collections/{collection_id}")
def shelf(request: Request, db: DB, user: User, collection_id: int, shelf: int = 0, change: int = 0):
    """The whole collection, or one shelf of it. `change` is a smart shelf whose filter is being changed."""
    collection = permissions.collection(db, user, collection_id, "wishlist")
    if collection["access"] == "wishlist":
        return go(f"/collections/{collection_id}/wishlist")
    shelf = permissions.shelf_in(db, user, collection, shelf) if shelf else None
    change = permissions.shelf_in(db, user, collection, change) if change and not shelf else None
    field_list = fields.load(db, collection_id)
    tags = db.execute("""SELECT tags.id, tags.name, count(*) AS n FROM tags JOIN item_tags ON tag_id = tags.id
                         JOIN items ON items.id = item_id WHERE collection_id = ? AND NOT wanted GROUP BY tags.id ORDER BY tags.name""",
                      (collection_id,)).fetchall()
    # The collection's own look, unless the address asks for covers or the list.
    view = request.query_params.get("view")
    others = ["spines"] if collection["cover_shape"] == "portrait" and collection["look"] not in VIEWS else []   # any bookshelf can show its spines too
    view = view if view in ("covers", "list", *others) else collection["look"] if collection["look"] in VIEWS else "covers"
    found = search.find(db, collection, field_list, request.query_params, shelf, size=2 * POCKETS if view == "binder" else None)
    return render(request, "collection.html", db, user, collection=collection, add_page=add_page(db, user, collection), view=view, VIEWS=VIEWS, others=others,
                  spines=_spines(db, field_list, found["items"]) if view == "spines" else {}, POCKETS=POCKETS,
                  inked={link["item_id"]: link for link in inking.now(db, user, [collection])} if view == "tray" else {},
                  for_cards=cards.parts(field_list), fields=field_list, tags=tags, columns=search.columns(collection, field_list), subtitle=fields.with_role(field_list, "subtitle"),
                  color=fields.with_role(field_list, "color"), amount=fields.with_role(field_list, "amount"), params=request.query_params, BLANK=search.BLANK,
                  shelves=shelves.load(db, collection_id), shelf=shelf, broken=shelf and shelves.is_broken(shelf),
                  change=change if change and change["kind"] == "smart" else None,
                  can_save=not shelf and bool(shelves.clean(db, collection, request.url.query)),
                  **found)


def _spines(db, field_list, items):
    ids = [item["id"] for item in items]
    photos = {row["id"]: row["name"] for row in db.execute(f"SELECT items.id, images.name FROM items JOIN images ON images.id = (SELECT id FROM images WHERE item_id = items.id ORDER BY position, id LIMIT 1) WHERE items.id IN ({','.join('?' * len(ids))})", ids)}
    maker = fields.with_role(field_list, "subtitle")
    by = str(maker["id"]) if maker else ""
    format = next((str(f["id"]) for f in field_list if f["lookup_key"] == "format"), "")
    return {item["id"]: spines.spine(item["title"], item["custom"].get(by), photos.get(item["id"]), item["custom"].get(format)) for item in items}


# ---------- Settings ----------

def settings_page(request, db, user, collection, **values):
    count = db.execute("SELECT count(*) FROM items WHERE collection_id = ?", (collection["id"],)).fetchone()[0]
    hidden = fields.load(db, collection["id"], hidden=True)
    for f in hidden:
        f["used"] = db.execute("SELECT count(*) FROM items, json_each(custom) j WHERE collection_id = ? AND j.key = ?",
                               (collection["id"], str(f["id"]))).fetchone()[0]
    shared_with = db.execute("SELECT users.*, permission FROM shares JOIN users ON users.id = user_id WHERE collection_id = ? ORDER BY fold(display_name)",
                             (collection["id"],)).fetchall()
    already = {person["id"] for person in shared_with}
    could_share = [person for person in people.known_to(db, user["id"]) if person["active"] and person["id"] not in already]
    return render(request, "collection_settings.html", db, user, collection=collection, count=count, hidden=hidden,
                  shared_with=shared_with, could_share=could_share, people_open=people.open_to_all(db),
                  fields=fields.load(db, collection["id"]), SHAPES=SHAPES, LOOKS=LOOKS, PICK_EVENTS=PICK_EVENTS, KINDS=inking.KINDS,
                  ROLE_TYPES=fields.ROLE_TYPES, SOURCES=SOURCES, source=SOURCES.get(collection["lookup"]), **values)


@router.get("/collections/{collection_id}/settings")
def settings(request: Request, db: DB, user: User, collection_id: int):
    return settings_page(request, db, user, permissions.collection(db, user, collection_id))


@router.post("/collections/{collection_id}/settings")
def save_settings(request: Request, db: DB, user: User, collection_id: int, form: Form):
    collection = permissions.collection(db, user, collection_id)
    name, title_label = str(form.get("name", "")).strip()[:80], str(form.get("title_label", "")).strip()[:40]
    if not name or not title_label:
        return settings_page(request, db, user, collection, status=422, error="The name and title label can't be blank.")
    shape = form.get("cover_shape") if form.get("cover_shape") in SHAPES else collection["cover_shape"]
    look = form.get("look") if form.get("look") in LOOKS else collection["look"]
    event = form.get("pick_event") if form.get("pick_event") in PICK_EVENTS else collection["pick_event"]
    lookup = (form["lookup"] if form["lookup"] in SOURCES else None) if "lookup" in form else collection["lookup"]
    holds = (form["holds"] if form["holds"] in inking.KINDS else None) if "holds" in form else collection["holds"]
    db.execute("UPDATE collections SET name = ?, title_label = ?, cover_shape = ?, look = ?, pick_event = ?, lookup = ?, holds = ? WHERE id = ?",
               (name, title_label, shape, look, event, lookup, holds, collection_id))
    return go(f"/collections/{collection_id}/settings")


@router.post("/collections/{collection_id}/delete")
def delete_collection(request: Request, db: DB, user: User, collection_id: int, form: Form, after: BackgroundTasks):
    collection = permissions.collection(db, user, collection_id)
    if str(form.get("confirm", "")).strip() != collection["name"]:
        return settings_page(request, db, user, collection, status=422, error="Nothing was deleted. The name you typed doesn't match.")
    names = db.execute("SELECT images.name FROM images JOIN items ON items.id = item_id WHERE collection_id = ?", (collection_id,))
    after.add_task(images.delete, [row["name"] for row in names])   # runs once the change is saved
    db.execute("DELETE FROM collections WHERE id = ?", (collection_id,))
    return go("/")


# ---------- Fields ----------

def clean_options(options):
    """Trims the choices and drops blanks and repeats, keeping their order."""
    return list(dict.fromkeys(o.strip()[:100] for o in options if o.strip()))


@router.post("/collections/{collection_id}/fields")
def add_field(request: Request, db: DB, user: User, collection_id: int, form: Form):
    collection = permissions.collection(db, user, collection_id)
    label, kind = str(form.get("label", "")).strip()[:60], form.get("type")
    options = clean_options(str(form.get("options", "")).splitlines()) if kind == "dropdown" else []
    error = "Give the field a label." if not label else "Choose a type." if kind not in fields.TYPES else \
        "Add at least one choice for the dropdown." if kind == "dropdown" and not options else None
    if error:
        return settings_page(request, db, user, collection, status=422, error=error)
    db.execute("""INSERT INTO fields (collection_id, label, type, options, position)
                  VALUES (?, ?, ?, ?, (SELECT coalesce(max(position), 0) + 1 FROM fields WHERE collection_id = ?))""",
               (collection_id, label, kind, json.dumps(options), collection_id))
    return go(f"/collections/{collection_id}/settings#fields")


@router.post("/fields/{field_id}")
def save_field(request: Request, db: DB, user: User, field_id: int, form: Form):
    field = fields.as_field(permissions.field(db, user, field_id))
    collection_id = field["collection_id"]
    label, options, pick_value = str(form.get("label", "")).strip()[:60], field["options"], None
    error = None if label else "The label can't be blank."
    if field["type"] == "dropdown":
        # Each choice is sent with its old name, so a renamed choice is renamed on every item too.
        renames = {old: str(new).strip()[:100] for old, new in zip(field["options"], form.getlist("option"))}
        options = clean_options([*(renames.get(o, o) for o in field["options"]), *str(form.get("more", "")).splitlines()])
        if not options:
            error = "A dropdown needs at least one choice."
        elif len({n for n in renames.values() if n}) < len([n for n in renames.values() if n]):
            error = "Two choices have the same name."
    if error:
        return settings_page(request, db, user, permissions.collection(db, user, collection_id), status=422, error=error)

    role = form.get("role") if field["type"] in fields.ROLE_TYPES.get(str(form.get("role")), ()) else None
    if field["type"] == "dropdown":
        changed = {old: new for old, new in renames.items() if new and new != old}
        if changed:
            shelves.rename_choices(db, collection_id, field_id, changed)
            # One pass, so swapping two names works.
            for row in db.execute("SELECT id, custom FROM items WHERE collection_id = ?", (collection_id,)).fetchall():
                custom = json.loads(row["custom"])
                if custom.get(str(field_id)) in changed:
                    custom[str(field_id)] = changed[custom[str(field_id)]]
                    db.execute("UPDATE items SET custom = ? WHERE id = ?", (json.dumps(custom), row["id"]))
        if role == "status":
            wanted = str(form.get("pick_value", ""))
            wanted = changed.get(wanted, wanted)
            pick_value = wanted if wanted in options else None
    lookup_key = field["lookup_key"]
    if "lookup_key" in form:
        source = SOURCES.get(permissions.collection(db, user, collection_id)["lookup"])
        lookup_key = form["lookup_key"] if source and form["lookup_key"] in source.FACTS else None
    if role:   # only one field can have each role
        db.execute("UPDATE fields SET role = NULL, pick_value = NULL WHERE collection_id = ? AND role = ?", (collection_id, role))
    db.execute("UPDATE fields SET label = ?, options = ?, required = ?, role = ?, pick_value = ?, lookup_key = ? WHERE id = ?",
               (label, json.dumps(options), bool(form.get("required")), role, pick_value, lookup_key, field_id))
    return go(f"/collections/{collection_id}/settings#field-{field_id}")


@router.post("/fields/{field_id}/move")
def move_field(db: DB, user: User, field_id: int, form: Form):
    field = permissions.field(db, user, field_id)
    order = [f["id"] for f in fields.load(db, field["collection_id"])]
    if field_id in order:
        at = order.index(field_id)
        order.insert(max(0, at + (-1 if form.get("to") == "up" else 1)), order.pop(at))
        db.executemany("UPDATE fields SET position = ? WHERE id = ?", [(n, i) for n, i in enumerate(order, start=1)])
    return go(f"/collections/{field['collection_id']}/settings#field-{field_id}")


@router.post("/fields/{field_id}/hidden")
def hide_field(db: DB, user: User, field_id: int, form: Form):
    """Hiding keeps every value, so showing the field again brings them back."""
    field = permissions.field(db, user, field_id)
    db.execute("UPDATE fields SET hidden = ? WHERE id = ?", (form.get("hidden") == "1", field_id))
    return go(f"/collections/{field['collection_id']}/settings#fields")


@router.post("/fields/{field_id}/delete")
def delete_field(db: DB, user: User, field_id: int):
    field = permissions.field(db, user, field_id)
    if not field["hidden"]:
        raise HTTPException(409, "Hide the field first. Then you can delete it and its values.")
    shelves.delete_field(db, field)
    return go(f"/collections/{field['collection_id']}/settings#fields")
