"""Builds the database query behind search, sort and filter. Everything comes from the page address."""
import json

from starlette.datastructures import QueryParams

from app import config, fields, shelves

BIGGEST_FIRST = ("rating", "date")
BLANK = "__blank"   # the filter choice for items with nothing filled in


def columns(collection, field_list):
    """Everything that can be sorted or filtered: built-in details first, then the collection's own fields.

    Text typed by people is never placed in "sql". Field IDs come from the database and are whole numbers.
    """
    built_in = [
        {"key": "title", "label": collection["title_label"], "type": "title", "sql": "items.title"},
        {"key": "acquired", "label": "Date acquired", "type": "date", "sql": "items.acquired"},
        {"key": "price", "label": "Price", "type": "number", "sql": "items.price_cents / 100.0"},
        {"key": "quantity", "label": "Quantity", "type": "number", "sql": "items.quantity"},
        {"key": "added", "label": "Date added", "type": "added", "sql": "items.id"},
    ]
    if not collection["can_edit"]:   # leaving it out here also stops anyone sorting or filtering their way to it
        built_in = [column for column in built_in if column["key"] != "price"]
    own = [{**f, "key": f"f{f['id']}", "sql": f"json_extract(items.custom, '$.\"{int(f['id'])}\"')"} for f in field_list]
    return [built_in[0], *own, *built_in[1:]]


def conditions(collection, field_list, params):
    """Returns the WHERE part, its values, and how many filters are on."""
    where, values, active = ["items.collection_id = ? AND NOT items.wanted"], [collection["id"]], 0
    words = params.get("q", "").strip()
    if words:
        shown = json.dumps([str(f["id"]) for f in field_list if not f["hidden"]])
        where.append("""(instr(fold(items.title), fold(?)) OR instr(fold(items.notes), fold(?))
            OR EXISTS (SELECT 1 FROM json_each(items.custom) j WHERE j.key IN (SELECT value FROM json_each(?))
                       AND j.type NOT IN ('true', 'false') AND instr(fold(CAST(j.value AS TEXT)), fold(?)))
            OR EXISTS (SELECT 1 FROM item_tags JOIN tags ON tags.id = tag_id
                       WHERE item_id = items.id AND instr(fold(tags.name), fold(?))))""")
        values += [words, words, shown, words, words]

    tags = [t for t in params.getlist("tag") if t.isdigit() and len(t) < 16]
    if tags:
        where.append("EXISTS (SELECT 1 FROM item_tags WHERE item_id = items.id AND tag_id IN (SELECT value FROM json_each(?)))")
        values.append(json.dumps([int(t) for t in tags]))
        active += 1

    for column in columns(collection, field_list):
        key, sql, kind = column["key"], column["sql"], column["type"]
        if kind in ("dropdown", "rating"):
            chosen = [v for v in params.getlist(key) if v]
            if chosen:
                # BLANK finds items where this is blank.
                where.append(f"(CAST({sql} AS TEXT) IN (SELECT value FROM json_each(?)){f' OR {sql} IS NULL' if BLANK in chosen else ''})")
                values.append(json.dumps(chosen))
                active += 1
        elif kind == "checkbox" and params.get(key) in ("yes", "no"):
            where.append(f"coalesce({sql}, 0) = ?")
            values.append(int(params[key] == "yes"))
            active += 1
        elif kind in ("text", "link") and params.get(key, "").strip():
            where.append(f"instr(fold({sql}), fold(?))")
            values.append(params[key].strip())
            active += 1
        elif kind in ("number", "date"):
            for end, compare in (("min", ">="), ("max", "<=")):
                try:
                    limit = fields.parse({"type": kind, "required": False}, params.get(f"{key}_{end}"))
                except ValueError:
                    continue
                if limit is not None:
                    where.append(f"{sql} {compare} ?")
                    values.append(limit)
                    active += 1
    return " AND ".join(where), values, active


def ordering(collection, field_list, params, manual_shelf=None):
    """Returns the ORDER BY part, its values, and the sort in use as (key, descending)."""
    if manual_shelf and params.get("sort") == "shelf":
        down = params.get("dir") == "down"
        return (f"(SELECT position FROM shelf_items WHERE shelf_id = ? AND item_id = items.id) {'DESC' if down else 'ASC'}, items.id",
                [manual_shelf["id"]], ("shelf", down))
    available = {c["key"]: c for c in columns(collection, field_list)}
    subtitle = fields.with_role(field_list, "subtitle")
    column = available.get(params.get("sort")) or available[f"f{subtitle['id']}" if subtitle else "title"]
    down = params["dir"] == "down" if params.get("dir") in ("up", "down") else column["type"] in (*BIGGEST_FIRST, "added")
    sql, values = column["sql"], []
    blank = f"{sql} IS NULL"
    if column["type"] == "dropdown":   # in the order of the list, not A to Z
        sql, values = f"(SELECT key FROM json_each(?) WHERE value = {sql})", [json.dumps(column["options"])]
    elif column["type"] == "color":
        sql = f"shade({sql})"
    elif column["type"] in ("text", "title", "link"):
        sql = f"fold({sql})"
    # Blanks always go last, whichever way the list runs.
    return f"{blank}, {sql} {'DESC' if down else 'ASC'}, fold(items.title), items.id", values, (column["key"], down)


COVER = "(SELECT id FROM images WHERE item_id = items.id ORDER BY position, id LIMIT 1) AS cover_id"


def as_item(row):
    return {**dict(row), "custom": json.loads(row["custom"])}


def find(db, collection, field_list, params, shelf=None, size=None):
    """One page of matching items, plus what the page needs to describe them. `size` is how many fit on a page."""
    size = size or config.PAGE_SIZE
    where, values, active = conditions(collection, field_list, params)
    if shelf:
        on_shelf, shelf_values = shelves.conditions(db, collection, shelf)
        where, values = f"{where} AND {on_shelf}", values + shelf_values
        if "sort" not in params:
            params = QueryParams({**params, **shelves.usual_sort(shelf)})   # only the sort and page are read from here on
    order, order_values, sort = ordering(collection, field_list, params, shelf if shelf and shelf["kind"] == "manual" else None)
    total = db.execute(f"SELECT count(*) FROM items WHERE {where}", values).fetchone()[0]
    pages = max(1, -(-total // size))
    page = params.get("page", "1")
    page = min(pages, max(1, int(page))) if page.isdecimal() and len(page) < 9 else 1
    rows = db.execute(f"SELECT items.*, {COVER} FROM items WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                      [*values, *order_values, size, (page - 1) * size])
    items = [as_item(r) for r in rows]
    if not collection["can_edit"]:
        items = [{**item, "price_cents": None} for item in items]
    return {"items": items, "total": total, "active": active, "sort": sort[0], "down": sort[1],
            "page": page, "pages": pages}
