"""Finds what was made separately on both sides but may be the same: a Books collection on each, or the same book.

Things go by permanent IDs, so without this they'd sync as two. Someone is asked first (see syncing.py). If they say two things are
the same, ours takes on the ID of the server's. From then on it's simply one thing that differs between the sides, which the compare
in merge.py already handles: what only one side has is kept, and what differs waits for a decision.

Only things that have never been synced are asked about.
"""
from dataclasses import dataclass

from app import portable


@dataclass
class Pair:
    uid: str         # ours
    options: list    # the IDs of the server's that it could be


class Ask(Exception):
    """The sync can't go on until someone says which of these are the same. Each pair is ready to show."""
    def __init__(self, kind, shown):
        super().__init__()
        self.kind, self.shown = kind, shown


def _new(kind, mine, theirs, known):
    """What only one side has, and has never been synced."""
    return ({u: d for u, d in docs.items() if d["kind"] == kind and u not in others and u not in known} for docs, others in ((mine, theirs), (theirs, mine)))


def collections(mine, theirs, known):
    """Each of ours with the ones it could be: the same kind, and the same name unless the kind already says enough."""
    ours, others = _new("collection", mine, theirs, known)
    pairs = []
    for uid, doc in ours.items():
        kind, name = (doc.get("holds"), doc.get("lookup")), doc["name"].casefold()
        fits = [u for u, d in others.items() if (d.get("holds"), d.get("lookup")) == kind and (any(kind) or d["name"].casefold() == name)]
        if fits:
            pairs.append(Pair(uid, sorted(fits, key=lambda u: others[u]["name"].casefold() != name)))
    return pairs


def items(mine, theirs, known):
    """The same edition, or the same name without a different subtitle, such as the author. Each of the server's is offered once."""
    ours, others = _new("item", mine, theirs, known)
    subtitles = {d["collection"]: f"f:{u}" for u, d in theirs.items() if d["kind"] == "field" and d.get("role") == "subtitle"}

    def subtitle(doc):
        return str(doc.get(subtitles.get(doc["collection"]), "")).casefold()
    by_source, by_title = {}, {}
    for uid, doc in others.items():
        by_source.setdefault((doc["collection"], doc.get("source_id")), []).append(uid)
        by_title.setdefault((doc["collection"], doc["title"].casefold()), []).append(uid)
    found, taken = {}, set()
    for same_edition in (True, False):   # the surest ones first
        for uid, doc in ours.items():
            if uid in found or same_edition and not doc.get("source_id"):
                continue
            fits = by_source.get((doc["collection"], doc["source_id"]), []) if same_edition else [
                u for u in by_title.get((doc["collection"], doc["title"].casefold()), []) if not subtitle(doc) or subtitle(others[u]) in ("", subtitle(doc))]
            if match := next((u for u in fits if u not in taken), None):
                found[uid] = Pair(uid, [match])
                taken.add(match)
    return list(found.values())


def unanswered(pairs, answers):
    """`answers` is {our ID: the server's ID, or "" if they're separate}. Two of ours can't both be the same one of theirs."""
    used, left = set(), []
    for pair in pairs:
        answer = answers.get(pair.uid)
        if answer is None or answer and (answer not in pair.options or answer in used):
            left.append(pair)
        used.add(answer)
    return left


# ---------- Showing ----------

def show_collections(pairs, mine, theirs):
    def about(docs, uid):
        return {"uid": uid, "name": docs[uid]["name"], "items": sum(d["kind"] == "item" and d["collection"] == uid for d in docs.values())}
    return [about(mine, p.uid) | {"options": [about(theirs, u) for u in p.options]} for p in pairs]


def show_items(pairs, mine, theirs):
    labels = {f"f:{u}": d["label"] for docs in (mine, theirs) for u, d in docs.items() if d["kind"] == "field"}
    labels |= {"title": "name", "notes": "notes", "price_cents": "price", "acquired": "date acquired", "quantity": "quantity", "wanted": "on the wishlist", "source_id": "edition"}
    shown = []
    for p in pairs:
        one, other = mine[p.uid], theirs[p.options[0]]
        differ = [label for key, label in labels.items() if "" not in (one.get(key, ""), other.get(key, "")) and one[key] != other[key]]   # blanks get filled in
        shown.append({"uid": p.uid, "name": one["title"], "home": theirs[one["collection"]]["name"], "options": [{"uid": p.options[0], "name": other["title"]}],
                      "added": one["created_at"], "added_there": other["created_at"], "differ": differ})
    return shown


# ---------- Joining ----------

def _take_id(db, user_id, uid, new):
    db.execute("DELETE FROM synced WHERE uid = ? AND owner_id = ? AND row_id IS NULL", (new, user_id))   # an old record of it being deleted here
    db.execute("UPDATE synced SET uid = ? WHERE uid = ? AND owner_id = ?", (new, uid, user_id))


def join_collections(db, user_id, joined, mine, theirs):
    """`joined` is {our ID: the server's}. Takes on the server's settings and fields, and puts fields only we have after them."""
    changes = {}
    for uid, new in joined.items():
        _take_id(db, user_id, uid, new)
        db.execute("UPDATE synced SET collection_uid = ? WHERE collection_uid = ? AND owner_id = ?", (new, uid, user_id))
        changes[new] = theirs[new]
        ours, others = ({u: d for u, d in docs.items() if d["kind"] == "field" and d["collection"] == home} for docs, home in ((mine, uid), (theirs, new)))
        match = {}
        for key in ("label", "lookup_key"):
            for u, d in ours.items():
                if u not in match and d.get(key):
                    fits = (o for o, x in others.items() if o not in match.values() and x["type"] == d["type"] and str(x.get(key)).casefold() == d[key].casefold())
                    if found := next(fits, None):
                        match[u] = found
        roles, last = {d.get("role") for d in others.values()}, max((d["position"] for d in others.values()), default=0)
        for u, d in ours.items():
            if u in match:
                _take_id(db, user_id, u, match[u])
                other = others[match[u]]
                changes[match[u]] = other | {"options": list(dict.fromkeys([*other["options"], *d["options"]]))}
            else:
                last += 1
                changes[u] = {k: v for k, v in d.items() if d.get("role") not in roles or k not in ("role", "pick_value")} | {"collection": new, "position": last}
    return portable.write(db, user_id, changes)[1]


def join_items(db, user_id, joined, mine, theirs):
    """Returns the names of photos that aren't needed any more, because both sides had the same cover."""
    changes = {}
    for uid, new in joined.items():
        _take_id(db, user_id, uid, new)
        doc, other = mine[uid] | {"created_at": theirs[new]["created_at"]}, theirs[new]
        same_edition = doc.get("source_id") and doc["source_id"] == other.get("source_id")
        covers = {v[2] for k, v in other.items() if k.startswith("photo:") and v[1] == "cover" and v[2]} if same_edition else ()
        for key in [k for k, v in doc.items() if k.startswith("photo:") and v[1] == "cover" and v[2] in covers]:
            del doc[key]
            doc["photos"] = [p for p in doc["photos"] if p != key[6:]]
        changes[new] = doc
    for doc in changes.values():   # an ink can be one of the others
        for key, value in doc.items():
            if key.startswith("ink:") and value[0] in joined:
                doc[key] = [joined[value[0]], *value[1:]]
    return portable.write(db, user_id, changes)[1]
