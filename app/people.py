"""Who each person is connected to, and the one-time links that connect them.

People can only share with someone they're connected to, and only see those people's names. A connection shares nothing by itself.
An admin can turn that off for the whole app, so that everyone can share with everyone. Children are different: they can
only ever share within their family, and connections and that setting make no difference to them.
"""
import hashlib
import json
import secrets

LINK_DAYS = 7
MOST_LINKS = 20   # waiting at once, for each person


def setting(db, name, usually=False):
    """An on or off choice an admin has made for the whole app."""
    row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
    return row["value"] == "1" if row else usually


def change_setting(db, name, on):
    db.execute("INSERT OR REPLACE INTO settings (name, value) VALUES (?, ?)", (name, "1" if on else "0"))


def open_to_all(db):
    """True if every adult can share with every other. It's off until an admin turns it on."""
    return setting(db, "open_sharing")


def set_open_to_all(db, on):
    if not on:   # nobody should lose something that's already shared with them, or their place in a family
        for one_id, other_id in db.execute("""SELECT owner_id, user_id FROM shares JOIN collections ON collections.id = collection_id
                                              UNION SELECT adult_id, person_id FROM family""").fetchall():
            connect(db, one_id, other_id)
    change_setting(db, "open_sharing", on)


# ---------- Who can share with whom ----------

def circle(db, child_id):
    """The IDs of everyone a child can share with: their adults, those adults' other children, and those adults' family."""
    return {row[0] for row in db.execute("""
        SELECT adult_id FROM guardians WHERE child_id = :id
        UNION SELECT others.child_id FROM guardians JOIN guardians others USING (adult_id) WHERE guardians.child_id = :id
        UNION SELECT person_id FROM family JOIN guardians USING (adult_id) WHERE child_id = :id""", {"id": child_id})} - {child_id}


def suits_children(db, one, other):
    """False if either is a child and the other isn't in their circle. This holds even when sharing is open to everyone."""
    return all(b["id"] in circle(db, a["id"]) for a, b in ((one, other), (other, one)) if a["role"] == "child")


def known_to(db, user_id):
    """Everyone this person can share with, by name. Nobody else's name is ever shown to them."""
    me = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if me["role"] == "child":
        ids = circle(db, user_id)
    else:
        adults = "SELECT id FROM users WHERE active" if open_to_all(db) else "SELECT other_id FROM connections WHERE user_id = :me"
        ids = {row[0] for row in db.execute(f"""
            SELECT id FROM users WHERE role != 'child' AND id IN ({adults})
            UNION SELECT child_id FROM guardians WHERE adult_id = :me OR adult_id IN (SELECT adult_id FROM family WHERE person_id = :me)""",
            {"me": user_id})} - {user_id}
    found = db.execute("SELECT * FROM users WHERE id IN (SELECT value FROM json_each(?)) ORDER BY fold(display_name), id", (json.dumps(list(ids)),))
    return [person for person in found.fetchall() if suits_children(db, me, person)]


def end_broken_shares(db):
    """Run after anything that could shrink a child's circle."""
    accounts = {row["id"]: row for row in db.execute("SELECT * FROM users")}
    for share in db.execute("SELECT collection_id, owner_id, user_id FROM shares JOIN collections ON collections.id = collection_id").fetchall():
        if not suits_children(db, accounts[share["owner_id"]], accounts[share["user_id"]]):
            stop_sharing(db, share["collection_id"], share["user_id"])


def turn(db, user_id, on):
    """Turns an account on or off. Turning it off signs them out, and keeps everything they've added."""
    db.execute("UPDATE users SET active = ? WHERE id = ?", (on, user_id))
    if not on:
        db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        forget_gifts(db, user_id)


def connect(db, one_id, other_id):
    db.executemany("INSERT OR IGNORE INTO connections (user_id, other_id) VALUES (?, ?)", [(one_id, other_id), (other_id, one_id)])


def disconnect(db, one_id, other_id):
    """Also ends anything they share with each other."""
    db.execute("DELETE FROM connections WHERE (user_id = :a AND other_id = :b) OR (user_id = :b AND other_id = :a)", {"a": one_id, "b": other_id})
    for owner_id, person_id in ((one_id, other_id), (other_id, one_id)):
        for row in db.execute("SELECT id FROM collections WHERE owner_id = ?", (owner_id,)).fetchall():
            stop_sharing(db, row["id"], person_id)
        db.execute("DELETE FROM family WHERE adult_id = ? AND person_id = ?", (owner_id, person_id))
    end_broken_shares(db)   # one person's children may have been sharing with the other


def stop_sharing(db, collection_id, person_id):
    if db.execute("DELETE FROM shares WHERE collection_id = ? AND user_id = ?", (collection_id, person_id)).rowcount:
        forget_gifts(db, person_id, collection_id)


def forget_gifts(db, user_id, collection_id=None):
    """For someone who has lost access, so what they marked isn't left taken for good."""
    db.execute("""DELETE FROM gifts WHERE user_id = ? AND (? IS NULL OR item_id IN (SELECT id FROM items WHERE collection_id = ?))""",
               (user_id, collection_id, collection_id))


# ---------- Links ----------

def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def make_link(db, user_id, kind):
    """Returns the secret part of a new link, or None if too many are waiting. It can't be shown again."""
    db.execute("DELETE FROM invites WHERE expires_at < datetime('now')")
    if db.execute("SELECT count(*) FROM invites WHERE user_id = ?", (user_id,)).fetchone()[0] >= MOST_LINKS:
        return None
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO invites (token_hash, user_id, kind, expires_at) VALUES (?, ?, ?, datetime('now', ?))",
               (_hash(token), user_id, kind, f"+{LINK_DAYS} days"))
    return token


def links_of(db, user_id):
    return db.execute("SELECT * FROM invites WHERE user_id = ? AND expires_at > datetime('now') ORDER BY id", (user_id,)).fetchall()


def find_link(db, token, kind):
    """The link and who made it, or None if it's been used, cancelled or has expired."""
    return db.execute("""SELECT invites.*, display_name FROM invites JOIN users ON users.id = user_id
                         WHERE token_hash = ? AND kind = ? AND expires_at > datetime('now') AND active""", (_hash(token), kind)).fetchone()


def use_up(db, link):
    """True for only one of two people who open the same link at once."""
    return db.execute("DELETE FROM invites WHERE id = ?", (link["id"],)).rowcount == 1
