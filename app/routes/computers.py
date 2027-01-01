"""The server's side of the desktop app: approving and removing computers, and the addresses the app itself uses to sync."""
import json
import sqlite3
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response

from app import computers, config, images, portable
from app.auth import Adult
from app.db import DB
from app.pages import Form, go, render


def on_a_server():
    if config.DESKTOP:   # a desktop app connects to a server, never to another desktop app
        raise HTTPException(404)


router = APIRouter(dependencies=[Depends(on_a_server)])
Computer = Annotated[sqlite3.Row, Depends(computers.whose)]


@router.get("/computers/new")
def show_request(request: Request, db: DB, user: Adult):
    key_hash, name = computers.read(request.query_params)
    return render(request, "computer.html", db, user, key=key_hash, name=name, code=computers.code(key_hash), done=computers.find(db, key_hash))


@router.post("/computers")
def approve(db: DB, user: Adult, form: Form):
    key_hash, name = computers.read(form)
    if not computers.find(db, key_hash):
        computers.approve(db, user["id"], key_hash, name)
    return go(f"/computers/new?key={key_hash}&name=done")


@router.post("/computers/{computer_id}/remove")
def remove(db: DB, user: Adult, computer_id: int):
    computers.remove(db, user["id"], computer_id)
    return go("/account#computers")


@router.get("/sync/hello")
def hello(user: Computer):
    return {"app": "collectionist", "sync": computers.SYNC, "person": user["display_name"]}


@router.post("/sync/goodbye")
def goodbye(db: DB, user: Computer):
    computers.remove(db, user["id"], user["computer_id"])
    return {"app": "collectionist", "sync": computers.SYNC}


def _now(db, user):
    """Each account has a history of its own, so a computer that's approved for a different one starts afresh."""
    row = db.execute("SELECT history, number FROM sync").fetchone()
    return {"history": f"{row['history']}-{user['id']}", "number": row["number"]}


@router.get("/sync/changes")
def changes(db: DB, user: Computer, since: int = 0, history: str = ""):
    """What changed in this person's own collections after a number, or everything if the history isn't the one they know."""
    db.execute("BEGIN")   # so it's all from the same moment
    now = _now(db, user)
    if history != now["history"] or not 0 <= since <= now["number"]:
        since = 0
    return Response(json.dumps({"app": "collectionist", "sync": computers.SYNC, "history": now["history"], "number": now["number"],
                                "things": portable.docs(db, user["id"], since), "deleted": portable.deleted(db, user["id"], since)}), media_type="application/json")


async def _read_body(request: Request):
    """Stops reading once too much has been sent."""
    parts, size = [], 0
    async for part in request.stream():
        size += len(part)
        if size > config.MAX_SYNC_MB * 1024 * 1024:
            raise HTTPException(413, "That's too much to sync at once.")
        parts.append(part)
    return b"".join(parts)


@router.post("/sync/changes")
def save_changes(db: DB, user: Computer, after: BackgroundTasks, body: Annotated[bytes, Depends(_read_body)]):
    """Saves everything the computer sent, or nothing. It says which number it was going by, and has to look again if that's old."""
    try:
        sent = json.loads(body)
        history, number, things = sent["history"], sent["number"], dict(sent["things"])
    except (ValueError, KeyError, TypeError, RecursionError):
        raise HTTPException(400, "It didn't make sense.") from None
    db.execute("BEGIN IMMEDIATE")   # nothing else can change from here on
    now = _now(db, user)
    newer = db.execute("SELECT 1 FROM synced WHERE owner_id = ? AND changed > ?", (user["id"], number if type(number) is int else -1)).fetchone()
    if history != now["history"] or newer:
        raise HTTPException(409, "Something changed here since then.")
    try:
        new, old = portable.write(db, user["id"], things)
        images.place(new, images.incoming(user["id"]))
    except portable.Bad as error:
        raise HTTPException(400, str(error)) from error
    except (sqlite3.IntegrityError, OverflowError) as error:
        raise HTTPException(400, "It doesn't fit with what's here.") from error
    after.add_task(images.delete, old)   # runs once the change is saved
    return {"app": "collectionist", "sync": computers.SYNC, "number": _now(db, user)["number"]}


# ---------- Photos ----------
# The desktop sends new ones first. They wait in a folder until the changes that use them are saved.

@router.post("/sync/photos/missing")
def missing_photos(user: Computer, body: Annotated[bytes, Depends(_read_body)]):
    """Which of these photos still have to be sent."""
    try:
        names = [name for name in json.loads(body)["names"] if images.NAME.fullmatch(name)]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise HTTPException(400, "It didn't make sense.") from None
    folder = images.incoming(user["id"])
    return {"app": "collectionist", "sync": computers.SYNC, "missing": [name for name in names if not images.is_here(name, folder)]}


@router.put("/sync/photos/{name}")
def receive_photo(user: Computer, name: str, body: Annotated[bytes, Depends(_read_body)]):
    try:
        if not images.NAME.fullmatch(name) or not images.is_here(name, images.incoming(user["id"])):   # `receive` refuses a bad name
            images.receive(name, body, images.incoming(user["id"]))
    except images.BadImage as error:
        raise HTTPException(400, str(error)) from error
    return {"app": "collectionist", "sync": computers.SYNC}


@router.get("/sync/photos/{name}")
def send_photo(db: DB, user: Computer, name: str):
    """Only photos in this person's own collections."""
    mine = db.execute("""SELECT 1 FROM images JOIN items ON items.id = item_id JOIN collections ON collections.id = collection_id
                         WHERE images.name = ? AND owner_id = ?""", (name, user["id"])).fetchone()
    if not mine or not images.path(name).exists():
        raise HTTPException(404)
    return FileResponse(images.path(name), media_type="image/jpeg")
