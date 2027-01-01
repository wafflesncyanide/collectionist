"""Items and their photos."""
import json
import re

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import FileResponse, Response

from app import config, coverart, discogs, facts, fields, images, inking, openlibrary, pencompanion, permissions, search, shelves
from app.auth import User
from app.db import DB
from app.facts import LookupFailed
from app.pages import as_data, Form, go, render
from app.routes.lookup import SOURCES, source_of
from app.routes.wishlist import gifts_seen_by

router = APIRouter()


def fields_for(db, collection_id, wanted):
    """The collection's fields. Only the title is needed for something on the wishlist."""
    return [{**f, "required": f["required"] and not wanted} for f in fields.load(db, collection_id)]


def read_form(form, collection, field_list, old_custom):
    """Checks the item form. Returns the values to save and any error messages, by input name."""
    errors, custom = {}, dict(old_custom)   # starts from the old values, so hidden fields keep theirs
    text = lambda name: str(form.get(name, "")).strip()

    for f in field_list:
        key = str(f["id"])
        try:
            value = fields.parse(f, text(f"f{key}"), old_custom.get(key))
            custom.pop(key, None)
            if value is not None:
                custom[key] = value
        except ValueError as error:
            errors[f"f{key}"] = str(error)

    title = text("title")
    if not 1 <= len(title) <= 300:
        errors["title"] = f"Enter the {collection['title_label'].lower()}, up to 300 characters."
    price = quantity = acquired = None
    try:
        price = fields.parse({"type": "number", "required": False}, text("price").lstrip("$"))
        price = None if price is None else round(price * 100)
        if price is not None and price < 0:
            raise ValueError
    except ValueError:
        errors["price"] = "Enter a price, such as 12.50."
    try:
        acquired = fields.parse({"type": "date", "required": False}, text("acquired"))
    except ValueError as error:
        errors["acquired"] = str(error)
    if re.fullmatch(r"\d{1,6}", text("quantity") or "1", re.ASCII):
        quantity = int(text("quantity") or 1)
    else:
        errors["quantity"] = "Enter a whole number."
    values = {"title": title, "notes": text("notes")[:20000], "price_cents": price, "acquired": acquired,
              "quantity": quantity, "custom": json.dumps(custom)}
    return values, errors


def set_tags(db, owner_id, item_id, text):
    """Tags belong to the collection's owner, whoever types them."""
    names = list(dict.fromkeys(t.strip()[:50] for t in text.split(",") if t.strip()))
    db.execute("DELETE FROM item_tags WHERE item_id = ?", (item_id,))
    for name in names:
        db.execute("INSERT OR IGNORE INTO tags (owner_id, name) VALUES (?, ?)", (owner_id, name))
        db.execute("INSERT OR IGNORE INTO item_tags SELECT ?, id FROM tags WHERE owner_id = ? AND name = ?",
                   (item_id, owner_id, name))


def save_tags(db, owner_id, item_id, text):
    set_tags(db, owner_id, item_id, text)
    remove_unused_tags(db, owner_id)


def remove_unused_tags(db, owner_id):
    db.execute("""DELETE FROM tags WHERE owner_id = ? AND id NOT IN (SELECT tag_id FROM item_tags)
                  AND id NOT IN (SELECT value FROM json_each(?))""", (owner_id, json.dumps(shelves.tags_in_use(db, owner_id))))


def tags_of(db, item_id):
    return db.execute("SELECT tags.* FROM tags JOIN item_tags ON tag_id = tags.id WHERE item_id = ? ORDER BY name", (item_id,)).fetchall()


def photos_of(db, item_id):
    return db.execute("SELECT * FROM images WHERE item_id = ? ORDER BY position, id", (item_id,)).fetchall()


