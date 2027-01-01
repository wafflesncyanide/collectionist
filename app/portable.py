"""Collections in a form that means the same on every computer, for syncing.

Row IDs differ between databases, so everything here goes by its permanent ID (see 017_sync.sql). Each thing is one flat
"doc", because syncing compares docs one key at a time. Blank values are left out. An item's doc also holds its:

    f:<field>         value of one of the collection's own fields
    activity:<id>     [event, status before, moment]
    ink:<id>          [the ink's ID, day started, day ended]
    photo:<id>        [file name, kind, where it came from]. The pictures themselves are sent separately
    photos            their IDs, in order
    tags              a list of names

What arrives from another computer gets the same checks as what people type, because it's no more to be trusted.
"""
import json
import re
from datetime import date, datetime
from urllib.parse import parse_qsl, urlencode

from app import fields, images, shelves
from app.inking import KINDS as HOLDS
from app.routes.collections import LOOKS, PICK_EVENTS, SHAPES
from app.routes.items import remove_unused_tags, set_tags
from app.routes.lookup import SOURCES, source_of

UID = re.compile(r"[0-9a-f-]{32,36}")
COLLECTION = ("name", "title_label", "cover_shape", "look", "pick_event", "lookup", "holds", "wants_name", "created_at")
FIELD = ("label", "type", "options", "position", "required", "hidden", "role", "pick_value", "lookup_key")
ITEM = ("title", "notes", "price_cents", "acquired", "quantity", "wanted", "source_id", "created_at")
FIELD_KEY = re.compile(r"f(\d+)(_min|_max)?")
EVENTS = ("picked", "started", "finished", "played", "inked")


class Bad(Exception):
    """Something that can't be saved here. Carries a message to show."""


# ---------- Reading ----------

def docs(db, owner_id, since=0):
    """Everything this person owns, or only what changed after a number, as {ID: doc}. Oldest first."""
    found = {}
    ids = {(r["kind"], r["row_id"]): r["uid"] for r in db.execute("SELECT uid, kind, row_id FROM synced WHERE owner_id = ? AND row_id IS NOT NULL", (owner_id,))}

    def rows(kind, sql):
        return db.execute(f"""SELECT synced.uid, synced.collection_uid, {sql} JOIN synced ON synced.kind = '{kind}' AND synced.row_id = main.id
                              WHERE synced.owner_id = ? AND synced.changed > ? ORDER BY main.id""", (owner_id, since))

    def add(kind, row, names, **more):
        doc = {name: row[name] for name in names} | more
        if kind != "collection":
            doc["collection"] = row["collection_uid"]
        found[row["uid"]] = {"kind": kind, **{k: v for k, v in doc.items() if v is not None}}
        return found[row["uid"]]

    for row in rows("collection", "main.* FROM collections AS main"):
        add("collection", row, COLLECTION)
    for row in rows("field", "main.* FROM fields AS main"):
        add("field", row, FIELD, options=json.loads(row["options"]))
    items = {}
    for row in rows("item", "main.* FROM items AS main"):
        custom = {f"f:{ids['field', int(k)]}": v for k, v in json.loads(row["custom"]).items() if ("field", int(k)) in ids}
        items[row["id"]] = add("item", row, ITEM, tags=[], **custom)

    def parts(kind, sql):
        return [r for r in db.execute(f"""SELECT part.*, mark.uid AS part_uid {sql} JOIN synced AS mark ON mark.kind = '{kind}' AND mark.row_id = part.id
                                          JOIN synced ON synced.kind = 'item' AND synced.row_id = part.item_id
                                          WHERE synced.owner_id = ? AND synced.changed > ? ORDER BY part.id""", (owner_id, since)) if r["item_id"] in items]
    for row in parts("activity", "FROM activity AS part"):
        items[row["item_id"]][f"activity:{row['part_uid']}"] = [row["event"], row["before_status"], row["created_at"]]
    for row in parts("image", "FROM images AS part"):
        items[row["item_id"]][f"photo:{row['part_uid']}"] = [row["name"], row["kind"], row["source"]]
        items[row["item_id"]].setdefault("photos", []).append((row["position"], row["id"], row["part_uid"]))
    for doc in items.values():
        if "photos" in doc:
            doc["photos"] = [uid for _, _, uid in sorted(doc["photos"])]
    for row in parts("link", "FROM item_links AS part"):
        if ("item", row["other_id"]) in ids:   # not if the ink is someone else's
            items[row["item_id"]][f"ink:{row['part_uid']}"] = [ids["item", row["other_id"]], row["started"], row["ended"]]
    for row in db.execute("""SELECT item_id, name FROM item_tags JOIN tags ON tags.id = tag_id JOIN synced ON kind = 'item' AND row_id = item_id
                             WHERE synced.owner_id = ? AND changed > ? ORDER BY name""", (owner_id, since)):
        if row["item_id"] in items:
            items[row["item_id"]]["tags"].append(row["name"])

    tags = {row["id"]: row["name"] for row in db.execute("SELECT id, name FROM tags WHERE owner_id = ?", (owner_id,))}
    for row in rows("shelf", "main.* FROM shelves AS main").fetchall():
        if row["kind"] == "smart":
            add("shelf", row, ("name",), type="smart", query=_query_out(row["query"], ids, tags))
        else:
            on_it = db.execute("SELECT item_id FROM shelf_items WHERE shelf_id = ? ORDER BY position, item_id", (row["id"],))
            add("shelf", row, ("name",), type="manual", items=[ids["item", r["item_id"]] for r in on_it if ("item", r["item_id"]) in ids])
    return found


