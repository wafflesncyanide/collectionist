"""Moving a collection in and out as a CSV file.

Importing has three steps: the file is uploaded and kept, a page shows what would happen, then it happens.
"""
import hashlib
import json
import re
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response

from app import csvfile, fields, images, permissions
from app.auth import User
from app.db import DB
from app.pages import Form, go, render
from app.routes.bookcovers import waiting
from app.routes.items import read_form, remove_unused_tags, set_tags

router = APIRouter()
ADD = "__add"
MOST_NEW_CHOICES = 50
BUILT_IN = [("acquired", "Date acquired", "date"), ("price", "Price", "price"), ("quantity", "Quantity", "quantity"),
            ("tags", "Tags", "tags"), ("notes", "Notes", "text")]
# Other names for the starter fields, as used by other sites' exports. Better ones first.
ALSO = {"isbn": ["isbn13", "isbn"], "rating": ["myrating"], "readstatus": ["exclusiveshelf", "status"], "format": ["binding"],
        "tags": ["bookshelves"], "notes": ["myreview", "collectionnotes", "comment", "comments"], "catalognumber": ["catalog", "catno"],
        "pressingyear": ["released", "year"], "mediacondition": ["collectionmediacondition"],
        "sleevecondition": ["collectionsleevecondition"], "title": ["name"], "album": ["title"], "name": ["title"], "model": ["name"]}
SAME_CHOICE = {"read": "finished", "toread": "unread", "currentlyreading": "reading"}


def plain(text):
    return re.sub(r"[\W_]+", "", text.casefold())


# ---------- Export ----------

def imports_page(request, db, user, collection, **values):
    past = db.execute("""SELECT imports.*, count(items.id) AS n FROM imports JOIN items ON import_id = imports.id
                         WHERE imports.collection_id = ? GROUP BY imports.id ORDER BY imports.id DESC""", (collection["id"],)).fetchall()
    count = db.execute("SELECT count(*) FROM items WHERE collection_id = ? AND NOT wanted", (collection["id"],)).fetchone()[0]
    return render(request, "transfer.html", db, user, collection=collection, count=count, past=past,
                  need_covers=len(waiting(db, collection)), **values)


@router.get("/collections/{collection_id}/csv")
def show_page(request: Request, db: DB, user: User, collection_id: int, done: int = 0):
    return imports_page(request, db, user, permissions.collection(db, user, collection_id), done=done)


@router.get("/collections/{collection_id}/export")
def export(db: DB, user: User, collection_id: int):
    collection = permissions.collection(db, user, collection_id)
    field_list = fields.load(db, collection_id)
    names = [collection["title_label"], *(f["label"] for f in field_list), *(label for _, label, _ in BUILT_IN)]

    def cell(field, value):
        if value is None:
            return ""
        if field["type"] == "checkbox":
            return "Yes" if value else "No"
        return value if field["type"] in ("number", "rating") else csvfile.guard(str(value))

    rows = []
    for item in db.execute("""SELECT items.*, (SELECT group_concat(name, ', ') FROM (SELECT name FROM tags JOIN item_tags ON tag_id = tags.id
                              WHERE item_id = items.id ORDER BY name)) AS tags FROM items WHERE collection_id = ? AND NOT wanted ORDER BY fold(title), id""",
                           (collection_id,)):
        custom = json.loads(item["custom"])
        rows.append([csvfile.guard(item["title"]), *(cell(f, custom.get(str(f["id"]))) for f in field_list), item["acquired"] or "",
                     "" if item["price_cents"] is None else f"{item['price_cents'] / 100:.2f}", item["quantity"],
                     csvfile.guard(item["tags"] or ""), csvfile.guard(item["notes"])])
    name = quote(f"{collection['name']} {date.today()}.csv", safe="")
    return Response(csvfile.write(names, rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})


# ---------- Import ----------

@router.post("/collections/{collection_id}/import")
def upload(request: Request, db: DB, user: User, collection_id: int, form: Form):
    collection = permissions.collection(db, user, collection_id)
    file = form.get("file")
    try:
        if not getattr(file, "filename", ""):
            raise csvfile.BadFile("Choose a CSV file first.")
        text = csvfile.decode(file.file.read(csvfile.MAX_BYTES + 1))
        csvfile.read(text)
    except csvfile.BadFile as error:
        return imports_page(request, db, user, collection, status=422, error=str(error))
    db.execute("DELETE FROM imports WHERE collection_id = ? AND finished_at IS NULL", (collection_id,))   # one at a time
    import_id = db.execute("INSERT INTO imports (collection_id, file_name, content) VALUES (?, ?, ?)",
                           (collection_id, file.filename[:200], text)).lastrowid
    return go(f"/imports/{import_id}")


def places(collection, field_list):
    """Everywhere a column can go, as (key, label, type)."""
    return [("title", collection["title_label"], "title"), *((f"f{f['id']}", f["label"], f["type"]) for f in field_list), *BUILT_IN]


