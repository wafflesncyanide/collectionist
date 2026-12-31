"""Trading cards: which fields describe a card, and which of a collection's cards belong to a set.

A card belongs to a set because its year, and its brand and set, say so. That way cards typed in or imported count too, and
nothing is lost if a checklist is deleted.
"""
import json

from app import checklists, library, search

KEYS = {"card_set": ("text",), "card_number": ("text",), "card_year": ("number",), "card_team": ("text", "dropdown"),
        "card_parallel": ("text", "dropdown"), "card_rookie": ("checkbox",), "card_rarity": ("text",)}


def parts(field_list):
    """The ID of each field that describes a card, as {"card_set": "12"}. Empty if this collection isn't for cards."""
    found = {f["lookup_key"]: str(f["id"]) for f in field_list if f["type"] in KEYS.get(f["lookup_key"], ())}
    return found if {"card_set", "card_number"} <= found.keys() else {}


def games_for(ids):
    """Which of the library's games suit this collection: sports if its cards have teams, card games if they have rarities."""
    kinds = {"sport"} if "card_rarity" not in ids else {"game"} if "card_team" not in ids else {"sport", "game"}
    return [key for key, game in library.GAMES.items() if game.kind in kinds]


def plain(text):
    return " ".join(str(text or "").split()).casefold()


def same_set(ids, custom, name, year):
    return plain(custom.get(ids["card_set"])) == plain(name) and ("card_year" not in ids or (custom.get(ids["card_year"]) or None) == (year or None))


def in_set(db, collection_id, ids, name, year):
    """This collection's cards from one set, newest first, including any on the wishlist."""
    items = [search.as_item(row) for row in db.execute("SELECT * FROM items WHERE collection_id = ? ORDER BY id DESC", (collection_id,))]
    return [{**item, "key": checklists.key(item["custom"].get(ids["card_number"]) or "")} for item in items if same_set(ids, item["custom"], name, year)]


def sets(db, collection_id, ids):
    """Each set in a collection, with how many different cards are there."""
    found = {}
    for row in db.execute("SELECT custom FROM items WHERE collection_id = ? AND NOT wanted AND quantity > 0", (collection_id,)):
        custom = json.loads(row["custom"])
        name, year = custom.get(ids["card_set"]), custom.get(ids.get("card_year"))
        if name:
            one = found.setdefault((plain(name), year), {"name": name, "year": year, "keys": set()})
            one["keys"].add(checklists.key(custom.get(ids["card_number"]) or ""))
    return sorted(found.values(), key=lambda s: (-(s["year"] or 0), plain(s["name"])))


def form_for(ids, player, name, year, number, team="", parallel="", rookie=False, rarity=""):
    """The same names and values as the item form, so a card gets the same checks as anything else."""
    values = {"card_set": name, "card_year": str(year or ""), "card_number": number, "card_team": team, "card_parallel": parallel, "card_rookie": "1" if rookie else "", "card_rarity": rarity}
    return {"title": player, **{f"f{ids[k]}": v for k, v in values.items() if k in ids}}
