"""Syncing by itself, between the same two copies of the app as test_syncing.py."""
import os
import random

import pytest

from app import autosync, config, merge, pages, pairing, server, syncing
from test_syncing import act, equal, nothing_lost, title, two   # noqa: F401  (two is a fixture)


@pytest.fixture
def auto(two, monkeypatch):
    """`auto(seconds)` lets that much time pass, then looks once. Returns whether it synced."""
    autosync.state.update(editing=False, tried=None, number=None, changed=0)
    syncing.last.update(number=None, trouble=None, held=False)
    syncing.job.update(said=None, ask=None, answers={})
    clock = [1000]

    def pass_time(seconds=0):
        clock[0] += seconds
        with two.desktop:
            began = autosync.look(clock[0])
            assert syncing.wait(20)
        return began
    return pass_time


@pytest.fixture
def book(two):
    """One book both sides have."""
    item = two.desktop.add(two.desktop.new(name="Novels")[0], title="Tide", notes="Old")
    two.sync()
    equal(two)
    return item, two.server.rows("SELECT id FROM items")[0]["id"]


def test_when_it_syncs(two, book, auto):
    assert auto()                                   # when the app opens
    assert not auto(20) and not auto(400)           # nothing to do yet
    two.desktop.edit(book[0], title="Tide 2")
    assert not auto(5)                              # they may not be finished
    two.desktop.edit(book[0], title="Tide 3")
    assert not auto(14) and not auto(5) and auto(10)
    assert title(two.server, book[1]) == "Tide 3"
    two.server.edit(book[1], title="Tide 4")
    assert not auto(500) and auto(101)              # the server never tells us, so this asks now and then
    assert title(two.desktop, book[0]) == "Tide 4"
    assert not auto(20)                             # what came from the server isn't a change to send back
    assert syncing.job["said"] is None              # and nobody is told about any of it


def test_it_leaves_the_first_time_to_the_person(two, auto):
    two.desktop.new(name="Novels")
    assert not auto() and not auto(1000)
    two.sync()
    assert auto(1)
    two.desktop.run("UPDATE server SET history = NULL, number = 0")   # as after restoring a backup
    assert not auto(1000)


def test_turning_it_off(two, book, auto, monkeypatch):
    monkeypatch.setattr(config, "WINDOW_KEY", "")
    assert two.desktop.post("/server/automatic").status_code == 200
    assert not auto() and not auto(1000)
    two.desktop.post("/server/automatic", on="1")
    assert auto()


def test_it_never_changes_what_someone_is_editing(two, book, auto):
    assert auto()
    two.server.edit(book[1], title="From the server")
    for path in (f"/items/{book[0]}/edit", "/collections/1/settings", "/shelves/3", "/server/decisions"):
        autosync.opened(path)
        assert not auto(1000), path
    assert title(two.desktop, book[0]) == "Tide"
    autosync.opened(f"/items/{book[0]}")
    assert auto() and title(two.desktop, book[0]) == "From the server"


@pytest.mark.parametrize("when", ["changes", "send"])
def test_starting_to_edit_during_a_sync(two, book, auto, monkeypatch, when):
    """What's already on its way to the server arrives, but nothing changes here until the form is closed."""
    assert auto()
    two.server.edit(book[1], title="From the server")
    two.desktop.edit(book[0], notes="From here")
    real = getattr(server, when)

    def then_edit(*args):
        answer = real(*args)
        autosync.opened(f"/items/{book[0]}/edit")
        return answer
    monkeypatch.setattr(server, when, then_edit)
    assert auto(0) is False and auto(20)
    assert title(two.desktop, book[0]) == "Tide" and syncing.last["trouble"] is None
    monkeypatch.setattr(server, when, real)
    two.desktop.edit(book[0], notes="And more")     # saving the form they had open
    autosync.opened("/")
    assert auto(1)
    for side, item in ((two.desktop, book[0]), (two.server, book[1])):
        row = side.rows("SELECT title, notes FROM items WHERE id = ?", item)[0]
        assert (row["title"], row["notes"]) == ("From the server", "And more")
    equal(two)