def guess(names, targets):
    """Matches columns to fields by name. Returns a target, or "", for each column."""
    found, simple = [""] * len(names), [plain(n) for n in names]
    also = lambda label: ALSO.get(plain(label), [])
    # ISBN is the one name where another column is better than the one that matches exactly.
    for wanted in (lambda label: also(label) if plain(label) == "isbn" else [plain(label)], also):
        for key, label, _ in targets:
            if key not in found:
                at = next((simple.index(w) for w in wanted(label) if w in simple and not found[simple.index(w)]), None)
                if at is not None:
                    found[at] = key
    return found


def match_choice(text, options):
    """The choice this means, or None. "Near Mint (NM or M-)" matches "Near mint"."""
    text = text[:200]   # choices are never longer, and the pattern below is slow on long text
    known = {plain(o): o for o in options}
    short = plain(re.sub(r"\(.*?\)", "", text))
    return known.get(plain(text)) or known.get(short) or known.get(SAME_CHOICE.get(short))


def make_plan(db, collection, record, form):
    """Works out what importing would do. Changes nothing. `form` is empty the first time."""
    names, rows = csvfile.read(record["content"])
    # Something missing from an old list shouldn't stop it being imported.
    field_list = [{**f, "required": False} for f in fields.load(db, collection["id"])]
    targets = places(collection, field_list)
    kinds = {key: kind for key, _, kind in targets}
    guessed = guess(names, targets)
    chosen = [str(form.get(f"c{n}", guessed[n])) for n in range(len(names))]
    chosen = [c if c in kinds or c == "new" else "" for c in chosen]
    plan = {"names": names, "targets": targets, "chosen": chosen, "error": None, "count": len(rows), "add": [], "have": [], "problems": [],
            "examples": [next((row[n] for _, row in rows if row[n]), "") for n in range(len(names))],
            "again": form.get("again") == "add", "choices": {}, "options": {}}

    # A date like 3/4/2026 can be read two ways. A first number above 12 settles it.
    shorts = [m for n, c in enumerate(chosen) if kinds.get(c) == "date" for _, row in rows if (m := csvfile.SHORT_DATE.match(row[n]))]
    day_first = form["dates"] == "day" if "dates" in form else any(int(m[1]) > 12 for m in shorts)
    plan["dates"] = ("day" if day_first else "month") if shorts else None

    labels = {key: label for key, label, _ in targets}
    for key in dict.fromkeys(c for c in chosen if c and c != "new"):
        if chosen.count(key) > 1:
            plan["error"] = f"More than one column is set to {labels[key]}. Choose one of them."
    if "title" not in chosen:
        plan["error"] = f"Choose which column holds the {collection['title_label'].lower()}."

    # Dropdown values that aren't in the list yet: add them, use another choice, or leave them blank.
    by_key = {f"f{f['id']}": f for f in field_list}
    meanings = {}
    for n, key in enumerate(chosen):
        if kinds.get(key) != "dropdown":
            continue
        field = by_key[key]
        meanings[n], unknown, options = {}, [], list(field["options"])
        for value in dict.fromkeys(row[n] for _, row in rows if row[n]):
            if known := match_choice(value, options):
                meanings[n][value] = known
                if plain(value) == plain(known):
                    continue
            wanted = str(form.get(f"v{n}:{value}", known or ADD))
            wanted = wanted if wanted in (*options, ADD, "") else ADD
            unknown.append((value, wanted))
            meanings[n][value] = value[:100] if wanted == ADD else wanted
            if wanted == ADD:
                field["options"] = list(dict.fromkeys([*field["options"], value[:100]]))
        if len(unknown) > MOST_NEW_CHOICES:
            plan["error"] = f"{names[n]} has too many different values for {field['label']}. Put it somewhere else, such as a new text field."
        elif unknown:
            plan["choices"][n] = unknown
        plan["options"][n] = options
    plan["new_fields"] = {f"new{n}": names[n] for n, c in enumerate(chosen) if c == "new"}
    plan["grown"] = [by_key[c] for n, c in enumerate(chosen) if any(w == ADD for _, w in plan["choices"].get(n, []))]
    seen = json.dumps([chosen, plan["dates"], plan["again"], [plan["choices"].get(n) for n in range(len(names))]])
    plan["seen"] = hashlib.sha256(seen.encode()).hexdigest()
    if plan["error"]:
        return plan

    all_fields = field_list + [{"id": key, "label": label, "type": "text", "options": [], "required": False} for key, label in plan["new_fields"].items()]
    existing = {}
    for item in db.execute("SELECT title, custom FROM items WHERE collection_id = ? AND NOT wanted", (collection["id"],)):
        existing.setdefault(item["title"].casefold(), []).append(json.loads(item["custom"]))
    compared = [c[1:] for c in chosen if kinds.get(c) in ("text", "number") and c.startswith("f")]

    def have(title, custom):
        """The same title, and no text or number that says it's a different one, such as another author."""
        differs = lambda old: any(k in old and k in custom and str(old[k]).casefold() != str(custom[k]).casefold() for k in compared)
        return any(not differs(old) for old in existing.get(title.casefold(), []))

    labels |= {f"f{key}": label for key, label in plan["new_fields"].items()}
    for number, row in rows:
        typed = {}
        for n, key in enumerate(chosen):
            if key == "new":
                typed[f"fnew{n}"] = row[n]
            elif key:
                typed[key] = meanings[n].get(row[n], "") if n in meanings else csvfile.tidy(kinds[key], row[n], day_first)
        values, errors = read_form(typed, collection, all_fields, {})
        if "title" in errors:
            plan["problems"].append((number, f"{errors['title']} This row will be skipped."))
            continue
        custom = json.loads(values["custom"])
        if not plan["again"] and have(values["title"], custom):
            plan["have"].append(values["title"])
            continue
        for key, message in errors.items():
            plan["problems"].append((number, f"{values['title']}: {labels[key]} is “{typed[key][:60]}”. {message} It will be left blank."))
        if values["quantity"] is None:
            values["quantity"] = 1
        plan["add"].append({**values, "custom": custom, "tags": typed.get("tags", "")})
    plan["columns"] = [(key, labels[key]) for key in typed if key != "title"]
    plan["fields"] = {f"f{f['id']}": f for f in all_fields}
    return plan