def form_page(request, db, user, collection, item=None, typed=None, errors=None, status=200, wanted=False, **values):
    wanted = item["wanted"] if item else wanted
    field_list = fields_for(db, collection["id"], wanted)
    if typed is None and item:   # fill the form from the saved item
        typed = {"title": item["title"], "notes": item["notes"], "acquired": item["acquired"] or "", "quantity": item["quantity"],
                 "price": "" if item["price_cents"] is None else f"{item['price_cents'] / 100:.2f}",
                 "tags": ", ".join(t["name"] for t in tags_of(db, item["id"]))}
        for f in field_list:
            value = item["custom"].get(str(f["id"]))
            typed[f"f{f['id']}"] = "" if value is None or value is False else str(value)
    return render(request, "item_form.html", db, user, status=status, collection=collection, fields=field_list,
                  source=SOURCES.get(collection["lookup"]), item=item, wanted=wanted, typed=typed or {}, errors=errors or {}, KINDS=images.KINDS, **values)


def add_photos(db, item_id, form):
    """Adds any photos in the form. Returns a message if one couldn't be used."""
    for upload in form.getlist("photos"):
        if getattr(upload, "filename", ""):
            try:
                images.add(db, item_id, upload.file.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1), form.get("kind"))
            except images.BadImage as error:
                return f"{upload.filename}: {error}"


def find_archive_cover(source_id):
    """Returns (place, small picture to show). The place says where to get the full-size cover."""
    if source_of(source_id) == "openlibrary":
        book = openlibrary.details(source_id)
        if not book["cover"]:
            raise LookupFailed("Open Library has no cover for this book.")
        return book["cover"], book["picture"]
    place, small = coverart.find(source_id, discogs.details(source_id))
    return place, as_data(small)


def is_other_edition(place):
    return coverart.other_edition(place) or openlibrary.other_edition(place)


def add_archive_cover(db, item_id, place):
    """Saves a cover after any photos of your own, so yours show first. Returns a message if it couldn't."""
    is_book = openlibrary.is_place(place)
    source = ("Open Library" if is_book else "Cover Art Archive") + (" (another edition)" if is_other_edition(place) else "")
    try:
        images.add(db, item_id, openlibrary.cover(place) if is_book else coverart.full(place), "cover", source=source)
    except (coverart.NoCover, LookupFailed, images.BadImage) as error:
        return str(error)


@router.get("/collections/{collection_id}/items/new")
def new_item(request: Request, db: DB, user: User, collection_id: int, release: str = "", isbn: str = "", wanted: bool = False, ink: str = "", brand: str = "", color: str = ""):
    """`release` is the ID of a Discogs release or an Open Library edition. `isbn` is your own, if that edition isn't yours.
    `ink`, `brand` and `color` are an ink that was looked up. Its site can't be asked for just one, so the address carries them."""
    collection = permissions.collection(db, user, collection_id, "edit")
    if collection["holds"] == "inks" and ink:
        typed = {"title": ink[:300], "found_ink": "1", **pencompanion.fill(fields.load(db, collection_id), brand[:300], color)}
        return form_page(request, db, user, collection, wanted=wanted, typed=typed)
    source = SOURCES.get(collection["lookup"])
    isbn = openlibrary.isbn13(isbn) if source is openlibrary else ""
    if not (source and source.ID.fullmatch(release)):
        return form_page(request, db, user, collection, wanted=wanted, typed=facts.fill(fields.load(db, collection_id), {"isbn": isbn}))
    # Fill in what's known. Nothing is saved until the form is sent.
    try:
        found = source.details(release)
        if isbn:
            found = openlibrary.as_edition(found, isbn)
    except LookupFailed as error:
        return form_page(request, db, user, collection, wanted=wanted, error=f"{error} You can type the details in below.")
    typed = {"title": found["title"], "source_id": release, **facts.fill(fields.load(db, collection_id), found["facts"])}
    # Open Library says straight away which cover is right. For records it has to be looked for.
    return form_page(request, db, user, collection, wanted=wanted, typed=typed, picture=found["picture"], place=found.get("cover"),
                     other_edition=is_other_edition(found.get("cover") or ""), find_cover=source is discogs and coverart.ready())


