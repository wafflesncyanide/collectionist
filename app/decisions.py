"""The "Needs your decision" list: what was changed differently on both sides, and what happens once someone chooses.

A choice doesn't talk to the server. It changes what's saved here, or what both sides are said to have agreed on, so that the next
sync finds only one side changed and carries on as usual (see app/merge.py):

    keep mine       "we agreed on the server's value", so mine now looks like a newer change
    use the server's    the same, and its value is saved here too

If the server's copy changes again before that sync, it becomes a new conflict rather than being overwritten.
"""
import hashlib
import json
from datetime import date

from app import fields, merge, shelves
from app.routes.collections import LOOKS, PICK_EVENTS, SHAPES

MINE, THEIRS, WRITTEN = "mine", "theirs", "written"
ROLE_KEYS = ("role", "pick_value")
KEYS = {"title": "Name", "name": "Name", "label": "Name", "notes": "Notes", "quantity": "Quantity", "price_cents": "Price", "acquired": "Date acquired",
        "wanted": "On the wishlist", "source_id": "Edition it was looked up from", "title_label": "What names are called", "cover_shape": "Cover shape", "look": "Look",
        "pick_event": "What picking is called", "lookup": "Where to look things up", "holds": "What it holds", "wants_name": "Discogs name", "options": "Order of the choices",
        "position": "Place among the fields", "required": "Must be filled in", "hidden": "Hidden", "lookup_key": "Filled in from", "role": "Special fields", "pick_value": "Status to pick from",
        "items": "Order on the shelf", "query": "Filter", "photos": "Order of the photos", "ink": "Ink in the pen", "created_at": "Date added"}
ROLES = {"subtitle": "Subtitle", "status": "Status", "color": "Color", "amount": "Amount"}


