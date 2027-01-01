"""One sync, run by the desktop app: read the server's changes, compare, send ours, then save theirs here.

It's safe to stop at any point. The server saves everything we send or nothing, and so does this computer. If the connection
drops after the server saved but before we heard back, next time both sides simply turn out to have the same thing.
"""
import json
import logging
import shutil
import sqlite3
import threading
from contextlib import contextmanager

from app import backups, decisions, db as database, images, merge, pairing, portable, server

TRIES = 7
log = logging.getLogger("uvicorn.error")
_one = threading.Lock()
_starting = threading.Lock()
_finished = threading.Event()
_finished.set()
# How far it has got, and how the last one in the background went: (worked, message). "ask" is what it needs to know before it can go
# on (see pairing.py), and "answers" is what people have said so far. If the app is closed in between, it simply asks again.
job = {"photos": 0, "sent": 0, "said": None, "ask": None, "answers": {}}
# For autosync.py: the change counter here when it last synced, why the last one that started by itself failed, and whether it stopped
# because someone was editing.
last = {"number": None, "trouble": None, "held": False}


class Held(Exception):
    """Someone started editing, so this can wait."""


def start(user_id, answers=None, hold=None):
    """Syncs in the background, because the first time can mean a lot of photos. One that starts by itself gives `hold`, which says
    whether someone is editing right now. It doesn't say how it went unless there's something to do about it."""
    with _starting:
        if not _finished.is_set():
            return
        _finished.clear()
    job.update(photos=0, sent=0, ask=None, answers=job["answers"] | (answers or {}))
    if not hold:
        job["said"] = None
    threading.Thread(target=_work, args=(user_id, hold), daemon=True, name="sync").start()


def wait(seconds):
    """Returns whether it finished in that time."""
    return _finished.wait(seconds)


def _work(user_id, hold):
    try:
        here, there, left = run(user_id, job["answers"], hold)
        job["answers"], last["trouble"] = {}, None
        if hold:
            return
        count = lambda n: f"{n} change{'' if n == 1 else 's'}"
        job["said"] = (True, f"Synced. {count(here)} came to this computer, and {count(there)} went to the server." if here or there else "Synced. Nothing had changed.")
        if left:
            job["said"] = (True, job["said"][1].replace("Nothing had", "Nothing else had") + f" {len(left)} need{'s' if len(left) == 1 else ''} your decision.")
    except Held:
        last["held"] = True
    except pairing.Ask as question:
        job["ask"] = question
    except server.NotApproved:
        db = database.connect()
        db.execute("UPDATE server SET connected_at = NULL")
        db.commit()
        db.close()
        job["said"] = (False, "The server no longer accepts this computer. Approve it again to go on syncing.")
    except Exception as problem:
        if not isinstance(problem, server.Problem):
            log.exception("The sync stopped")
            problem = "Something went wrong, so the sync stopped. Nothing was half saved."
        if hold:
            last["trouble"] = str(problem)
        else:
            job["said"] = (False, str(problem))
    finally:
        _finished.set()


def run(user_id, answers=None, hold=None):
    """Returns (how many things changed here, how many on the server, what needs a decision). Raises pairing.Ask if it needs answers."""
    if not _one.acquire(blocking=False):
        raise server.Problem("It's already syncing. Give it a moment.")
    try:
        for _ in range(TRIES):   # starts again if something changes on either side while it's working
            done = _try(user_id, answers or {}, hold)
            if done:
                return done
        raise server.Problem("Things kept changing while syncing. Try again in a minute.")
    except (portable.Bad, images.BadImage, sqlite3.IntegrityError) as error:
        reason = error if not isinstance(error, sqlite3.IntegrityError) else "The server sent something that doesn't fit together."
        raise server.Problem(f"Nothing was changed on this computer. {reason}") from error
    finally:
        _one.release()


def _number(db):
    return db.execute("SELECT number FROM sync").fetchone()["number"]


