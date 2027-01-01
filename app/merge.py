"""Works out what each side is missing. Nothing here touches a database or the network.

Like git, it compares three versions of each thing, one key at a time: what both sides last agreed on, mine (this computer's)
and theirs (the server's). A change made on one side goes to the other. Two different changes to the same key are a conflict:
each side keeps its own until someone decides, and everything else carries on. See app/portable.py for what a "doc" is.
"""
from dataclasses import dataclass, field

GONE = "deleted-field"   # as in app/shelves.py
LISTS = ("items", "options", "photos")   # both sides' additions and removals are combined


@dataclass
class Merged:
    to_me: dict = field(default_factory=dict)        # {ID: doc, or None to delete it}
    to_them: dict = field(default_factory=dict)
    agreed: dict = field(default_factory=dict)       # {ID: (what both sides last agreed on, what the server will have)}
    conflicts: list = field(default_factory=list)    # [(ID, what it's called, the key)], where "deleted" and "ink" aren't real keys


def same(key, one, other):
    if key == "tags":   # the database ignores capitals in them
        return sorted(t.lower() for t in one or []) == sorted(t.lower() for t in other or [])
    if key == "photos":   # left out when there are none
        return (one or []) == (other or [])
    return one == other and isinstance(one, bool) == isinstance(other, bool)


def alike(one, other):
    if one is None or other is None:
        return one is other
    return all(same(k, one.get(k), other.get(k)) for k in one.keys() | other.keys())


def agreed_so_far(base, mine, theirs):
    """What's been agreed if a sync stops after the server has our changes, but before we have theirs: any simple value that's now the
    same on both sides. Without this, changing it again here would look like a clash with our own last change."""
    now = dict(base)
    for key in base.keys() | mine.keys() | theirs.keys():
        if key not in (*LISTS, "tags", "query", "held") and (":" not in key or key.startswith("f:")) and same(key, mine.get(key), theirs.get(key)):
            now[key] = mine.get(key)
    return {key: value for key, value in now.items() if value is not None}


def _changed(base, doc, docs):
    """The keys one side has changed. Things that only went because the field or item they point to was deleted don't count."""
    for key in base.keys() | doc.keys():
        old, new = base.get(key), doc.get(key)
        if same(key, old, new):
            continue
        if new is None and (key.startswith("f:") and key[2:] not in docs or key.startswith("ink:") and old[0] not in docs):
            continue
        if key == "items" and [i for i in old or [] if i in docs] == new:
            continue
        if key == "query" and old and _query_as_seen(old, docs.__contains__) == new:
            continue
        yield key


def as_seen(doc, there):
    """A doc as a side can hold it, where `there` is what that side has. Anything that points to something it doesn't have is left out."""
    seen = {}
    for key, value in doc.items():
        if key.startswith("f:") and key[2:] not in there or key.startswith("ink:") and value[0] not in there:
            continue
        if key == "items":
            value = [item for item in value if item in there]
        elif key == "query":
            value = _query_as_seen(value, lambda field: field in there)
        seen[key] = value
    return seen


def _query_as_seen(pairs, is_there):
    """A saved filter as app/shelves.py leaves it once a field is deleted: the filter is broken, and sorting by it just ends."""
    def missing(text):
        return text.startswith("field:") and not is_there(text[6:].removesuffix("_min").removesuffix("_max"))
    return [[GONE if missing(k) else k, v] for k, v in pairs if not (k == "sort" and missing(v))]


def _touched(agreed, docs):
    """Everything one side has added or changed, or put something in. Those can't just be deleted because the other side did."""
    found = set()
    for uid, doc in docs.items():
        base = agreed.get(uid) or {}
        keys = list(_changed(base, doc, docs))
        if not keys:
            continue
        found |= {uid, doc.get("collection")}
        for key in keys:
            value = doc.get(key)
            if value is not None and key.startswith("f:"):
                found.add(key[2:])
            elif value is not None and key.startswith("ink:"):
                found |= {value[0], docs.get(value[0], {}).get("collection")}   # an ink is in another collection
            elif key == "items":
                found |= set(value or []) - set(base.get("items", []))
    return found


