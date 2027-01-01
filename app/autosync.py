"""Syncs the desktop app by itself: when it opens, soon after something changes here, and now and then for changes made elsewhere.

It starts the same sync as the button, and never decides anything for anyone. The first sync, and the first after restoring a
backup, are always left to the person, because those can bring together things that are very different.
"""
import re
import threading
import time
from contextlib import contextmanager

from app import auth, config, db as database, server, settings, syncing

LOOK, QUIET, EVERY, RETRY = 5, 15, 600, 300   # seconds: between looks, without changes before sending them, between syncs, and after one failed
# Pages with a form that saves everything on it. If a sync changed the same thing in the meantime, saving would undo that without
# anyone noticing, so nothing syncs by itself while one is open. The app has only one window, so there's only ever one page.
EDITING = re.compile(r"/items/\d+/edit|/collections/\d+/settings|/shelves/\d+|/imports/\d+|/server/.+")
state = {"editing": False, "tried": None, "number": None, "changed": 0}


def opened(path):
    """The window is going to this page."""
    state["editing"] = bool(EDITING.fullmatch(path))


def refused():
    """A form came back with something to correct, so it's still open."""
    state["editing"] = True


def editing():
    return state["editing"]


def look(now):
    """Starts a sync if it's time for one. Returns whether it did."""
    db = database.connect()
    try:
        saved, owner = server.current(db), auth.owner(db)
        number, on = db.execute("SELECT number FROM sync").fetchone()["number"], settings.syncs_itself(db)
    finally:
        db.close()
    if number != state["number"]:   # something changed here
        state.update(number=number, changed=now)
    if syncing.last["held"]:   # it stopped for someone who had started editing, so it's still due
        syncing.last["held"], state["tried"] = False, None
    if not (on and owner and saved and saved["connected_at"] and saved["history"]) or syncing.job["ask"] or editing() or not syncing.wait(0):
        return False
    failed = syncing.last["trouble"]
    unsent = number != syncing.last["number"] and now - state["changed"] >= QUIET and not failed
    if state["tried"] is not None and now - state["tried"] < (RETRY if failed else EVERY) and not unsent:
        return False
    state["tried"] = now
    syncing.start(owner["id"], hold=editing)
    return True


def _keep_looking(stop):
    while not stop.wait(LOOK):
        try:
            look(time.monotonic())
        except Exception:   # such as a full disk. Better to try again than to stop for good
            syncing.log.exception("Couldn't check whether to sync")


@contextmanager
def running():
    """Only in the desktop app's own window. Elsewhere this does nothing."""
    stop = threading.Event()
    if config.WINDOW_KEY:
        state.update(editing=False, tried=None, number=None, changed=0)
        threading.Thread(target=_keep_looking, args=(stop,), daemon=True, name="autosync").start()
    try:
        yield
    finally:
        stop.set()