def _known(db):
    """{ID: (what both sides last agreed on, what the server has)}"""
    return {row["uid"]: (json.loads(row["base"] or "null"), json.loads(row["theirs"] or "null")) for row in db.execute("SELECT * FROM agreed")}


def _read(user_id):
    """Everything here, all from the same moment."""
    db = database.connect()
    try:
        db.execute("BEGIN")
        return server.current(db), _number(db), portable.docs(db, user_id), _known(db)
    finally:
        db.close()


def _theirs(known, answer, fresh):
    """What the server has now: what it had last time, with its changes since."""
    theirs = {} if fresh else {uid: doc for uid, (_, doc) in known.items() if doc is not None}
    theirs.update(answer["things"])
    for uid in answer["deleted"]:
        theirs.pop(uid, None)
    return {uid: doc for uid, doc in theirs.items() if doc.get("collection", uid) in theirs}   # a collection takes everything with it


def _try(user_id, answers, hold):
    saved, number, mine, known = _read(user_id)
    if not saved or not saved["connected_at"]:
        raise server.Problem("This computer isn't connected to a server.")
    answer = server.changes(saved)
    # The first time, or after the server was restored from a backup, there's nothing to go by. Differences are then conflicts,
    # and things only one side has are added to the other, so nothing is lost.
    fresh = answer["history"] != saved["history"]
    for doc in answer["things"].values():
        portable.check(doc)
    theirs = _theirs(known, answer, fresh)
    if hold and hold():
        raise Held
    if _pair_up(user_id, number, mine, theirs, known, answers):
        return None   # something here has a new ID now, so start again
    result = merge.merge({} if fresh else {uid: base for uid, (base, _) in known.items()}, mine, theirs)

    _swap_photos(saved, images.incoming(user_id), mine, theirs, result)
    their_number = answer["number"]
    if result.to_them:
        their_number = server.send(saved, answer["history"], their_number, result.to_them)
        if their_number is None:   # someone changed something there since we asked
            return None
    return _save(user_id, saved, number, mine, known, answer["history"], their_number, result, hold)


def _pair_up(user_id, number, mine, theirs, known, answers):
    """Asks about things made separately on both sides that may be the same, and joins those that are. Returns whether it joined any."""
    for kind in ("collections", "items"):   # in this order, as items are only compared within one collection
        pairs = getattr(pairing, kind)(mine, theirs, known)
        if left := pairing.unanswered(pairs, answers):
            raise pairing.Ask(kind, getattr(pairing, f"show_{kind}")(left, mine, theirs))
        joined = {pair.uid: answers[pair.uid] for pair in pairs if answers[pair.uid]}
        if joined:
            backups.before_sync()
            db = database.connect()
            try:
                db.execute("BEGIN IMMEDIATE")
                old = getattr(pairing, f"join_{kind}")(db, user_id, joined, mine, theirs) if _number(db) == number else []
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()
            images.delete(old)
            return True
    return False


@contextmanager
def paused():
    """Nothing can sync while something bigger is going on."""
    if not _one.acquire(timeout=5):
        raise server.Problem("It's syncing right now. Try again once it has finished.")
    try:
        yield
    finally:
        _one.release()


def waiting(user_id):
    """What needs a decision, worked out from what's known here, without asking the server."""
    _, _, mine, known = _read(user_id)
    return decisions.State(known, mine)