def _combine(base, mine, theirs, held):
    """Two versions of an ordered list, or None if both sides put it in a different order."""
    base, mine, theirs = base or [], mine or [], theirs or []
    gone = ((set(base) - set(mine)) | (set(base) - set(theirs))) - held
    shared = set(base) & set(mine) & set(theirs)
    old, my_order, their_order = ([x for x in version if x in shared] for version in (base, mine, theirs))
    if old != my_order != their_order != old:
        return None
    # Start from the side that reordered it. If neither did, from the one with something the other lacks, so that keeps its place.
    only_mine, only_theirs = set(mine) - set(theirs), set(theirs) - set(mine)
    mine_first = my_order != old or their_order == old and bool(only_mine & held or only_mine and not only_theirs)
    first, second = (mine, theirs) if mine_first else (theirs, mine)
    return [x for x in dict.fromkeys([*first, *second]) if x not in gone]


def _merge_doc(base, mine, theirs, held, gone):
    """One thing. Returns its new version for me, for them, what's agreed, and the keys in conflict."""
    for_me, for_them, agreed, conflicts = {}, {}, {}, []
    for key in {**base, **theirs, **mine}:   # in a steady order
        b, m, t = base.get(key), mine.get(key), theirs.get(key)
        if key.startswith("f:") and key[2:] in gone or key == "held":
            continue
        if key == "notes" and b is None and bool(m) != bool(t):   # blank on one side, and never agreed on, isn't a different note
            m, t = m or None, t or None
        if key == "query":
            b, m, t = (pairs and _query_as_seen(pairs, lambda field: field not in gone) for pairs in (b, m, t))
            # If it only broke because its field was deleted, and that waits for a decision, the filter hasn't really been changed.
            broken = b and _query_as_seen(b, lambda field: field not in held)
            m, t = (b if b and pairs == broken else pairs for pairs in (m, t))
        if key.startswith("f:") and key[2:] in held or key.startswith("ink:") and any(v and v[0] in held for v in (b, m, t)):
            for_me[key], for_them[key], agreed[key] = m, t, b   # what it points to is waiting for a decision, so this waits too
        elif same(key, m, t):
            m, t = t if m is None else m, m if t is None else t   # no tags on a new item, for one
            for_me[key], for_them[key], agreed[key] = m, t, t
        elif key == "tags":
            by_name = {t.lower(): t for t in [*(m or []), *(t or [])]}
            lost = {x.lower() for x in b or []} - ({x.lower() for x in m or []} & {x.lower() for x in t or []})
            for_me[key] = for_them[key] = agreed[key] = [by_name[x] for x in sorted(by_name) if x not in lost]
        elif key in LISTS and (both := _combine(b, m, t, held)) is not None:
            for_me[key] = for_them[key] = agreed[key] = both
        elif key not in LISTS and same(key, m, b):
            for_me[key] = for_them[key] = agreed[key] = t
        elif key not in LISTS and same(key, t, b):
            for_me[key] = for_them[key] = agreed[key] = m
        else:
            for_me[key], for_them[key], agreed[key] = m, t, b
            conflicts.append(key)
    inks = [key for key in for_me if key.startswith("ink:")]
    if any(sum(1 for key in inks if side.get(key) and side[key][2] is None) > 1 for side in (for_me, for_them)):   # two inks in one pen
        _keep_own(inks, base, mine, theirs, for_me, for_them, agreed)
        conflicts = [key for key in conflicts if key not in inks] + ["ink"]
    for side in (for_me, for_them, agreed):   # the order lists just the photos that are there
        there = [key[6:] for key, value in side.items() if key.startswith("photo:") and value]
        side["photos"] = [uid for uid in dict.fromkeys([*(side.get("photos") or []), *there]) if uid in there] or None
    return tuple({k: v for k, v in side.items() if v is not None} for side in (for_me, for_them, agreed)) + (conflicts,)