def deleted(db, owner_id, since):
    return [row["uid"] for row in db.execute("SELECT uid FROM synced WHERE owner_id = ? AND row_id IS NULL AND changed > ? AND kind IN ('collection', 'field', 'item', 'shelf')",
                                             (owner_id, since))]


def _query_out(query, ids, tags):
    """A saved filter with permanent IDs for fields and names for tags, as a list of pairs."""
    def field(text):
        match = FIELD_KEY.fullmatch(text)
        if not match:
            return text
        uid = ids.get(("field", int(match[1])))
        return f"field:{uid}{match[2] or ''}" if uid else shelves.GONE
    pairs = []
    for k, v in parse_qsl(query):
        if k == "tag":
            v = tags.get(int(v)) if v.isdecimal() else None
            if v is None:
                continue
        if k == "sort" and (v := field(v)) == shelves.GONE:
            continue
        pairs.append([field(k), v])
    return pairs


def _query_in(db, owner_id, pairs, known):
    def field(text):
        match = re.fullmatch(r"field:([0-9a-f-]{32,36})(_min|_max)?", text)
        if not match:
            return text
        return f"f{known['field', match[1]]}{match[2] or ''}" if ("field", match[1]) in known else shelves.GONE
    query = []
    for k, v in pairs:
        if k == "tag":
            db.execute("INSERT OR IGNORE INTO tags (owner_id, name) VALUES (?, ?)", (owner_id, v))
            v = db.execute("SELECT id FROM tags WHERE owner_id = ? AND name = ?", (owner_id, v)).fetchone()["id"]
        if k == "sort" and (v := field(v)) == shelves.GONE:
            continue
        query.append((field(k), v))
    return urlencode(query)


# ---------- Checking ----------

def _text(value, most, least=0):
    return isinstance(value, str) and least <= len(value) <= most


def _whole(value, most, least=0):
    return type(value) is int and least <= value <= most


