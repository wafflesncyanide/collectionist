"""The server's side of the desktop app: which computers someone has connected, and whether a request comes from one.

The computer makes its own long random key and only ever shows the server a hash of it while asking to be approved.
So there's nothing worth stealing in the address it opens, and nothing is saved here until someone signed in approves it.
"""
import re

from fastapi import HTTPException, Request

from app import auth
from app.db import DB

SYNC = 3   # goes up when older desktop apps and servers can no longer understand each other
LONGEST_NAME = 60


def code(key_hash):
    """A short form both screens show, so people can see they're approving the right computer."""
    return f"{key_hash[:3]} {key_hash[3:6]}".upper()


def read(values):
    """Returns (key hash, computer name) from the approval page's address or form."""
    key_hash, name = str(values.get("key", "")), " ".join(str(values.get("name", "")).split())[:LONGEST_NAME]
    if not re.fullmatch(r"[0-9a-f]{64}", key_hash) or not name or not name.isprintable():
        raise HTTPException(400, "That link isn't complete. Start again from the desktop app.")
    return key_hash, name


def find(db, key_hash):
    return db.execute("SELECT * FROM computers WHERE key_hash = ?", (key_hash,)).fetchone()


def of(db, user_id):
    return db.execute("SELECT * FROM computers WHERE user_id = ? ORDER BY id", (user_id,)).fetchall()


def approve(db, user_id, key_hash, name):
    db.execute("INSERT INTO computers (user_id, name, key_hash) VALUES (?, ?, ?)", (user_id, name, key_hash))


def remove(db, user_id, computer_id):
    db.execute("DELETE FROM computers WHERE id = ? AND user_id = ?", (computer_id, user_id))


def whose(request: Request, db: DB):
    """The person whose computer sent this request. Their account has to be on, and not a child's."""
    kind, _, key = request.headers.get("authorization", "").partition(" ")
    user = kind == "Bearer" and db.execute(
        """SELECT users.*, computers.id AS computer_id FROM computers JOIN users ON users.id = user_id
           WHERE key_hash = ? AND active AND role != 'child'""", (auth.hash_token(key),)).fetchone()
    if not user:
        raise HTTPException(401, "This computer isn't connected.")
    db.execute("UPDATE computers SET last_seen = CURRENT_TIMESTAMP WHERE id = ?", (user["computer_id"],))
    db.commit()   # or the whole app would have to wait while a big sync arrives
    return user