def _keep_own(keys, base, mine, theirs, for_me, for_them, agreed):
    for key in keys:
        for version, old in ((for_me, mine), (for_them, theirs), (agreed, base)):
            version[key] = old.get(key)


def _deletions(agreed, mine, theirs):
    """What was deleted on one side: what can go on the other too, and what was changed there, so someone has to decide."""
    touched = {True: _touched(agreed, mine), False: _touched(agreed, theirs)}
    gone, held = set(), set()
    for uid in agreed:
        if agreed[uid] is not None and (uid in mine) != (uid in theirs):
            (held if uid in touched[uid in mine] else gone).add(uid)
    return gone, held


def merge(agreed, mine, theirs):
    """`agreed` is {ID: doc, or None if the two sides never agreed on it}. The others are {ID: doc}, without what's been deleted."""
    result = Merged()
    gone, held = _deletions(agreed, mine, theirs)

    def where(uid):
        doc = mine.get(uid) or theirs.get(uid) or agreed.get(uid) or {}
        return doc.get("collection")

    def called(uid, doc=None):
        doc = doc or mine.get(uid) or theirs.get(uid) or {}
        return doc.get("title") or doc.get("name") or doc.get("label") or ""

    held |= {uid for uid in {**theirs, **mine} if where(uid) in held}   # a whole collection waits together
    merged = {}
    for uid in {**theirs, **mine}:
        home = where(uid)
        if home in gone:   # goes with its collection
            continue
        if home in held:
            result.agreed[uid] = (agreed.get(uid), theirs.get(uid))
        elif uid in gone:
            (result.to_me if uid in mine else result.to_them)[uid] = None
        elif uid in held:   # "held" makes sure it goes on waiting, whatever happens around it
            result.agreed[uid] = ({**agreed[uid], "held": 1}, theirs.get(uid))
            result.conflicts.append((uid, called(uid), "deleted"))
        else:
            base, m, t = (side.get(uid) or {} for side in (agreed, mine, theirs))
            merged[uid] = [*_merge_doc(base, m, t, held, gone), base, m, t]

    # Only one field can have each role. If both sides gave one out differently, each keeps its own.
    by_collection = {}
    for uid, parts in merged.items():
        if (parts[0] or parts[1]).get("kind") == "field":
            by_collection.setdefault(where(uid), []).append(uid)
    waiting = [uid for uid in held if (mine.get(uid) or theirs.get(uid) or {}).get("kind") == "field"]   # these keep their role where they still are
    for home, uids in by_collection.items():
        for side, docs in enumerate((mine, theirs)):
            roles = [merged[uid][side]["role"] for uid in uids if merged[uid][side].get("role")]
            roles += [docs[uid]["role"] for uid in waiting if uid in docs and where(uid) == home and docs[uid].get("role")]
            if len(roles) > len(set(roles)):
                for uid in uids:
                    for_me, for_them, base_now, conflicts, base, m, t = merged[uid]
                    _keep_own(("role", "pick_value"), base, m, t, for_me, for_them, base_now)
                    conflicts[:] = [key for key in conflicts if key not in ("role", "pick_value")]
                    if (m.get("role"), m.get("pick_value")) != (t.get("role"), t.get("pick_value")):
                        conflicts.append("role")
                for uid in uids:
                    for version in merged[uid][:3]:
                        for key in ("role", "pick_value"):
                            if version.get(key, "") is None:
                                del version[key]
                break

    here = merged.keys() | {uid for uid in mine if uid in held}
    there = merged.keys() | {uid for uid in theirs if uid in held}
    either = here | there
    for uid, (for_me, for_them, base_now, conflicts, _, m, t) in merged.items():
        for_me, for_them, base_now = as_seen(for_me, here), as_seen(for_them, there), as_seen(base_now, either)
        if not alike(for_me, m):
            result.to_me[uid] = for_me
        if not alike(for_them, t):
            result.to_them[uid] = for_them
        result.agreed[uid] = (base_now, for_them)
        result.conflicts += [(uid, called(uid, for_me), key) for key in conflicts]
    return result
