"""The desktop app's page for connecting to a server."""
import json
import socket

from fastapi import APIRouter, Depends, HTTPException, Request

from app import config, server, settings, syncing
from app.auth import Admin
from app.computers import LONGEST_NAME
from app.db import DB
from app.pages import Form, go, render


def on_the_desktop():
    if not config.DESKTOP:   # otherwise people could make a server send requests to other machines on its network
        raise HTTPException(404)


MOST_AT_ONCE = 100
router = APIRouter(prefix="/server", dependencies=[Depends(on_the_desktop)])


def page(request, db, user, **values):
    saved = server.current(db)
    if saved and not saved["connected_at"]:
        try:
            values["link"], values["code"] = server.approval(saved)
        except server.Problem as problem:
            values["error"] = str(problem)
    return render(request, "server.html", db, user, server=saved, waiting=json.loads(saved["waiting"]) if saved else [], usual_name=socket.gethostname()[:LONGEST_NAME],
                  by_itself=settings.syncs_itself(db), trouble=syncing.last["trouble"], **values)


@router.get("")
def show(request: Request, db: DB, user: Admin):
    if not syncing.wait(0):
        return page(request, db, user, working=syncing.job)
    if syncing.job["ask"]:
        return page(request, db, user, asks=True)
    worked, message = syncing.job["said"] or (True, None)
    syncing.job["said"] = None   # shown once
    return page(request, db, user, **{"saved" if worked else "error": message} if message else {})


@router.post("")
def start(request: Request, db: DB, user: Admin, form: Form):
    typed = {"address": str(form.get("address", "")), "name": " ".join(str(form.get("name", "")).split())[:LONGEST_NAME]}
    if server.current(db):
        raise HTTPException(409, "This computer already has a server. Disconnect from it first.")
    try:
        if not typed["name"] or not typed["name"].isprintable():
            raise server.Problem("Give this computer a name.")
        server.start(db, server.tidy_address(typed["address"]), typed["name"])
    except server.Problem as problem:
        return page(request, db, user, status=422, error=str(problem), typed=typed)
    return go("/server")


@router.post("/check")
def check(request: Request, db: DB, user: Admin):
    if server.current(db):
        try:
            server.check(db)
        except server.Problem as problem:
            return page(request, db, user, status=502, error=str(problem))
    return go("/server")


@router.post("/automatic")
def automatic(request: Request, db: DB, user: Admin, form: Form):
    settings.set_syncs_itself(db, form.get("on") == "1")
    return page(request, db, user, saved=True)


@router.post("/sync")
def sync(user: Admin):
    return sync_now(user)


def sync_now(user, answers=None):
    syncing.start(user["id"], answers)
    syncing.wait(5)   # usually long enough to go straight to the result
    return go("/server/matches" if syncing.wait(0) and syncing.job["ask"] else "/server")


@router.get("/matches")
def matches(request: Request, db: DB, user: Admin):
    return matches_page(request, db, user)


def matches_page(request, db, user, **values):
    ask = syncing.job["ask"]
    return render(request, "matches.html", db, user, ask=ask, asked=ask.shown[:MOST_AT_ONCE], **values) if ask else go("/server")


@router.post("/matches")
def match(request: Request, db: DB, user: Admin, form: Form):
    """Answers are checked against what's really there when it syncs, so a wrong one only means being asked again."""
    answers = {name.removeprefix("same/"): str(value) for name, value in form.items() if name.startswith("same/")}
    if not syncing.job["ask"]:
        return go("/server")
    chosen = [value for value in answers.values() if value]
    if not answers:
        return matches_page(request, db, user, status=422, error="Choose an answer first.")
    if len(chosen) != len(set(chosen)):
        return matches_page(request, db, user, status=422, error="Two of your collections can't both be combined with the same one. Choose it for one of them, and keep the other separate.")
    return sync_now(user, answers)


def decisions_page(request, db, user, **values):
    state = syncing.waiting(user["id"])
    photos = {row["uid"]: row["row_id"] for row in db.execute("SELECT uid, row_id FROM synced WHERE kind = 'image' AND owner_id = ? AND row_id IS NOT NULL", (user["id"],))}
    return render(request, "decisions.html", db, user, decisions=[state.about(uid, key) for uid, key in state.conflicts[:MOST_AT_ONCE]],
                  total=len(state.conflicts), photo_ids=photos, **values)


@router.get("/decisions")
def decisions(request: Request, db: DB, user: Admin):
    return decisions_page(request, db, user)


@router.post("/decisions")
def decide(request: Request, db: DB, user: Admin, form: Form):
    choices = {}
    for name, side in form.items():
        what, _, rest = name.partition("/")
        uid, _, key = rest.partition("/")
        if what == "pick" and side in ("mine", "theirs") or what == "pick" and side == "written" and key == "notes":
            choices[uid, key] = (side, form.get(f"seen/{rest}"), str(form.get(f"text/{rest}", "")).strip())
    if not choices:
        return decisions_page(request, db, user, status=422, error="Choose a side for at least one of these.")
    try:
        outdated = syncing.settle(user["id"], choices)
    except server.Problem as problem:
        return decisions_page(request, db, user, status=409, error=str(problem))
    if outdated:
        return decisions_page(request, db, user, status=409, error="Some of these changed since you opened this page, so they're still waiting. Look at them again. Your other choices are saved.")
    return sync_now(user)


@router.post("/disconnect")
def disconnect(request: Request, db: DB, user: Admin):
    if not syncing.wait(5):
        raise HTTPException(409, "It's syncing right now. Try again once it has finished.")
    told = server.disconnect(db)
    syncing.job.update(ask=None, answers={})
    syncing.last.update(number=None, trouble=None)
    return page(request, db, user, saved="Disconnected. Your collections are still on this computer." if told else
                "Disconnected here, but the server couldn't be told. Remove this computer on your account page there too.")