@router.post("/collections/{collection_id}/items")
def create_item(request: Request, db: DB, user: User, collection_id: int, form: Form):
    collection = permissions.collection(db, user, collection_id, "edit")
    wanted = form.get("wanted") == "1"
    values, errors = read_form(form, collection, fields_for(db, collection_id, wanted), {})
    if errors:
        return form_page(request, db, user, collection, wanted=wanted, typed=form, errors=errors, status=422)
    source_id = str(form.get("source_id", ""))
    if not collection["lookup"] or source_of(source_id) != collection["lookup"]:
        source_id = None
    item_id = db.execute("""INSERT INTO items (collection_id, title, notes, price_cents, acquired, quantity, custom, source_id, wanted)
                            VALUES (:collection_id, :title, :notes, :price_cents, :acquired, :quantity, :custom, :source_id, :wanted)""",
                         {**values, "collection_id": collection_id, "source_id": source_id, "wanted": wanted}).lastrowid
    save_tags(db, collection["owner_id"], item_id, str(form.get("tags", "")))
    if problem := add_photos(db, item_id, form):   # the item is still saved
        return item_page(request, db, user, item_id, error=f"Saved, but without this photo. {problem}")
    if place := str(form.get("cover", "")):
        if problem := add_archive_cover(db, item_id, place):
            return item_page(request, db, user, item_id, error=f"Saved, but without a cover. {problem}")
    if form.get("another"):
        return go(f"/collections/{collection_id}/{'lookup?' if source_id else 'find-ink?' if form.get('found_ink') and collection['holds'] == 'inks' else f'items/new?added={item_id}&'}wanted={int(wanted)}")
    return go(f"/collections/{collection_id}/wishlist" if wanted else f"/items/{item_id}")


def item_page(request, db, user, item_id, **values):
    item = search.as_item(permissions.item(db, user, item_id, "view"))
    collection = permissions.collection(db, user, item["collection_id"], "wishlist")
    if not collection["can_edit"]:
        item["price_cents"] = None   # what things cost is for the owner and editors
    field_list = fields.load(db, collection["id"])
    history = db.execute("SELECT * FROM activity WHERE item_id = ? ORDER BY id DESC LIMIT 20", (item_id,)).fetchall()
    return render(request, "item.html", db, user, item=item, collection=collection, fields=field_list, history=history,
                  gifts=gifts_seen_by(db, user, collection) if item["wanted"] else {},
                  links=inking.history(db, user, item_id), today=inking.today(),
                  inks=inking.everything(db, user, "inks") if collection["holds"] == "pens" and collection["can_edit"] else [],
                  tags=tags_of(db, item_id), photos=photos_of(db, item_id), KINDS=images.KINDS,
                  shelves=shelves.load(db, collection["id"], "manual"),
                  on_shelves=[r["shelf_id"] for r in db.execute("SELECT shelf_id FROM shelf_items WHERE item_id = ?", (item_id,))],
                  source=source_of(item["source_id"]), covers_on=source_of(item["source_id"]) == "openlibrary" or coverart.ready(),
                  subtitle=fields.with_role(field_list, "subtitle"), color=fields.with_role(field_list, "color"), **values)


@router.get("/items/{item_id}")
def show_item(request: Request, db: DB, user: User, item_id: int):
    return item_page(request, db, user, item_id)


@router.get("/items/{item_id}/edit")
def edit_item(request: Request, db: DB, user: User, item_id: int):
    item = search.as_item(permissions.item(db, user, item_id, "edit"))
    return form_page(request, db, user, permissions.collection(db, user, item["collection_id"], "edit"), item)