class State:
    """What's known without asking the server. `base` is what both sides last agreed on, and choices change it and `mine`."""
    def __init__(self, known, mine):
        self.base = {uid: base for uid, (base, _) in known.items()}
        self.theirs = {uid: doc for uid, (_, doc) in known.items() if doc is not None}
        self.mine = dict(mine)
        self.to_save = {}   # {ID: doc, or None to delete it}, for this computer
        self.conflicts = [(uid, key) for uid, _, key in merge.merge(self.base, self.mine, self.theirs).conflicts]

    def _within(self, uid):
        """A thing and, if it's a collection, everything in it."""
        return {uid} | {u for docs in (self.mine, self.theirs) for u, doc in docs.items() if doc.get("collection") == uid}

    def _siblings(self, uid):
        """All the fields in the same collection."""
        home = (self.mine.get(uid) or self.theirs[uid])["collection"]
        return [u for u in {**self.theirs, **self.mine} if (doc := self.mine.get(u) or self.theirs[u])["kind"] == "field" and doc["collection"] == home]

    def seen(self, uid, key):
        """Changes whenever anything the choice is about does, so nobody chooses about something they haven't been shown."""
        if key == "deleted":
            about = [(u, self.mine.get(u), self.theirs.get(u)) for u in sorted(self._within(uid))]
        elif key == "role":
            about = [[(docs.get(u) or {}).get(k) for docs in (self.mine, self.theirs) for k in ROLE_KEYS] for u in sorted(self._siblings(uid))]
        elif key == "ink":
            about = [{k: v for k, v in docs[uid].items() if k.startswith("ink:")} for docs in (self.mine, self.theirs)]
        else:
            about = [docs[uid].get(key) for docs in (self.mine, self.theirs)]
        return hashlib.sha256(json.dumps(about, sort_keys=True).encode()).hexdigest()[:20]

    # ---------- Choosing ----------

    def choose(self, uid, key, side, text=""):
        if key == "deleted":
            if side == (MINE if uid in self.mine else THEIRS):
                self._keep(uid)
            else:
                self._delete(uid)
        elif key == "role":
            self._choose_roles(uid, side)
        elif key == "ink":
            self._choose_ink(uid, side)
        else:
            mine, theirs = self.mine[uid].get(key), self.theirs[uid].get(key)
            if key in merge.LISTS:
                value = self._in_order(uid, key, *((mine, theirs) if side == MINE else (theirs, mine)))
            else:
                value = text if side == WRITTEN else mine if side == MINE else theirs
            self._set(uid, {key: value})
            self._agree(uid, {key: theirs})

    def _set(self, uid, values):
        """Changes what's on this computer."""
        doc = {k: v for k, v in {**self.mine[uid], **values}.items() if v is not None}
        if doc != self.mine[uid]:
            self.mine[uid] = self.to_save[uid] = doc

    def _agree(self, uid, values):
        self.base[uid] = {k: v for k, v in {**(self.base.get(uid) or {}), **values}.items() if v is not None}

    def _in_order(self, uid, key, first, other):
        """One side's order, with what only the other has added at the end."""
        base = (self.base.get(uid) or {}).get(key) or []
        first, other = first or [], other or []
        removed = {x for x in base if (x not in first or x not in other) and (key != "items" or x in self.mine and x in self.theirs)}
        return [x for x in dict.fromkeys([*first, *other]) if x not in removed]

    def _choose_roles(self, uid, side):
        """Which field is the subtitle, and so on. They only make sense together, so the whole collection's are chosen at once."""
        siblings = self._siblings(uid)
        both = [u for u in siblings if u in self.mine and u in self.theirs]
        taken = {self.mine[u].get("role") for u in siblings if u not in self.theirs}   # by fields that wait for a decision of their own
        for u in both:
            theirs = {k: self.theirs[u].get(k) for k in ROLE_KEYS}
            if side == THEIRS:
                if theirs["role"] and theirs["role"] in taken:
                    continue
                self._set(u, theirs)
            self._agree(u, theirs)

    def _choose_ink(self, uid, side):
        """Two different inks went into one pen. The other one stays in its history, as cleaned out when the chosen one went in."""
        base, mine, theirs = (docs.get(uid) or {} for docs in (self.base, self.mine, self.theirs))
        chosen = mine if side == MINE else theirs
        keys = [k for k in dict.fromkeys([*mine, *theirs]) if k.startswith("ink:")]
        inks = {}
        for key in keys:
            b, m, t = base.get(key), mine.get(key), theirs.get(key)
            value = m if t == b else t if m == b else chosen.get(key)
            if value:
                inks[key] = value
        still_in = [k for k, v in inks.items() if v[2] is None]
        stays = next((k for k in still_in if (chosen.get(k) or [0, 0, 0])[2] is None), None)
        for key in still_in:
            if stays and key != stays:
                inks[key] = [inks[key][0], inks[key][1], max(inks[key][1], inks[stays][1])]
        self._set(uid, {k: inks.get(k) for k in keys})
        self._agree(uid, {k: theirs.get(k) for k in {*keys, *(k for k in base if k.startswith("ink:"))}})

    def _keep(self, uid):
        """One side deleted it. Forgetting that the other side ever had it makes it look new, so it's added there again."""
        kept = self._within(uid)
        others = (self.base.keys() | self.mine.keys() | self.theirs.keys()) - kept
        for u, base in self.base.items():
            if u in kept:
                self.base[u] = None
            elif base:
                self.base[u] = merge.as_seen(base, others)   # the same for anything that used it

    def _delete(self, uid):
        gone = self._within(uid)
        if uid in self.mine:
            for u in gone:
                self.mine.pop(u, None)
                self.to_save.pop(u, None)
            self.to_save[uid] = None
            return
        # It's already deleted here. Agreeing on everything that was done with it on the server leaves nothing in the way of deleting it there.
        for u in gone:
            self.base[u] = self.theirs[u]
        for u, doc in self.theirs.items():
            if u in gone or not self.base.get(u):
                continue
            used = {k: v for k, v in doc.items() if k.startswith("f:") and k[2:] in gone or k.startswith("ink:") and v[0] in gone}
            if "items" in doc:
                used["items"] = list(dict.fromkeys([*(self.base[u].get("items") or []), *(x for x in doc["items"] if x in gone)]))
            self._agree(u, used)

    def changes_here(self):
        return {uid: doc and merge.as_seen(doc, self.mine.keys()) for uid, doc in self.to_save.items()}

    # ---------- Showing ----------

    def _doc(self, uid):
        return self.mine.get(uid) or self.theirs.get(uid) or self.base.get(uid) or {}

    def name(self, uid):
        doc = self._doc(uid)
        return doc.get("title") or doc.get("name") or doc.get("label") or "something deleted"

    def label(self, uid, key):
        """What to call a key."""
        if key.startswith("f:"):
            return self.name(key[2:])
        if key.startswith("ink:"):
            return "An ink it had"
        if key == "title":
            return self._doc(self._doc(uid).get("collection")).get("title_label") or KEYS[key]
        return KEYS.get(key, key)

    def value(self, docs, uid, key):
        """A value as people read it: {"text"}, and "color", "photos" (IDs) or "list" where there's more to show."""
        doc = docs[uid]
        value = doc.get(key)
        if key == "role":
            given = [f"{ROLES[d['role']]}: {d['label']}" + (f", picking from “{d['pick_value']}”" if d.get("pick_value") else "")
                     for u in self._siblings(uid) if (d := docs.get(u)) and d.get("role")]
            return {"text": "" if given else "None", "list": given}
        if key == "ink":
            value = next((v for k, v in doc.items() if k.startswith("ink:") and v[2] is None), None)
            return {"text": f"{self.name(value[0])}, since {_day(value[1])}" if value else "Empty"}
        if value is None or value == "" or value == []:
            return {"text": "Blank"}
        if key.startswith("f:"):
            field = self._doc(key[2:])
            return {"text": fields.show(field, value), "color": value if field.get("type") == "color" else None}
        if key.startswith("ink:"):
            return {"text": f"{self.name(value[0])}, from {_day(value[1])}" + (f" to {_day(value[2])}" if value[2] else ", still in the pen")}
        if key == "photos":
            return {"text": "", "photos": [u for u in value]}
        if key in ("items", "options"):
            return {"text": "", "list": [self.name(x) if key == "items" else x for x in value]}
        if key == "query":
            return {"text": "", "list": self._filter(value)}
        if key == "price_cents":
            return {"text": f"{value / 100:.2f}"}
        if key == "acquired":
            return {"text": _day(value)}
        if key in ("wanted", "required", "hidden"):
            return {"text": "Yes" if value else "No"}
        names = {"cover_shape": SHAPES, "look": LOOKS, "pick_event": PICK_EVENTS}.get(key, {})
        return {"text": str(names.get(value, value))}

    def _filter(self, pairs):
        def called(text):
            if text == shelves.GONE:
                return "A deleted field"
            if not text.startswith("field:"):
                return {"q": "Search", "tag": "Tag", "sort": "Sorted by", "dir": "Direction"}.get(text, text.replace("_", " ").capitalize())
            uid = text[6:].removesuffix("_min").removesuffix("_max")
            return self.name(uid) + (" from" if text.endswith("_min") else " to" if text.endswith("_max") else "")
        return [f"{called(k)}: {called(v) if k == 'sort' else v}" for k, v in pairs if v]

    def about(self, uid, key):
        """Everything the page shows for one decision."""
        doc = self._doc(uid)
        shown = {"uid": uid, "key": key, "kind": doc["kind"], "name": self.name(uid), "seen": self.seen(uid, key),
                 "home": self.name(doc["collection"]) if "collection" in doc else ""}
        if key != "deleted":
            together = "\n\n".join(t for t in (self.mine[uid].get(key), self.theirs[uid].get(key)) if t) if key == "notes" else None
            return {**shown, "label": self.label(uid, key), "mine": self.value(self.mine, uid, key), "theirs": self.value(self.theirs, uid, key), "together": together}
        here = uid in self.mine
        docs = self.mine if here else self.theirs
        base = {k: v for k, v in (self.base.get(uid) or {}).items() if k != "held"}
        changed = sorted({"History" if k.startswith("activity:") else "Photos" if k.startswith("photo") else "Inks" if k.startswith("ink:") else "Tags" if k == "tags" else self.label(uid, k)
                          for k in base.keys() | doc.keys() if not merge.same(k, base.get(k), doc.get(k))})
        if doc["kind"] == "collection":
            inside = sum(d["kind"] == "item" and d.get("collection") == uid for d in docs.values())
            extra = f"It has {inside} item{'' if inside == 1 else 's'} in it."
        elif doc["kind"] == "field":
            used = sum(f"f:{uid}" in d for d in docs.values())
            extra = f"{used} item{' has' if used == 1 else 's have'} a value for it."
        else:
            extra = f"Changed since: {', '.join(changed).lower()}." if changed else ""
        return {**shown, "label": "", "here": here, "extra": extra}


def _day(text):
    day = date.fromisoformat(text)
    return f"{day.day} {day:%b %Y}"