def test_without_a_connection(two, book, auto):
    assert auto()
    two.desktop.edit(book[0], title="Away from home")
    two.cut = "before"
    assert auto(0) is False and auto(20)
    assert "It tried by itself since, but it couldn't: cut" in two.desktop.client_get("/server") and syncing.job["said"] is None
    assert not auto(100) and auto(250)              # it doesn't keep hammering
    two.cut = None
    assert auto(301) and title(two.server, book[1]) == "Away from home"
    assert syncing.last["trouble"] is None


def test_conflicts_still_wait_for_a_person(two, book, auto):
    assert auto()
    two.desktop.edit(book[0], title="Mine")
    two.server.edit(book[1], title="Theirs")
    assert auto(0) is False and auto(20)
    assert title(two.desktop, book[0]) == "Mine" and title(two.server, book[1]) == "Theirs"
    assert "Needs your decision (1)" in two.desktop.client_get("/")
    assert not auto(30)                             # and it doesn't go round in circles


def test_asking_about_things_that_may_be_the_same(two, book, auto):
    assert auto()
    for side in (two.desktop, two.server):
        side.new(name="Poems")
    assert auto(0) is False and auto(20)
    assert "/server/matches" in two.desktop.client_get("/")
    assert not auto(1000)


def test_when_the_server_stops_accepting_it(two, book, auto):
    two.server.run("DELETE FROM computers")
    assert auto() and not auto(1000)
    assert "no longer accepts this computer" in two.desktop.client_get("/")


def test_copies_from_before_a_sync_are_spread_out(two, book, auto):
    copies = lambda: len(list((two.desktop.folder / "backups").glob("before-sync-*.db")))
    for n in range(3):
        two.server.edit(book[1], title=f"Tide {n}")
        assert auto(601)
    assert copies() <= 1
    two.server.edit(book[1], title="By hand")
    before = copies()
    two.sync()
    assert copies() == before + 1


def test_the_window_says_what_is_open(monkeypatch, ann):
    monkeypatch.setattr(config, "WINDOW_KEY", "w" * 20)
    ann.headers["x-window-key"] = "w" * 20
    autosync.opened("/")
    ann.get("/shelves/1")
    assert autosync.editing()
    ann.get("/images/1", headers={"sec-fetch-dest": "image"})
    assert autosync.editing()
    ann.get("/")
    assert not autosync.editing()
    assert ann.post("/collections", data={"name": ""}).status_code in (303, 404, 422)
    ann.get("/")
    ann.post("/settings/backups", data={"hour": "x"})
    assert autosync.editing()                       # it came back with something to correct


def test_times():
    from datetime import UTC, datetime, timedelta
    now = datetime.now(UTC)
    assert pages.nice_time(f"{now:%Y-%m-%d %H:%M:%S}") == f"today at {now.astimezone():%H:%M}"
    assert "today" not in pages.nice_time(f"{now - timedelta(days=2):%Y-%m-%d %H:%M:%S}")


@pytest.mark.parametrize("seed", range(int(os.environ.get("SYNC_RUNS", 12))))
def test_nothing_is_lost_when_someone_edits_during_it(two, seed):
    """Random changes on both sides, with syncs that stop partway because someone started editing, and then changed more things."""
    rng = random.Random(seed)
    sides = (two.desktop, two.server)
    for side in sides:
        for _ in range(8):
            act(rng, side)
    two.sync()
    for _ in range(6):
        base = [side.docs() for side in sides]
        for side in sides:
            for _ in range(rng.randrange(1, 9)):
                act(rng, side)
        theirs, mine = two.server.docs(), two.desktop.docs()
        looks = iter([rng.random() < .2] + [True] * 99)   # either before anything is sent, or once it has been
        try:
            with two.desktop:
                syncing.run(1, hold=lambda: next(looks))
        except syncing.Held:
            assert two.desktop.docs() == mine   # nothing changed under them
        except pairing.Ask:
            pass
        for uid, doc in theirs.items():   # what both had the same isn't the server's own change any more, so a newer one can replace it
            base[1][uid] = {**base[1].get(uid, {}), **{k: v for k, v in doc.items() if uid in mine and merge.same(k, v, mine[uid].get(k))}}
        for _ in range(rng.randrange(4)):
            act(rng, two.desktop)
        mine = two.desktop.docs()
        waiting = two.sync()[2]
        nothing_lost(base[0], mine, two.desktop.docs())
        nothing_lost(base[1], theirs, two.server.docs())
        assert waiting or equal(two)
        assert two.sync() == (0, 0, waiting), two.why()