def _day(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def _moment(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S") == value
    except (TypeError, ValueError):
        return False


def _flag(value):
    return type(value) is int and value in (0, 1)


def _uid(value):
    return isinstance(value, str) and bool(UID.fullmatch(value))


def _names(value, most):
    return isinstance(value, list) and all(_text(v, most, 1) for v in value)


def _before(value):
    """The status an item had before it was picked, as JSON: a list with one value."""
    try:
        old = json.loads(value)
        return value is None or _text(value, 3000) and isinstance(old, list) and len(old) == 1 and (old[0] is None or _text(old[0], 2000))
    except (TypeError, ValueError):
        return value is None


def _one_of(choices):
    return lambda value: isinstance(value, str) and value in choices


RULES = {
    "collection": {"name": lambda v: _text(v, 80, 1), "title_label": lambda v: _text(v, 40, 1), "cover_shape": _one_of(SHAPES), "look": _one_of(LOOKS),
                   "pick_event": _one_of(PICK_EVENTS), "created_at": _moment},
    "field": {"collection": _uid, "label": lambda v: _text(v, 60, 1), "type": _one_of(fields.TYPES), "options": lambda v: _names(v, 100),
              "position": lambda v: _whole(v, 10 ** 6, -10 ** 6), "required": _flag, "hidden": _flag},
    "item": {"collection": _uid, "title": lambda v: _text(v, 300, 1), "notes": lambda v: _text(v, 20000), "quantity": lambda v: _whole(v, 10 ** 9),
             "wanted": _flag, "created_at": _moment, "tags": lambda v: _names(v, 50) and not any("," in name or name != name.strip() for name in v)},
    "shelf": {"collection": _uid, "name": lambda v: _text(v, 60, 1), "type": _one_of(("manual", "smart"))}}
# These may be left out.
OPTIONAL = {
    "collection": {"lookup": _one_of(SOURCES), "holds": _one_of(HOLDS), "wants_name": lambda v: _text(v, 60) and bool(re.fullmatch(r"[\w.-]{1,60}", v))},
    "field": {"role": _one_of(fields.ROLE_TYPES), "pick_value": lambda v: _text(v, 100), "lookup_key": lambda v: _text(v, 40)},
    "item": {"price_cents": lambda v: _whole(v, 10 ** 17), "acquired": _day, "source_id": lambda v: isinstance(v, str) and bool(source_of(v)),
             "photos": lambda v: isinstance(v, list) and all(map(_uid, v))},
    "shelf": {"items": lambda v: isinstance(v, list) and all(map(_uid, v)) and len(set(v)) == len(v),
              "query": lambda v: isinstance(v, list) and len(v) <= 1000 and all(isinstance(p, list) and len(p) == 2 and all(_text(x, 5000) for x in p) for p in v)}}
PARTS = {"activity": lambda v: isinstance(v, list) and len(v) == 3 and v[0] in EVENTS and _before(v[1]) and _moment(v[2]),
         "ink": lambda v: isinstance(v, list) and len(v) == 3 and _uid(v[0]) and _day(v[1]) and (v[2] is None or _day(v[2]) and v[2] >= v[1]),
         "photo": lambda v: isinstance(v, list) and len(v) == 3 and isinstance(v[0], str) and bool(images.NAME.fullmatch(v[0]))
                            and isinstance(v[1], str) and v[1] in images.KINDS and (v[2] is None or _text(v[2], 100)),
         "f": lambda v: isinstance(v, (str, int, float))}   # checked again once the field's type is known


def check(doc):
    """Raises Bad unless every value is one this app could have saved itself."""
    kind = doc.get("kind") if isinstance(doc, dict) else None
    if not isinstance(kind, str) or kind not in RULES:
        raise Bad("The other side sent something this version doesn't know. Update both.")
    name = str(doc.get("title") or doc.get("name") or doc.get("label") or "")[:60]
    for key, fine in RULES[kind].items():
        if key not in doc or not fine(doc[key]):
            raise Bad(f"The {key.replace('_', ' ')} of “{name}” can't be synced.")
    for key, value in doc.items():
        part, _, uid = key.partition(":")
        fine = PARTS.get(part) if uid and kind == "item" and UID.fullmatch(uid) else OPTIONAL[kind].get(key) or RULES[kind].get(key)
        if key != "kind" and (not fine or not fine(value)):
            raise Bad(f"Part of “{name}” can't be synced ({key[:40]}).")
    if kind == "field" and doc.get("role") and doc["type"] not in fields.ROLE_TYPES[doc["role"]]:
        raise Bad(f"The field “{name}” can't be synced.")
    if sorted(doc.get("photos", [])) != sorted(key[6:] for key in doc if key.startswith("photo:")):
        raise Bad(f"The photos of “{name}” can't be synced.")
    if kind == "shelf" and (doc["type"] == "smart") != ("query" in doc) or kind == "shelf" and (doc["type"] == "manual") != ("items" in doc):
        raise Bad(f"The shelf “{name}” can't be synced.")


def _check_value(kind, value):
    """A value for a field of this type, in just the form it's saved in."""
    if kind == "checkbox":
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False
    if kind in ("number", "rating"):
        if isinstance(value, str) or not abs(value) <= 1e15:
            return False
        return kind == "number" or value in (1, 2, 3, 4, 5)
    try:
        return isinstance(value, str) and fields.parse({"type": kind, "required": False, "options": [value]}, value) == value
    except ValueError:
        return False


# ---------- Writing ----------

def write(db, user_id, changes):
    """Saves {ID: doc, or None to delete it}. Returns two lists of photo names: ones whose files have to be
    put in place before this is committed, and ones whose files can go afterwards.

    Everything must belong to this person. Run it in one transaction, so it all happens or none of it does.
    """
    for uid, doc in changes.items():
        if not _uid(uid):
            raise Bad("The other side sent something that isn't an ID.")
        if doc is not None:
            check(doc)
    known, kinds = {}, {}
    for row in db.execute("SELECT uid, kind, row_id FROM synced WHERE owner_id = ? AND row_id IS NOT NULL", (user_id,)):
        known[row["kind"], row["uid"]], kinds[row["uid"]] = row["row_id"], row["kind"]
    for uid, doc in changes.items():
        if doc is not None and kinds.get(uid, doc["kind"]) != doc["kind"]:
            raise Bad("The two sides don't agree on what something is.")
    before = docs(db, user_id) if any(uid in kinds for uid, doc in changes.items() if doc) else {}
    new, old = [], _delete(db, [uid for uid, doc in changes.items() if doc is None], kinds, known)

    def rows(kind):
        return [(uid, doc, known.get((kind, uid))) for uid, doc in changes.items() if doc and doc["kind"] == kind]

    def parent(uid, doc):
        """The collection it's in, which can't be changed later."""
        if ("collection", doc["collection"]) not in known or uid in before and before[uid]["collection"] != doc["collection"]:
            raise Bad("Something belongs to a collection that isn't here.")
        return known["collection", doc["collection"]]

    def save(table, kind, uid, row_id, values):
        """Adds or changes one row, and gives a new one its permanent ID."""
        if row_id:
            db.execute(f"UPDATE {table} SET {', '.join(f'{name} = :{name}' for name in values)} WHERE id = :id", {**values, "id": row_id})
            return row_id
        row_id = db.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join(f':{name}' for name in values)})", values).lastrowid
        _identify(db, user_id, kind, row_id, uid)
        known[kind, uid] = row_id
        return row_id

    for uid, doc, row_id in rows("collection"):
        save("collections", "collection", uid, row_id, {"owner_id": user_id, **{name: doc.get(name) for name in COLLECTION}})

    types = {row["id"]: row["type"] for row in db.execute("SELECT fields.id, type FROM fields JOIN collections ON collections.id = collection_id WHERE owner_id = ?", (user_id,))}
    homes = {}
    for uid, doc, row_id in rows("field"):   # only one field can have each role, so they're all cleared before any is given out
        if row_id:
            if types[row_id] != doc["type"]:
                raise Bad(f"The field “{doc['label']}” has a different type on each side.")
            db.execute("UPDATE fields SET role = NULL WHERE id = ?", (row_id,))
    for uid, doc, row_id in rows("field"):
        row_id = save("fields", "field", uid, row_id, {"collection_id": parent(uid, doc), **{name: doc.get(name) for name in FIELD}, "options": json.dumps(doc["options"])})
        types[row_id] = doc["type"]
    for row in db.execute("SELECT fields.id, collection_id FROM fields JOIN collections ON collections.id = collection_id WHERE owner_id = ?", (user_id,)):
        homes[row["id"]] = row["collection_id"]

    items = rows("item")
    for uid, doc, row_id in items:
        collection_id, custom = parent(uid, doc), {}
        for key, value in doc.items():
            if key.startswith("f:"):
                field_id = known.get(("field", key[2:]))
                if homes.get(field_id) != collection_id or not _check_value(types[field_id], value):
                    raise Bad(f"A value of “{doc['title'][:60]}” can't be synced.")
                custom[str(field_id)] = value
        row_id = save("items", "item", uid, row_id, {"collection_id": collection_id, **{name: doc.get(name) for name in ITEM}, "custom": json.dumps(custom)})
        db.execute("UPDATE items SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", (row_id,))
        if doc["tags"] != before.get(uid, {}).get("tags", []):
            set_tags(db, user_id, row_id, ",".join(doc["tags"]))
    for uid, doc, _ in items:   # once every item is there, as an ink may come after its pen
        _write_parts(db, user_id, known["item", uid], doc, before.get(uid, {}), known)
        _write_photos(db, user_id, known["item", uid], doc, before.get(uid, {}), new, old)

    for uid, doc, row_id in rows("shelf"):
        query = _query_in(db, user_id, doc["query"], known) if doc["type"] == "smart" else ""
        if uid in before and before[uid]["type"] != doc["type"]:
            raise Bad(f"The shelf “{doc['name']}” is a different kind on each side.")
        row_id = save("shelves", "shelf", uid, row_id, {"collection_id": parent(uid, doc), "name": doc["name"], "kind": doc["type"], "query": query})
        if doc["type"] == "manual" and doc["items"] != before.get(uid, {}).get("items", []):
            db.execute("DELETE FROM shelf_items WHERE shelf_id = ?", (row_id,))
            db.executemany("""INSERT INTO shelf_items (shelf_id, item_id, position)
                              SELECT shelves.id, items.id, ? FROM shelves JOIN items USING (collection_id) WHERE shelves.id = ? AND items.id = ?""",
                           [(n, row_id, known["item", item]) for n, item in enumerate(doc["items"], start=1) if ("item", item) in known])
    remove_unused_tags(db, user_id)
    return new, old


