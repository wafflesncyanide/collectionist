"""Child accounts: who looks after them, and what changes when they start and stop being one.

Who a child can share with is worked out in people.py, by `circle`.
"""
from app import people

MOST_CHILDREN = 20   # for each adult


def children_of(db, adult_id):
    return db.execute("SELECT users.* FROM guardians JOIN users ON users.id = child_id WHERE adult_id = ? ORDER BY fold(display_name), id",
                      (adult_id,)).fetchall()


def adults_of(db, child_id):
    return db.execute("SELECT users.* FROM guardians JOIN users ON users.id = adult_id WHERE child_id = ? ORDER BY fold(display_name), id",
                      (child_id,)).fetchall()


def has_siblings(db, child_id):
    return any(len(children_of(db, adult["id"])) > 1 for adult in adults_of(db, child_id))


def look_after(db, adult_id, child_id):
    db.execute("INSERT OR IGNORE INTO guardians (child_id, adult_id) VALUES (?, ?)", (child_id, adult_id))


def stop_looking_after(db, adult_id, child_id):
    """Returns False if they're the only adult, because a child always has one."""
    if len(adults_of(db, child_id)) < 2:
        return False
    db.execute("DELETE FROM guardians WHERE child_id = ? AND adult_id = ?", (child_id, adult_id))
    people.end_broken_shares(db)
    return True


def set_family(db, adult_id, person_id, on):
    if on:
        db.execute("INSERT OR IGNORE INTO family (adult_id, person_id) VALUES (?, ?)", (adult_id, person_id))
    else:
        db.execute("DELETE FROM family WHERE adult_id = ? AND person_id = ?", (adult_id, person_id))
        people.end_broken_shares(db)


def graduate(db, child_id, keep_family):
    """Turns a child account into a regular one. `keep_family` lets it go on sharing with its brothers and sisters."""
    adults = adults_of(db, child_id)
    sharing_with = db.execute("""SELECT user_id AS id FROM shares JOIN collections ON collections.id = collection_id WHERE owner_id = :id
                                 UNION SELECT owner_id FROM shares JOIN collections ON collections.id = collection_id WHERE user_id = :id""",
                              {"id": child_id}).fetchall()
    db.execute("DELETE FROM guardians WHERE child_id = ?", (child_id,))
    db.execute("UPDATE users SET role = 'member' WHERE id = ?", (child_id,))
    for person in [*adults, *sharing_with]:
        people.connect(db, child_id, person["id"])
    if keep_family:
        for adult in adults:
            if children_of(db, adult["id"]):
                set_family(db, adult["id"], child_id, True)
    people.end_broken_shares(db)


def make_child(db, person_id, adult_id):
    """Turns a regular account into a child's, or gives a child a different adult in place of the ones it had."""
    db.execute("UPDATE users SET role = 'child' WHERE id = ?", (person_id,))
    for statement in ("DELETE FROM guardians WHERE child_id = :id", "DELETE FROM connections WHERE user_id = :id OR other_id = :id",
                      "DELETE FROM family WHERE adult_id = :id", "DELETE FROM invites WHERE user_id = :id",
                      "DELETE FROM discogs_accounts WHERE user_id = :id", "DELETE FROM ink_tokens WHERE user_id = :id", "DELETE FROM computers WHERE user_id = :id", "UPDATE collections SET wants_name = NULL WHERE owner_id = :id"):
        db.execute(statement, {"id": person_id})
    look_after(db, adult_id, person_id)
    people.end_broken_shares(db)