def plan_page(request, db, user, collection, record, plan, **values):
    return render(request, "import.html", db, user, collection=collection, record=record, plan=plan, ADD=ADD, **values)


@router.get("/imports/{import_id}")
def review(request: Request, db: DB, user: User, import_id: int):
    record = permissions.csv_import(db, user, import_id)
    if record["finished_at"]:
        return go(f"/collections/{record['collection_id']}/csv")
    collection = permissions.collection(db, user, record["collection_id"])
    return plan_page(request, db, user, collection, record, make_plan(db, collection, record, {}))


@router.post("/imports/{import_id}")
def run(request: Request, db: DB, user: User, import_id: int, form: Form):
    """Shows the preview again, or imports if nothing has been changed since the last preview."""
    record = permissions.csv_import(db, user, import_id)
    collection = permissions.collection(db, user, record["collection_id"])
    done = go(f"/collections/{collection['id']}/csv?done={import_id}")
    if record["finished_at"]:
        return done
    plan = make_plan(db, collection, record, form)
    if form.get("do") != "import" or plan["error"] or not plan["add"]:
        return plan_page(request, db, user, collection, record, plan)
    if form.get("seen") != plan["seen"]:
        return plan_page(request, db, user, collection, record, plan, changed=True)
    # Only the first of two quick clicks gets past here.
    if not db.execute("UPDATE imports SET finished_at = CURRENT_TIMESTAMP, content = '' WHERE id = ? AND finished_at IS NULL", (import_id,)).rowcount:
        return done

    for field in plan["grown"]:
        db.execute("UPDATE fields SET options = ? WHERE id = ?", (json.dumps(field["options"]), field["id"]))
    made = {}
    for key, label in plan["new_fields"].items():
        made[key] = str(db.execute("""INSERT INTO fields (collection_id, label, type, position)
            VALUES (?, ?, 'text', (SELECT coalesce(max(position), 0) + 1 FROM fields WHERE collection_id = ?))""",
            (collection["id"], label, collection["id"])).lastrowid)
    for item in plan["add"]:
        custom = json.dumps({made.get(k, k): v for k, v in item["custom"].items()})
        item_id = db.execute("""INSERT INTO items (collection_id, title, notes, price_cents, acquired, quantity, custom, import_id)
                                VALUES (:collection_id, :title, :notes, :price_cents, :acquired, :quantity, :custom, :import_id)""",
                             {**item, "custom": custom, "collection_id": collection["id"], "import_id": import_id}).lastrowid
        set_tags(db, collection["owner_id"], item_id, item["tags"])
    return done


@router.post("/imports/{import_id}/undo")
def undo(db: DB, user: User, import_id: int, after: BackgroundTasks):
    """Deletes what an import added. Fields and choices it made are kept, as other items may use them by now."""
    record = permissions.csv_import(db, user, import_id)
    if not record["finished_at"]:
        raise HTTPException(409, "That file hasn't been imported.")
    photos = db.execute("SELECT name FROM images JOIN items ON items.id = item_id WHERE import_id = ?", (import_id,)).fetchall()
    after.add_task(images.delete, [photo["name"] for photo in photos])
    db.execute("DELETE FROM items WHERE import_id = ?", (import_id,))
    db.execute("DELETE FROM imports WHERE id = ?", (import_id,))
    remove_unused_tags(db, user["id"])   # only the owner gets this far
    return go(f"/collections/{record['collection_id']}/csv")