def _identify(db, user_id, kind, row_id, uid):
    """Gives a new row the ID it already has on the other side. An old record of it being deleted makes way."""
    db.execute("DELETE FROM synced WHERE uid = ? AND owner_id = ? AND row_id IS NULL", (uid, user_id))
    if db.execute("SELECT 1 FROM synced WHERE uid = ?", (uid,)).fetchone():
        raise Bad("These collections are already in someone else's account on that server.")
    db.execute("UPDATE synced SET uid = ?, collection_uid = iif(kind = 'collection', ?, collection_uid) WHERE kind = ? AND row_id = ?", (uid, uid, kind, row_id))


def _delete(db, uids, kinds, known):
    """Deletes whatever is still there. Returns the names of the photos that went with it."""
    photos = []
    for kind, table in (("shelf", "shelves"), ("item", "items"), ("field", "fields"), ("collection", "collections")):
        for uid in uids:
            if kinds.get(uid) != kind:
                continue
            row_id = known.pop((kind, uid))
            if kind in ("item", "collection"):
                photos += [row["name"] for row in db.execute(f"SELECT name FROM images JOIN items ON items.id = item_id WHERE items.{'id' if kind == 'item' else 'collection_id'} = ?", (row_id,))]
            if kind == "field":
                shelves.delete_field(db, db.execute("SELECT * FROM fields WHERE id = ?", (row_id,)).fetchone())
            else:
                db.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))
    return photos


