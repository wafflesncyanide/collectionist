"""Checklists: which cards are in a set. People paste them in, and an admin can approve one for everyone.

Until then only the person who added it and their people can use it. That matters most for children, who should only
see text from their family or that an admin has read or chosen. An admin can also load whole games' worth from open
sources, which is in library.py. Those have a "game" and no owner, and nobody can change them.
"""
import json
import re

from fastapi import HTTPException

from app import people

MOST_LISTS, MOST_CARDS, MOST_TEXT, LONGEST_LINE = 200, 5000, 300_000, 500
# "*+" never goes back to try a shorter match, which would be slow on long runs of the same thing.
NUMBER = r"#?\s*([A-Za-z/-]*+\d[A-Za-z0-9/-]*+|[A-Z]{1,5}-[A-Z]{1,4}(?![\w]))"
ROOKIE = re.compile(r"(?<![\s,(\[-])[\s,(\[-]*+\b(?:RC|rookie)\b[)\]]*\s*$", re.IGNORECASE)
# The last comma or dash comes before the team, unless it's followed by the end of a name, such as "Jr."
BEFORE_TEAM = re.compile(r"(?:\s*,\s*+|\s+[-–—]\s++)(?!(?:jr|sr|ii|iii|iv)\b\.?\s*(?:$|,|\s[-–—]\s))", re.IGNORECASE)


def key(number):
    """A card number in its plainest form, so that "23" matches "#023" and "23/102", and "b1" matches "β001"."""
    number = re.sub(r"[\s#]+", "", str(number)).casefold().replace("β", "b")
    return re.sub(r"(?<!\d)0+(?=\d)", "", re.sub(r"(?<=.)/[a-z]*\d+$", "", number))


def read_line(line):
    """A card, or None if the line doesn't look like one."""
    if len(line) > LONGEST_LINE:   # the patterns above are slow on long lines
        return None
    if "|" in line or "\t" in line:   # already in columns
        number, player, team, *rest = [part.strip().strip('"') for part in re.split(r"[|\t]", line)] + ["", ""]
        rookie = any(ROOKIE.fullmatch(part) for part in rest if part)
        if not re.fullmatch(NUMBER, number):
            return None
        number = number.lstrip("# ")
    else:
        match = re.match(NUMBER + r"(?:[.):,]\s*|\s+[-–—]\s+|\s+)(.+)", line)
        if not match:
            return None
        number, rest = match[1], match[2].replace('"', "")
        rookie, rest = bool(ROOKIE.search(rest)), ROOKIE.sub("", rest)
        breaks = list(BEFORE_TEAM.finditer(rest))
        player, team = (rest[:breaks[-1].start()], rest[breaks[-1].end():]) if breaks else (rest, "")
    if ROOKIE.search(player):
        player, rookie = ROOKIE.sub("", player), True
    player, team = player.strip(" ,"), team.strip(" ,")
    if not player or len(player) > 200 or len(team) > 200 or len(number) > 30:
        return None
    return {"key": key(number), "number": number, "player": player, "team": team, "rookie": rookie}


def read(text):
    """Returns the cards, and the lines that were left out."""
    cards, left_out = {}, []
    for line in filter(None, map(str.strip, text.splitlines())):
        card = read_line(line)
        if not card or card["key"] in cards or len(cards) >= MOST_CARDS:
            left_out.append(line[:200])
        else:
            cards[card["key"]] = card
    return list(cards.values()), left_out


def as_text(cards):
    """The opposite of `read`, for changing a checklist."""
    return "\n".join(" | ".join([c["number"], c["player"], c["team"], *(["RC"] if c["rookie"] else [])]).rstrip(" |") for c in cards)


# ---------- Who can use and change one ----------

ALLOWED = """SELECT checklists.*, display_name AS owner_name, owner_id IN (SELECT value FROM json_each(:ids)) AS known
             FROM checklists LEFT JOIN users ON users.id = owner_id
             WHERE (state = 'everyone' OR owner_id IN (SELECT value FROM json_each(:ids)) OR (state = 'suggested' AND :admin))"""


def _allowed(db, user, more="", **values):
    """The checklists this person can use. "known" says whether they may see who added it."""
    ids = json.dumps([user["id"], *(p["id"] for p in people.known_to(db, user["id"]))])
    return db.execute(f"{ALLOWED} {more}", {"ids": ids, "admin": user["role"] == "admin", **values}).fetchall()


def pasted(db, user):
    """Everything this person can open except the library, newest set first."""
    return _allowed(db, user, "AND game IS NULL ORDER BY year DESC, fold(name), checklists.id")


# An admin can open a stranger's suggestion to read it, but isn't offered it until it's approved.
OFFERED = "AND (state != 'suggested' OR owner_id IN (SELECT value FROM json_each(:ids)))"


def choices(db, user, games=None):
    """The ones to offer someone. `games` leaves out the library's other games."""
    return _allowed(db, user, f"{OFFERED} AND (:games IS NULL OR game IS NULL OR game IN (SELECT value FROM json_each(:games)))",
                    games=None if games is None else json.dumps(games))


def search(db, user, text, games=None, most=50):
    """Finds sets by name, year or a game's own code. Special cards inside a set come after whole sets."""
    words = re.sub(r"\b(\d{4})-\d\d(\d\d)?\b", r"\1", text.casefold()).split()   # "2023-24" is saved as 2023
    found = [c for c in choices(db, user, games) if all(w in f"{c['year'] or ''} {c['name']} {c['source_id'] or ''}".casefold() for w in words)]
    exact = " ".join(words)
    return sorted(found, key=lambda c: (c["name"].casefold() != exact, c["part"], -(c["year"] or 0), c["name"].casefold()))[:most]


def get(db, user, checklist_id):
    found = _allowed(db, user, "AND checklists.id = :id", id=checklist_id)
    if not found:
        raise HTTPException(404)
    return found[0]


def can_change(user, checklist):
    """Once everyone can use one, only admins can change it. Otherwise it could be swapped for something nobody has read."""
    if checklist["game"]:
        return False
    if user["role"] == "admin" and checklist["state"] != "private":
        return True
    return checklist["owner_id"] == user["id"] and checklist["state"] != "everyone"


def waiting(db):
    return db.execute("SELECT count(*) FROM checklists WHERE state = 'suggested'").fetchone()[0]


def cards(db, checklist_id):
    return db.execute("SELECT * FROM checklist_cards WHERE checklist_id = ? ORDER BY position", (checklist_id,)).fetchall()


def card(db, checklist_id, number):
    return db.execute("SELECT * FROM checklist_cards WHERE checklist_id = ? AND key = ?", (checklist_id, key(number))).fetchone()


def named(db, checklist_id, text, most=12):
    """Cards by name, for ones with no printed number, such as Magic before 1998. An exact name beats part of one."""
    text = " ".join(text.split()).casefold()
    found = [c for c in cards(db, checklist_id) if len(text) > 1 and text in c["player"].casefold()]
    return ([c for c in found if c["player"].casefold() == text] or found)[:most]


def save_cards(db, checklist_id, found):
    db.execute("DELETE FROM checklist_cards WHERE checklist_id = ?", (checklist_id,))
    db.executemany("""INSERT INTO checklist_cards (checklist_id, key, position, number, player, team, rookie, rarity)
                      VALUES (:list, :key, :position, :number, :player, :team, :rookie, :rarity)""",
                   [{"team": "", "rookie": False, "rarity": "", **c, "list": checklist_id, "position": n} for n, c in enumerate(found)])
    db.execute("UPDATE checklists SET size = ? WHERE id = ?", (len(found), checklist_id))