def settle(user_id, choices):
    """Applies choices: {(ID, key): (side, what the person was shown, their own text)}. Returns how many had changed since, and still wait."""
    if not _one.acquire(timeout=5):
        raise server.Problem("It's syncing right now. Try again once it has finished.")
    db = database.connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        known = _known(db)
        state = decisions.State(known, portable.docs(db, user_id))
        fine = [(uid, key) for uid, key in state.conflicts if (uid, key) in choices and state.seen(uid, key) == choices[uid, key][1]]
        for uid, key in sorted(fine, key=lambda pair: pair[1] == "deleted"):   # those last, because they can take others with them
            side, _, text = choices[uid, key]
            state.choose(uid, key, side, text)
        old, changes = [], state.changes_here()
        if changes:
            backups.before_sync()
            _, old = portable.write(db, user_id, changes)
        _remember(db, known, {uid: (base, state.theirs.get(uid)) for uid, base in state.base.items()})
        left = merge.merge(state.base, portable.docs(db, user_id), state.theirs).conflicts
        db.execute("UPDATE server SET waiting = ?", (_names(left),))
        db.commit()
    except portable.Bad as error:
        db.rollback()
        raise server.Problem(f"That couldn't be saved, so nothing was changed. {error}") from error
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
        _one.release()
    images.delete(old)
    return len(choices) - len(fine)


def _names(conflicts):
    return json.dumps(sorted({name for _, name, _ in conflicts}, key=str.casefold))


def _photo_names(docs):
    return {value[0] for doc in docs if doc for key, value in doc.items() if key.startswith("photo:")}


def _swap_photos(saved, folder, mine, theirs, result):
    """Gets and sends the files of new photos, before anything that mentions them is saved. Ones that made it aren't sent again."""
    to_get = [name for name in _photo_names(result.to_me.values()) - _photo_names(mine.values()) if not images.is_here(name, folder)]
    to_send = sorted(_photo_names(result.to_them.values()) - _photo_names(theirs.values()))
    to_send = server.missing_photos(saved, to_send) if to_send else []
    job.update(photos=len(to_get) + len(to_send), sent=0)
    for name in to_get:
        if data := server.get_photo(saved, name):
            images.receive(name, data, folder)
        job["sent"] += 1
    for name in to_send:
        if images.path(name).exists():
            server.send_photo(saved, name, images.path(name).read_bytes())
        job["sent"] += 1


def _remember(db, known, agreed):
    db.executemany("INSERT OR REPLACE INTO agreed (uid, base, theirs) VALUES (?, ?, ?)",
                   [(uid, *(doc and json.dumps(doc) for doc in docs)) for uid, docs in agreed.items() if docs != known.get(uid)])


def _save(user_id, saved, number, mine, known, history, their_number, result, hold):
    if result.to_me:
        backups.before_sync(hours=1 if hold else 0)
    db = database.connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        now = server.current(db)
        if not now or now["key"] != saved["key"]:
            raise server.Problem("This computer was disconnected.")
        held = hold and result.to_me and hold()
        if held or _number(db) != number:   # someone changed something here, so this has to be worked out again
            if history == saved["history"]:   # but the server has what we sent, and a newer change here shouldn't clash with that
                sent = {}
                for uid, (base, theirs) in result.agreed.items():
                    if uid not in result.to_me:
                        sent[uid] = (base, theirs)
                    elif uid in mine and theirs and (before := known.get(uid, (None, None))[0]):
                        sent[uid] = (merge.agreed_so_far(before, mine[uid], theirs), theirs)
                _remember(db, known, sent)
            db.commit()
            if held:
                raise Held
            return None
        new, old = portable.write(db, user_id, result.to_me)
        images.place(new, images.incoming(user_id))
        db.executemany("DELETE FROM agreed WHERE uid = ?", [(uid,) for uid in known.keys() - result.agreed.keys()])
        _remember(db, known, result.agreed)
        names = _names(result.conflicts)
        db.execute("UPDATE server SET history = ?, number = ?, synced_at = CURRENT_TIMESTAMP, waiting = ?", (history, their_number, names))
        number = _number(db)   # saving theirs counted as changes too
        db.commit()
        last["number"] = number
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
    images.delete(old)
    shutil.rmtree(images.incoming(user_id), ignore_errors=True)
    return len(result.to_me), len(result.to_them), json.loads(names)