def _write_parts(db, user_id, item_id, doc, before, known):
    """An item's history and inks: takes away the ones that have gone, then adds the new ones."""
    for key in before:
        if key not in doc and key.startswith(("activity:", "ink:")):
            kind = "activity" if key.startswith("activity:") else "link"
            db.execute(f"DELETE FROM {'activity' if kind == 'activity' else 'item_links'} WHERE id = (SELECT row_id FROM synced WHERE uid = ? AND kind = ?)",
                       (key.partition(":")[2], kind))
    # Finished ones first, because a pen can only hold one ink at a time.
    for key, value in sorted(doc.items(), key=lambda pair: pair[0].startswith("ink:") and pair[1][2] is None):
        part, _, uid = key.partition(":")
        if value == before.get(key):
            continue
        if part == "activity":
            if key in before:
                raise Bad("Two different entries in an item's history have the same ID.")
            row_id = db.execute("INSERT INTO activity (item_id, user_id, event, before_status, created_at) VALUES (?, ?, ?, ?, ?)", (item_id, user_id, *value)).lastrowid
            _identify(db, user_id, "activity", row_id, uid)
        elif part == "ink" and key in before:
            db.execute("UPDATE item_links SET started = ?, ended = ? WHERE uid = ? AND item_id = ?", (value[1], value[2], uid, item_id))
        elif part == "ink" and ("item", value[0]) in known:
            db.execute("DELETE FROM synced WHERE uid = ? AND owner_id = ? AND row_id IS NULL", (uid, user_id))   # as in _identify
            db.execute("INSERT INTO item_links (uid, type, item_id, other_id, started, ended) VALUES (?, 'inked', ?, ?, ?, ?)",
                       (uid, item_id, known["item", value[0]], value[1], value[2]))


def _write_photos(db, user_id, item_id, doc, before, new, old):
    for key in before:
        if key.startswith("photo:") and key not in doc:
            db.execute("DELETE FROM images WHERE item_id = ? AND name = ?", (item_id, before[key][0]))
            old.append(before[key][0])
    for key, value in doc.items():
        if not key.startswith("photo:") or value == before.get(key):
            continue
        if key in before:
            raise Bad("Two different photos have the same ID.")
        row_id = db.execute("INSERT INTO images (item_id, name, kind, source, position) VALUES (?, ?, ?, ?, 0)", (item_id, *value)).lastrowid
        _identify(db, user_id, "image", row_id, key[6:])
        new.append(value[0])
    if doc.get("photos", []) != before.get("photos", []):
        db.executemany("UPDATE images SET position = ? WHERE item_id = ? AND name = ?",
                       [(n, item_id, doc[f"photo:{uid}"][0]) for n, uid in enumerate(doc.get("photos", []), start=1)])