@router.post("/items/{item_id}")
def save_item(request: Request, db: DB, user: User, item_id: int, form: Form):
    item = search.as_item(permissions.item(db, user, item_id, "edit"))
    collection = permissions.collection(db, user, item["collection_id"], "edit")
    values, errors = read_form(form, collection, fields_for(db, collection["id"], item["wanted"]), item["custom"])
    if errors:
        return form_page(request, db, user, collection, item, typed=form, errors=errors, status=422)
    db.execute("""UPDATE items SET title = :title, notes = :notes, price_cents = :price_cents, acquired = :acquired,
                  quantity = :quantity, custom = :custom, updated_at = CURRENT_TIMESTAMP WHERE id = :id""", {**values, "id": item_id})
    save_tags(db, collection["owner_id"], item_id, str(form.get("tags", "")))
    return go(f"/items/{item_id}")


@router.post("/items/{item_id}/delete")
def delete_item(db: DB, user: User, item_id: int, after: BackgroundTasks):
    item = permissions.item(db, user, item_id, "edit")
    after.add_task(images.delete, [photo["name"] for photo in photos_of(db, item_id)])   # runs once the change is saved
    db.execute("DELETE FROM items WHERE id = ?", (item_id,))
    remove_unused_tags(db, permissions.collection(db, user, item["collection_id"], "edit")["owner_id"])
    return go(f"/collections/{item['collection_id']}{'/wishlist' if item['wanted'] else ''}")


# ---------- Photos ----------

@router.post("/items/{item_id}/photos")
def upload_photos(request: Request, db: DB, user: User, item_id: int, form: Form):
    permissions.item(db, user, item_id, "edit")
    if problem := add_photos(db, item_id, form):
        return item_page(request, db, user, item_id, status=422, error=problem)
    return go(f"/items/{item_id}")


@router.post("/items/{item_id}/find-cover")
def find_cover(request: Request, db: DB, user: User, item_id: int, form: Form):
    """For records added without a cover. One from another edition is shown first, then sent back here as `cover`."""
    item = permissions.item(db, user, item_id, "edit")
    if not item["source_id"]:
        raise HTTPException(404)
    if any(photo["source"] for photo in photos_of(db, item_id)):
        return go(f"/items/{item_id}")
    place = str(form.get("cover", ""))
    if not place:
        try:
            place, picture = find_archive_cover(item["source_id"])
        except (coverart.NoCover, LookupFailed) as error:
            return item_page(request, db, user, item_id, status=422, error=str(error))
        if is_other_edition(place):
            return item_page(request, db, user, item_id, offer={"place": place, "picture": picture})
    if problem := add_archive_cover(db, item_id, place):
        return item_page(request, db, user, item_id, status=422, error=problem)
    return go(f"/items/{item_id}")


@router.get("/images/{image_id}")
def show_image(request: Request, db: DB, user: User, image_id: int, size: str = "full"):
    image = permissions.image(db, user, image_id, "view")
    small = size == "small"
    file = images.path(image["name"], small=small)
    if not file.exists():
        raise HTTPException(404)
    # A photo never changes once saved, so the owner's browser may keep it. Anyone else's asks here each time,
    # so photos stop showing as soon as sharing does. "Not modified" saves sending the same photo again.
    if permissions.collection(db, user, image["collection_id"], "wishlist")["access"] == "owner":
        return FileResponse(file, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
    headers = {"Cache-Control": "private, no-cache", "ETag": f'"{image["name"]}{"-small" if small else ""}"'}
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    return FileResponse(file, media_type="image/jpeg", headers=headers)


@router.post("/images/{image_id}/first")
def make_cover(db: DB, user: User, image_id: int):
    image = permissions.image(db, user, image_id, "edit")
    db.execute("UPDATE images SET position = (SELECT min(position) - 1 FROM images WHERE item_id = ?) WHERE id = ?",
               (image["item_id"], image_id))
    return go(f"/items/{image['item_id']}")


@router.post("/images/{image_id}/delete")
def delete_image(db: DB, user: User, image_id: int, after: BackgroundTasks):
    image = permissions.image(db, user, image_id, "edit")
    after.add_task(images.delete, [image["name"]])
    db.execute("DELETE FROM images WHERE id = ?", (image_id,))
    return go(f"/items/{image['item_id']}")
