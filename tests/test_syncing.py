"""Syncing between two copies of the app, each with its own database, both used through their real pages."""
import html
import io
import json
import os
import random
import re
import shutil
import sqlite3
import time

import pytest
from PIL import Image

from conftest import add, browser, new_collection, rows, sign_in
from app import backups, config, db, images, merge, pairing, portable, server, syncing, vault

KEY = "the-computer's-key"


class Side:
    """One of the two copies. Inside `with side:`, the app uses its database."""
    def __init__(self, folder, desktop):
        self.folder, self.desktop = folder, desktop

    def __enter__(self):
        self.before = (config.DATA_DIR, config.DB_FILE, config.IMAGE_DIR, config.BACKUP_DIR, config.DESKTOP)
        config.DATA_DIR, config.DB_FILE, config.IMAGE_DIR, config.BACKUP_DIR, config.DESKTOP = (
            self.folder, self.folder / "collections.db", self.folder / "images", self.folder / "backups", self.desktop)
        return self

    def __exit__(self, *error):
        config.DATA_DIR, config.DB_FILE, config.IMAGE_DIR, config.BACKUP_DIR, config.DESKTOP = self.before

    def sign_in(self, name):
        with self:
            self.client = sign_in(name)

    def post(self, path, **data):
        with self:
            reply = self.client.post(path, data=data)
            assert reply.status_code < 500, reply.text
            return reply

    def client_get(self, path):
        with self:
            return html.unescape(self.client.get(path, follow_redirects=True).text)

    def rows(self, sql, *values):
        with self:
            return rows(sql, *values)

    def run(self, sql, *values):
        with self:
            connection = db.connect()
            connection.execute(sql, values)
            connection.commit()
            connection.close()

    def docs(self):
        with self:
            connection = db.connect()
            try:
                return portable.docs(connection, 1)
            finally:
                connection.close()

    def id(self, uid):
        return self.rows("SELECT row_id FROM synced WHERE uid = ?", uid)[0]["row_id"]

    def new(self, starter="1-books", name=""):
        with self:
            made = new_collection(self.client, starter)
        if name:
            self.run("UPDATE collections SET name = ? WHERE id = ?", name, made[0])
        return made

    def add(self, collection, **details):
        with self:
            return add(self.client, collection, **details)

    def edit(self, item, **changes):
        """Saves the item form as a browser would, with some of it changed."""
        saved = self.rows("SELECT * FROM items WHERE id = ?", item)[0]
        typed = {"title": saved["title"], "notes": saved["notes"], "quantity": saved["quantity"], "acquired": saved["acquired"] or "",
                 "price": "" if saved["price_cents"] is None else f"{saved['price_cents'] / 100}",
                 "tags": ",".join(r["name"] for r in self.rows("SELECT name FROM tags JOIN item_tags ON tag_id = id WHERE item_id = ?", item))}
        typed |= {f"f{k}": ("1" if v else "") if isinstance(v, bool) else v for k, v in json.loads(saved["custom"]).items()}
        reply = self.post(f"/items/{item}", **(typed | changes))
        assert reply.status_code == 303, reply.text
        return reply

    def photo(self, item, color=0):
        """Adds a photo through the item's page, and returns its name."""
        file = io.BytesIO()
        Image.new("RGB", (30, 20), (color, 90, 120)).save(file, "JPEG")
        with self:
            assert self.client.post(f"/items/{item}/photos", files={"photos": ("a.jpg", file.getvalue(), "image/jpeg")}, data={"kind": "photo"}).status_code == 303
        return self.rows("SELECT name FROM images ORDER BY id DESC")[0]["name"]

    def photos(self, item):
        return self.rows("SELECT * FROM images WHERE item_id = ? ORDER BY position, id", item)

    def files(self):
        """The names of the photos saved on this side, each with its small version."""
        found = {file.name for file in (self.folder / "images").glob("*")}
        names = {name.removesuffix("_small.jpg").removesuffix(".jpg") for name in found}
        assert len(found) == 2 * len(names)
        return names


@pytest.fixture
def two(tmp_path, monkeypatch):
    """A connected desktop and server. `two.cut` makes the connection fail before or after the server saves."""
    monkeypatch.setattr(config, "TOKEN_KEY", "k" * 40)
    monkeypatch.setattr(config, "BACKUP_HOUR", None)
    desk, serv = Side(tmp_path / "desk", True), Side(tmp_path / "serv", False)
    for side in (desk, serv):
        shutil.copytree(tmp_path, side.folder, ignore=shutil.ignore_patterns("desk", "serv"))
        side.run("UPDATE sync SET history = lower(hex(randomblob(16)))")
        side.sign_in("ann")
    serv.run("INSERT INTO computers (user_id, name, key_hash) VALUES (1, 'PC', ?)", server.auth.hash_token(KEY))
    desk.run("INSERT INTO server (id, address, key, name, connected_at) VALUES (1, 'https://test', ?, 'PC', CURRENT_TIMESTAMP)", vault.lock(KEY))

    class Two:
        desktop, server, cut, sent, meanwhile, photos_left = desk, serv, None, [], None, 0
        same = staticmethod(lambda options: "")   # which of these it's the same as. Unless a test says otherwise, none
        joined = {}

        def sync(self):
            answers = {}
            while True:
                try:
                    with desk:
                        return syncing.run(1, answers)
                except pairing.Ask as ask:
                    for m in ask.shown:
                        taken = set(answers.values())
                        answers[m["uid"]] = self.same([o["uid"] for o in m["options"] if o["uid"] not in taken])
                        self.joined |= {m["uid"]: answers[m["uid"]]} if answers[m["uid"]] else {}

        def why(self):
            """For a failed test: what the last sync changed, and the three versions it compared."""
            result, versions = self.last
            return "\n".join(f"{side}: {uid} -> {doc}\n" + "\n".join(f"     {v.get(uid)}" for v in versions)
                             for side, changes in (("here", result.to_me), ("there", result.to_them)) for uid, doc in changes.items()) + f"\n{result.conflicts}"
    two = Two()
    two.joined = {}
    real = merge.merge

    def watched(*versions):
        two.last = real(*versions), versions
        return two.last[0]
    monkeypatch.setattr(merge, "merge", watched)

    def request(address, key, path, method="GET", data=None, seconds=10):
        two.sent.append((method, path))
        if two.cut == "photos" and "/sync/photos/" in path and not path.endswith("missing"):
            two.photos_left -= 1
            if two.photos_left < 0:
                raise server.Problem("cut")
        saving = method == "POST" and path == "/sync/changes"
        if saving and two.cut == "before":
            raise server.Problem("cut")
        if saving and two.meanwhile:
            act, two.meanwhile = two.meanwhile, None
            act()
        with serv:
            reply = browser().request(method, path, headers={"authorization": f"Bearer {key}"}, content=data)
        if saving and two.cut == "after":
            raise server.Problem("cut")
        return reply.status_code, reply.content
    monkeypatch.setattr(server, "_request", request)
    return two


def title(side, item):
    return side.rows("SELECT title FROM items WHERE id = ?", item)[0]["title"]


def equal(two):
    mine, theirs = two.desktop.docs(), two.server.docs()
    return mine.keys() == theirs.keys() and all(merge.alike(mine[uid], theirs[uid]) for uid in mine)


def other(two, side, kind, row_id):
    """The same thing's row ID on the other side."""
    uid = side.rows("SELECT uid FROM synced WHERE kind = ? AND row_id = ?", kind, row_id)[0]["uid"]
    return (two.server if side is two.desktop else two.desktop).id(uid)


def test_the_first_sync_brings_both_sides_together(two):
    desk, serv = two.desktop, two.server
    serv.add(serv.new("2-records")[0], title="On the server", tags="loud")
    books, f = desk.new()
    first = desk.add(books, title="On the desktop", price="12.50", notes="line one\r\nline two", tags="Blue, quiet", **{f["Author"]: "Imra Vell", f["Rating"]: "4"})
    second = desk.add(books, title="Second")
    desk.post(f"/collections/{books}/shelves", name="Mine")
    desk.post("/shelves/1/items", item=[second, first])
    desk.post(f"/collections/{books}/shelves", name="Blue ones", query=f"tag={desk.rows('SELECT id FROM tags WHERE name = ?', 'Blue')[0]['id']}&{f['Author']}=vell&sort={f['Rating']}&dir=down")
    desk.post(f"/items/{first}/pick")
    here, there, waiting = two.sync()
    assert here > 1 and there > 4 and waiting == [] and equal(two)
    assert sorted(r["title"] for r in serv.rows("SELECT title FROM items")) == ["On the desktop", "On the server", "Second"]
    with serv:
        smart = rows("SELECT * FROM shelves WHERE kind = 'smart'")[0]
        page = serv.client.get(f"/collections/{smart['collection_id']}?shelf={smart['id']}").text
        assert "On the desktop" in page and "Second" not in page   # the filter still works with the server's own IDs
        item = other(two, desk, "item", first)
        page = serv.client.get(f"/items/{item}").text
        assert "Imra Vell" in page and "12.50" in page and "Blue" in page
    assert two.sync() == (0, 0, [])


def test_changes_go_both_ways_and_combine(two):
    desk, serv = two.desktop, two.server
    books, f = desk.new()
    one, gone = desk.add(books, title="One", tags="a, b"), desk.add(books, title="Gone")
    two.sync()
    there = other(two, desk, "item", one)
    desk.edit(one, title="One, renamed", tags="a, b, desk")
    serv.edit(there, notes="A note", tags="b, serv")
    serv.post(f"/items/{other(two, desk, 'item', gone)}/delete")
    assert two.sync() == (2, 1, []) and equal(two)
    assert title(serv, there) == "One, renamed" and desk.rows("SELECT notes FROM items") == [{"notes": "A note"}]
    assert [r["name"] for r in desk.rows("SELECT name FROM tags ORDER BY name")] == ["b", "desk", "serv"]
    two.sent.clear()
    assert two.sync() == (0, 0, []) and [method for method, _ in two.sent] == ["GET"]


def test_a_conflict_waits_and_the_rest_syncs(two):
    desk, serv = two.desktop, two.server
    books, _ = desk.new()
    item = desk.add(books, title="Was", notes="n")
    two.sync()
    there = other(two, desk, "item", item)
    desk.edit(item, title="Mine", quantity="3")
    serv.edit(there, title="Theirs", notes="new")
    for _ in range(3):   # it stays a conflict, and neither version creeps across
        assert two.sync()[2] == ["Mine"]
        assert title(desk, item) == "Mine" and title(serv, there) == "Theirs"
    assert serv.rows("SELECT quantity FROM items")[0]["quantity"] == 3 and desk.rows("SELECT notes FROM items")[0]["notes"] == "new"
    with desk:
        page = desk.client.get("/server").text
        assert "Needs your decision:" in page and "<li>Mine</li>" in page
    serv.edit(there, title="Mine")   # settled by hand
    assert two.sync()[2] == [] and equal(two)


@pytest.mark.parametrize("deleter", ["desktop", "server"])
def test_deleting_what_the_other_side_changed(two, deleter):
    books, _ = two.desktop.new()
    here = {name: two.desktop.add(books, title=name) for name in ("Edited", "Played", "Photo", "Untouched")}
    two.sync()
    ids = {"desktop": here, "server": {name: other(two, two.desktop, "item", i) for name, i in here.items()}}
    editor = "server" if deleter == "desktop" else "desktop"
    for item in ids[deleter].values():
        getattr(two, deleter).post(f"/items/{item}/delete")
    side = getattr(two, editor)
    side.edit(ids[editor]["Edited"], notes="Important")
    side.post(f"/items/{ids[editor]['Played']}/pick")
    side.photo(ids[editor]["Photo"])
    for _ in range(2):
        assert sorted(two.sync()[2]) == ["Edited", "Photo", "Played"]
        assert sorted(r["title"] for r in side.rows("SELECT title FROM items")) == ["Edited", "Photo", "Played"]
        assert getattr(two, deleter).rows("SELECT * FROM items") == []


def test_what_waits_is_listed_by_its_new_name(two):
    desk, serv = two.desktop, two.server
    item = desk.add(desk.new()[0], title="Old name")
    two.sync()
    desk.edit(item, notes="Mine")
    serv.edit(other(two, desk, "item", item), notes="Theirs", title="New name")
    assert two.sync()[2] == ["New name"] and two.sync() == (0, 0, ["New name"])


def test_deleting_a_collection_or_field_the_other_side_used(two):
    desk, serv = two.desktop, two.server
    books, f = desk.new()
    records, _ = desk.new("2-records")
    desk.add(books, title="A"), desk.add(records, title="B"), desk.add(records, title="C")
    two.sync()
    theirs = other(two, desk, "collection", records)
    serv.edit(serv.rows("SELECT id FROM items WHERE title = 'C'")[0]["id"], notes="Changed")
    desk.post(f"/collections/{records}/delete", confirm="Records")
    series = int(f["Series"][1:])
    desk.post(f"/fields/{series}/hidden", hidden="1"), desk.post(f"/fields/{series}/delete")
    there = other(two, desk, "collection", books)
    label = serv.rows("SELECT id FROM fields WHERE label = 'Series' AND collection_id = ?", there)[0]["id"]
    serv.edit(serv.rows("SELECT id FROM items WHERE title = 'A'")[0]["id"], **{f"f{label}": "Tidewake 1"})
    for _ in range(2):
        assert sorted(two.sync()[2]) == ["Records", "Series"]
        assert len(serv.rows("SELECT * FROM items WHERE collection_id = ?", theirs)) == 2 and "Tidewake" in str(serv.rows("SELECT custom FROM items"))
    desk.new("6-blank", "Notes")
    two.sync()
    assert {r["name"] for r in serv.rows("SELECT name FROM collections")} == {"Books", "Records", "Notes"}


@pytest.mark.parametrize("deleter", ["desktop", "server"])
def test_a_filter_waits_with_its_field(two, deleter):
    """The side that kept the field keeps a working filter too."""
    desk, serv = two.desktop, two.server
    books, f = desk.new()
    item = desk.add(books, title="Book")
    desk.post(f"/collections/{books}/shelves", name="Mine", query=f"{f['Author']}=vell&sort={f['Author']}")
    two.sync()
    side, keeper = (desk, serv) if deleter == "desktop" else (serv, desk)
    field = next(r["id"] for r in side.rows("SELECT id, label FROM fields") if r["label"] == "Author")
    kept = next(r["id"] for r in keeper.rows("SELECT id, label FROM fields") if r["label"] == "Author")
    working = keeper.rows("SELECT query FROM shelves")
    side.post(f"/fields/{field}/hidden", hidden="1")
    side.post(f"/fields/{field}/delete")
    keeper.edit(item if keeper is desk else other(two, desk, "item", item), **{f"f{kept}": "Imra Vell"})
    for _ in range(3):
        assert two.sync()[2] == ["Author"] and keeper.rows("SELECT query FROM shelves") == working
    assert two.sync() == (0, 0, ["Author"])


def test_a_deleted_collection_and_field_go_from_the_other_side(two):
    desk, serv = two.desktop, two.server
    books, f = desk.new()
    records, _ = desk.new("2-records")
    desk.add(books, title="A", **{f["Series"]: "x"}), desk.add(records, title="B")
    two.sync()
    desk.post(f"/collections/{records}/delete", confirm="Records")
    series = int(f["Series"][1:])
    desk.post(f"/fields/{series}/hidden", hidden="1"), desk.post(f"/fields/{series}/delete")
    assert two.sync()[2] == [] and equal(two)
    assert serv.rows("SELECT name FROM collections") == [{"name": "Books"}] and serv.rows("SELECT custom FROM items")[0]["custom"].count("x") == 0


def test_shelves_combine_unless_both_were_reordered(two):
    desk, serv = two.desktop, two.server
    books, _ = desk.new()
    a, b, c, d = (desk.add(books, title=t) for t in "abcd")
    desk.post(f"/collections/{books}/shelves", name="S")
    desk.post("/shelves/1/items", item=[a, b, c])
    two.sync()
    there = [other(two, desk, "item", i) for i in (a, b, c, d)]
    order = lambda side: "".join(r["title"] for r in side.rows("SELECT title FROM items JOIN shelf_items ON item_id = id ORDER BY position"))
    desk.post("/shelves/1/order", item=[c, b, a])
    serv.post("/shelves/1/items", item=[there[0], there[2], there[3]])   # takes b away, adds d
    assert two.sync()[2] == [] and order(desk) == order(serv) == "cad"
    desk.post("/shelves/1/order", item=[a, c, d])
    serv.post("/shelves/1/order", item=[there[3], there[0], there[2]])
    assert two.sync()[2] == ["S"] and two.sync()[2] == ["S"] and order(desk) == "acd" and order(serv) == "dac"


def test_two_inks_in_one_pen(two):
    desk, serv = two.desktop, two.server
    pens, inks = desk.new("3-pens")[0], desk.new("4-inks")[0]
    pen, blue, red = desk.add(pens, title="Pen"), desk.add(inks, title="Blue"), desk.add(inks, title="Red")
    desk.post(f"/items/{pen}/ink", ink=blue, day="2026-01-01")
    two.sync()
    link = serv.rows("SELECT * FROM item_links")
    assert len(link) == 1 and link[0]["uid"] == desk.rows("SELECT uid FROM item_links")[0]["uid"] and equal(two)
    desk.post("/links/1/clean", day="2026-02-01")
    two.sync()
    assert serv.rows("SELECT ended FROM item_links") == [{"ended": "2026-02-01"}]
    desk.post(f"/items/{pen}/ink", ink=red, day="2026-03-01")
    serv.post(f"/items/{other(two, desk, 'item', pen)}/ink", ink=other(two, desk, "item", blue), day="2026-03-02")
    for _ in range(2):
        assert two.sync()[2] == ["Pen"]
        assert len(desk.rows("SELECT * FROM item_links")) == len(serv.rows("SELECT * FROM item_links")) == 2


def test_a_deleted_ink_collection_the_other_side_used(two):
    desk, serv = two.desktop, two.server
    pens, inks = desk.new("3-pens")[0], desk.new("4-inks")[0]
    pen, ink = desk.add(pens, title="Pen"), desk.add(inks, title="Blue")
    two.sync()
    serv.post(f"/collections/{other(two, desk, 'collection', inks)}/delete", confirm="Inks")
    desk.post(f"/items/{pen}/ink", ink=ink)
    for _ in range(2):
        assert "Inks" in two.sync()[2] and len(desk.rows("SELECT * FROM item_links")) == 1


def test_one_role_given_to_two_fields(two):
    desk, serv = two.desktop, two.server
    books, f = desk.new()
    two.sync()
    desk.post(f"/fields/{f['Series'][1:]}", label="Series", role="subtitle")
    there = {r["label"]: r["id"] for r in serv.rows("SELECT * FROM fields")}
    serv.post(f"/fields/{there['Genre']}", label="Kind", role="subtitle")
    for _ in range(2):
        assert two.sync()[2]
        holder = lambda side: [r["label"] for r in side.rows("SELECT label FROM fields WHERE role = 'subtitle'")]
        assert holder(desk) == ["Series"] and holder(serv) == ["Kind"]
    assert "Kind" in {r["label"] for r in desk.rows("SELECT label FROM fields")}   # the new name still comes across


@pytest.mark.parametrize("deleter", ["desktop", "server"])
def test_a_role_held_by_a_field_that_waits(two, deleter):
    """One side deletes the subtitle field and makes another the subtitle. The other side used the first one, so it still has it."""
    desk, serv = two.desktop, two.server
    books, _ = desk.new()
    item = desk.add(books, title="Book")
    two.sync()
    side, keeper = (desk, serv) if deleter == "desktop" else (serv, desk)
    ids = lambda who: {r["label"]: r["id"] for r in who.rows("SELECT id, label FROM fields")}
    assert side.rows("SELECT label FROM fields WHERE role = 'subtitle'") == [{"label": "Author"}]
    keeper.edit(item if keeper is desk else other(two, desk, "item", item), **{f"f{ids(keeper)['Author']}": "Imra Vell"})
    side.post(f"/fields/{ids(side)['Author']}/hidden", hidden="1")
    side.post(f"/fields/{ids(side)['Author']}/delete")
    side.post(f"/fields/{ids(side)['Series']}", label="Series", role="subtitle")
    desk.edit(item, notes="Still syncs")
    waiting = two.sync()[2]
    assert "Author" in waiting and two.sync() == (0, 0, waiting)
    assert side.rows("SELECT label FROM fields WHERE role = 'subtitle'") == [{"label": "Series"}]
    assert keeper.rows("SELECT label FROM fields WHERE role = 'subtitle'") == [{"label": "Author"}]
    assert serv.rows("SELECT notes FROM items") == [{"notes": "Still syncs"}]


@pytest.mark.parametrize("cut", ["before", "after"])
def test_a_connection_cut_partway(two, cut):
    desk, serv = two.desktop, two.server
    books, _ = desk.new()
    item = desk.add(books, title="One", tags="x")
    desk.post(f"/items/{item}/pick")
    two.cut = cut
    with pytest.raises(server.Problem):
        two.sync()
    assert len(serv.rows("SELECT * FROM items")) == (cut == "after") and desk.rows("SELECT * FROM agreed") == []
    two.cut = None
    if cut == "after":   # the server has it, but this computer never heard. They match, so there's nothing to do
        assert two.sync() == (0, 0, []) and equal(two)
    desk.edit(item, notes="Changed since")
    assert two.sync()[2] == [] and equal(two)
    assert len(serv.rows("SELECT * FROM items")) == len(serv.rows("SELECT * FROM activity")) == 1


def test_changes_made_during_a_sync(two, monkeypatch):
    desk, serv = two.desktop, two.server
    books, _ = desk.new()
    item = desk.add(books, title="One")
    two.sync()
    there = other(two, desk, "item", item)
    desk.edit(item, title="Two")
    two.meanwhile = lambda: serv.edit(there, notes="Just now")
    assert two.sync()[2] == [] and equal(two) and serv.rows("SELECT title, notes FROM items") == [{"title": "Two", "notes": "Just now"}]
    desk.edit(item, title="Three")
    two.meanwhile = lambda: desk.edit(item, title="Four")
    assert two.sync()[2] == [] and equal(two) and title(serv, there) == "Four"
    real = server.changes

    def busy(saved):
        answer = real(saved)
        desk.edit(item, title=f"Busy {random.random()}")
        return answer
    monkeypatch.setattr(server, "changes", busy)
    with pytest.raises(server.Problem, match="kept changing"):
        two.sync()


def test_a_server_restored_from_a_backup_undoes_nothing(two):
    desk, serv = two.desktop, two.server
    books, _ = desk.new()
    item = desk.add(books, title="Old")
    two.sync()
    shutil.copy(serv.folder / "collections.db", serv.folder / "kept.db")
    connection = sqlite3.connect(serv.folder / "collections.db")
    with sqlite3.connect(serv.folder / "kept.db") as kept:
        connection.backup(kept)
    connection.close()
    desk.edit(item, title="Newer")
    desk.add(books, title="Added later")
    two.sync()
    old, live = sqlite3.connect(serv.folder / "kept.db"), sqlite3.connect(serv.folder / "collections.db")
    old.backup(live)
    live.execute("UPDATE sync SET history = 'restored'")
    live.commit(), old.close(), live.close()
    assert two.sync()[2] == ["Newer"]
    assert title(desk, item) == "Newer" and {r["title"] for r in serv.rows("SELECT title FROM items")} == {"Old", "Added later"}


def test_a_copy_is_kept_from_before_each_change(two):
    books, _ = two.server.new()
    two.sync()
    two.server.add(books, title="New")
    two.sync()
    newest = sorted(two.desktop.folder.glob("backups/before-sync-*.db"))[-1]
    connection = sqlite3.connect(newest)
    assert connection.execute("SELECT count(*) FROM collections").fetchone() == (1,) and connection.execute("SELECT count(*) FROM items").fetchone() == (0,)
    assert connection.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
    connection.close()
    for n in range(7):
        two.server.add(books, title=str(n))
        two.sync()
    assert len(list(two.desktop.folder.glob("backups/before-sync-*"))) == backups.SYNC_COPIES


def test_a_big_collection_is_not_slow():
    """Comparing used to take 14 seconds for 20,000 books. The limit is generous, so a busy computer doesn't fail this."""
    things = {"home": {"kind": "collection", "name": "Books"}} | {str(n): {"kind": "item", "title": str(n), "tags": [], "collection": "home"} for n in range(20_000)}
    started = time.process_time()
    result = merge.merge(things, things, things)
    assert time.process_time() - started < 4 and not result.to_me and not result.to_them


# ---------- Deciding ----------

def offered(two):
    """What the page offers: {(name, key): [sides]}, and everything needed to send the form."""
    with two.desktop:
        page = two.desktop.client.get("/server/decisions")
        names = {uid: merge_name(two, uid) for uid in re.findall(r'name="seen/([^/"]+)/', page.text)}
    assert page.status_code == 200
    sides = {}
    for uid, key, side in re.findall(r'name="pick/([^/"]+)/([^"]+)" value="(\w+)"', page.text):
        sides.setdefault((uid, key), []).append(side)
    return {(names[uid], key): (uid, found) for (uid, key), found in sides.items()}, dict(re.findall(r'name="(seen/[^"]+)" value="(\w+)"', page.text)), page.text


def merge_name(two, uid):
    return next((doc.get("title") or doc.get("name") or doc.get("label") for side in (two.desktop, two.server) if (doc := side.docs().get(uid))), "")


def decide(two, choices, **text):
    """`choices` is {(name, key): side}. Saves them from the page, which also syncs."""
    found, seen, _ = offered(two)
    data = dict(seen) | {f"pick/{found[what][0]}/{what[1]}": side for what, side in choices.items()}
    data |= {f"text/{found[what][0]}/{what[1]}": text["text"] for what, side in choices.items() if side == "written"}
    with two.desktop:
        reply = two.desktop.client.post("/server/decisions", data=data)
        assert syncing._finished.wait(20)
    return reply


@pytest.mark.parametrize("side", ["mine", "theirs"])
def test_choosing_a_value(two, side):
    desk, serv = two.desktop, two.server
    books, f = desk.new()
    item = desk.add(books, title="Book", price="5", **{f["Author"]: "Nobody"})
    two.sync()
    there = other(two, desk, "item", item)
    author = next(r["id"] for r in serv.rows("SELECT id, label FROM fields") if r["label"] == "Author")
    desk.edit(item, title="Here", price="", **{f["Author"]: "Imra Vell"})
    serv.edit(there, title="There", price="7.25", **{f"f{author}": "Osk <b>Tarn</b>"})
    assert two.sync()[2] == ["Here"]
    found, _, page = offered(two)
    assert sorted(key for _, key in found)[1:] == ["price_cents", "title"] and "7.25" in page and "Blank" in page and "Osk &lt;b&gt;Tarn" in page
    with desk:
        assert "Needs your decision (1)" in desk.client.get(f"/items/{item}").text and "Decide now" in desk.client.get("/server").text
    assert decide(two, {what: side for what in found}).headers["location"] == "/server"
    assert equal(two) and two.sync() == (0, 0, []) and title(desk, item) == ("Here" if side == "mine" else "There")
    assert desk.rows("SELECT price_cents FROM items") == [{"price_cents": None if side == "mine" else 725}]
    with desk:
        assert "Nothing is waiting" in desk.client.get("/server/decisions").text and "Needs your decision" not in desk.client.get("/server").text


def test_writing_both_notes_together(two):
    desk, serv = two.desktop, two.server
    item = desk.add(desk.new()[0], title="Book")
    two.sync()
    desk.edit(item, notes="From here")
    serv.edit(other(two, desk, "item", item), notes="From there")
    two.sync()
    assert "From here\n\nFrom there</textarea>" in offered(two)[2]
    decide(two, {("Book", "notes"): "written"}, text="Both of them")
    assert equal(two) and serv.rows("SELECT notes FROM items") == [{"notes": "Both of them"}]


def test_choices_only_count_for_what_was_shown(two):
    desk, serv = two.desktop, two.server
    books, _ = desk.new()
    one, two_ = desk.add(books, title="One"), desk.add(books, title="Two")
    two.sync()
    for item, name in ((one, "One"), (two_, "Two")):
        desk.edit(item, notes="Here")
        serv.edit(other(two, desk, "item", item), notes="There")
    two.sync()
    found, seen, _ = offered(two)
    desk.edit(one, notes="Here, and better")
    with desk:
        reply = desk.client.post("/server/decisions", data=seen | {f"pick/{uid}/notes": "theirs" for uid, _ in found.values()})
        assert reply.status_code == 409 and "changed since you opened this page" in reply.text
        assert desk.client.post("/server/decisions", data=seen).status_code == 422
        for name in ("pick/x/notes", "pick/", f"pick/{found['One', 'notes'][0]}/title"):   # nothing like that is waiting
            desk.client.post("/server/decisions", data={name: "mine"})
    assert sorted(r["notes"] for r in desk.rows("SELECT notes FROM items")) == ["Here, and better", "There"]
    # A newer change on the server isn't overwritten either.
    serv.edit(other(two, desk, "item", one), notes="There, and newer")
    decide(two, {("One", "notes"): "mine"})
    assert two.sync()[2] == ["One"] and serv.rows("SELECT notes FROM items WHERE title = 'One'") == [{"notes": "There, and newer"}]


def test_choices_made_without_a_connection_go_out_later(two):
    desk, serv = two.desktop, two.server
    item = desk.add(desk.new()[0], title="Book")
    two.sync()
    desk.edit(item, notes="Here")
    serv.edit(other(two, desk, "item", item), notes="There")
    two.sync()
    two.cut = "before"
    decide(two, {("Book", "notes"): "mine"})
    assert offered(two)[0] == {} and serv.rows("SELECT notes FROM items") == [{"notes": "There"}]
    two.cut = None
    assert two.sync() == (0, 1, []) and serv.rows("SELECT notes FROM items") == [{"notes": "Here"}]


@pytest.mark.parametrize("deleter", ["desktop", "server"])
@pytest.mark.parametrize("keep", [True, False])
def test_deciding_about_something_deleted(two, deleter, keep):
    """An item, a field and a whole collection, each deleted on one side and used on the other."""
    desk, serv = two.desktop, two.server
    books, f = desk.new()
    item, rest = desk.add(books, title="Item", **{f["Author"]: "First"}), desk.add(books, title="Rest", **{f["Author"]: "Imra Vell"})
    desk.photo(item)
    desk.post(f"/collections/{books}/shelves", name="Shelf")
    desk.post("/shelves/1/items", item=[item, rest])
    desk.post(f"/collections/{books}/shelves", name="Filter", query=f"{f['Author']}=vell")
    records = desk.new("2-records", "Gone")[0]
    desk.add(records, title="Untouched")
    two.sync()
    side, keeper = (desk, serv) if deleter == "desktop" else (serv, desk)
    at = lambda who, kind, n: n if who is desk else other(two, desk, kind, n)
    author = int(f["Author"][1:])
    args = {who: (at(who, "item", item), at(who, "item", rest), at(who, "field", author), at(who, "collection", records)) for who in (side, keeper)}
    before = keeper.docs()
    side.post(f"/items/{args[side][0]}/delete")
    side.post(f"/fields/{args[side][2]}/hidden", hidden="1")
    side.post(f"/fields/{args[side][2]}/delete")
    side.post(f"/collections/{args[side][3]}/delete", confirm="Gone")
    keeper.edit(args[keeper][0], notes="Changed")
    keeper.edit(args[keeper][1], **{f"f{args[keeper][2]}": "Vell"})
    keeper.post(f"/collections/{args[keeper][3]}/items", title="New here", quantity="1")
    assert two.sync()[2] == ["Author", "Gone", "Item"]
    found, _, page = offered(two)
    assert "It has 2 items in it." in page and "2 items have a value for it." in page and "Changed since: notes." in page
    kept_by = "mine" if keeper is desk else "theirs"
    decide(two, {what: kept_by if keep else {"mine": "theirs", "theirs": "mine"}[kept_by] for what in found})
    assert two.sync() == (0, 0, []) and equal(two) and offered(two)[0] == {}
    now = desk.docs()
    if keep:
        assert before.keys() < now.keys() and len(desk.files()) == len(serv.files()) == 1
        assert [d["items"] for d in now.values() if d.get("type") == "manual"] == [d["items"] for d in before.values() if d.get("type") == "manual"]
        for who in (desk, serv):   # the filter works again on both sides
            with who:
                shelf = rows("SELECT * FROM shelves WHERE kind = 'smart'")[0]
                assert "Rest" in who.client.get(f"/collections/{shelf['collection_id']}?shelf={shelf['id']}").text
    else:
        assert [d["title"] for d in now.values() if d["kind"] == "item"] == ["Rest"] and desk.files() == serv.files() == set()
        assert len([d for d in now.values() if d["kind"] == "collection"]) == 1 and not any(d.get("label") == "Author" for d in now.values())


@pytest.mark.parametrize("side", ["mine", "theirs"])
def test_choosing_an_ink(two, side):
    desk, serv = two.desktop, two.server
    pens, inks = desk.new("3-pens")[0], desk.new("4-inks")[0]
    pen, blue, green = desk.add(pens, title="Pen"), desk.add(inks, title="Blue"), desk.add(inks, title="Green")
    two.sync()
    desk.post(f"/items/{pen}/ink", ink=blue)
    serv.post(f"/items/{other(two, desk, 'item', pen)}/ink", ink=other(two, desk, "item", green))
    assert two.sync()[2] == ["Pen"]
    page = offered(two)[2]
    assert "Blue, since" in page and "Green, since" in page
    decide(two, {("Pen", "ink"): side})
    assert two.sync() == (0, 0, []) and equal(two)
    for who in (desk, serv):   # nothing is taken out of the pen's history
        links = {r["title"]: r["ended"] is None for r in who.rows("SELECT title, ended FROM item_links JOIN items ON items.id = other_id")}
        assert links == {"Blue": side == "mine", "Green": side == "theirs"}


@pytest.mark.parametrize("side", ["mine", "theirs"])
def test_choosing_roles_and_orders(two, side):
    desk, serv = two.desktop, two.server
    books, f = desk.new()
    items = [desk.add(books, title=name) for name in "ABC"]
    for color in (10, 20, 30):
        desk.photo(items[0], color)
    desk.post(f"/collections/{books}/shelves", name="Shelf")
    desk.post("/shelves/1/items", item=items)
    for label in ("Moth", "Fern"):
        desk.post(f"/collections/{books}/fields", label=label, type="text")
    two.sync()
    there = [other(two, desk, "item", i) for i in items]
    for who, label, order, photo in ((desk, "Moth", [items[1], items[0], items[2]], 1), (serv, "Fern", [there[2], there[1], there[0]], 2)):
        ids = {r["label"]: r["id"] for r in who.rows("SELECT id, label FROM fields")}
        who.post(f"/fields/{ids['Author']}", label="Author", role="")
        who.post(f"/fields/{ids[label]}", label=label, role="subtitle")
        who.post(f"/shelves/{who.rows('SELECT id FROM shelves')[0]['id']}/order", item=order)
        which = items[0] if who is desk else there[0]
        who.post(f"/images/{who.photos(which)[photo]['id']}/first")
    two.sync()
    wanted = (desk if side == "mine" else serv).docs()
    found, _, page = offered(two)
    assert {key for _, key in found} == {"role", "items", "photos"} and "Subtitle: Moth" in page and "Subtitle: Fern" in page and page.count("size=small") == 6
    decide(two, {what: side for what in found})
    assert two.sync() == (0, 0, []) and equal(two) and desk.docs() == wanted


# ---------- Photos ----------

def test_photos_go_both_ways(two):
    desk, serv = two.desktop, two.server
    books, _ = desk.new()
    item = desk.add(books, title="Book")
    first, second = desk.photo(item, 10), desk.photo(item, 20)
    desk.post(f"/images/{desk.photos(item)[1]['id']}/first")
    assert two.sync()[2] == [] and equal(two)
    there = other(two, desk, "item", item)
    names = lambda side, which: [p["name"] for p in side.photos(which)]
    assert names(serv, there) == names(desk, item) == [second, first]
    for name in (f"{first}.jpg", f"{second}.jpg"):
        assert (serv.folder / "images" / name).read_bytes() == (desk.folder / "images" / name).read_bytes()
    with serv:
        assert serv.client.get(f"/images/{serv.photos(there)[0]['id']}?size=small").status_code == 200
    two.sent.clear()
    assert two.sync() == (0, 0, []) and len(two.sent) == 1

    third, fourth = desk.photo(item, 30), serv.photo(there, 40)   # both sides add one while the other removes one
    desk.post(f"/images/{desk.photos(item)[0]['id']}/delete")
    assert two.sync()[2] == [] and equal(two)
    assert set(names(desk, item)) == set(names(serv, there)) == desk.files() == serv.files() == {first, third, fourth}
    serv.post(f"/items/{there}/delete")
    assert two.sync()[2] == [] and desk.files() == serv.files() == set()
    assert not (desk.folder / "incoming" / "1").exists() and list((serv.folder / "incoming" / "1").iterdir()) == []


def test_photos_put_in_a_different_order(two):
    desk, serv = two.desktop, two.server
    item = desk.add(desk.new()[0], title="Book")
    for color in (10, 20, 30):
        desk.photo(item, color)
    two.sync()
    there = other(two, desk, "item", item)
    desk.post(f"/images/{desk.photos(item)[1]['id']}/first")
    assert two.sync()[2] == [] and equal(two)
    desk.post(f"/images/{desk.photos(item)[1]['id']}/first")
    serv.post(f"/images/{serv.photos(there)[2]['id']}/first")
    for _ in range(2):
        assert two.sync()[2] == ["Book"]
    assert [p["name"] for p in desk.photos(item)] != [p["name"] for p in serv.photos(there)]


@pytest.mark.parametrize("sender", ["desktop", "server"])
def test_photos_that_arrived_are_not_sent_again(two, sender):
    side, desk = getattr(two, sender), two.desktop
    item = side.add(side.new()[0], title="Book")
    for color in range(5):
        side.photo(item, color)
    two.cut, two.photos_left = "photos", 3
    with pytest.raises(server.Problem, match="cut"):
        two.sync()
    taker = two.server if side is desk else desk
    assert taker.rows("SELECT * FROM images") == [] and taker.files() == set()
    yesterday = time.time() - 2 * images.KEEP_SECONDS
    for file in (taker.folder / "incoming" / "1").iterdir():   # even if it's tried again days later
        os.utime(file, (yesterday, yesterday))
    two.cut = None
    two.sent.clear()
    two.sync()
    assert len([path for _, path in two.sent if "/sync/photos/" in path and not path.endswith("missing")]) == 2
    assert equal(two) and desk.files() == two.server.files() and len(desk.files()) == 5


def test_a_photo_whose_file_is_lost_does_not_stop_the_rest(two):
    desk, serv = two.desktop, two.server
    for side in (desk, serv):
        item = side.add(side.new()[0], title="Book")
        (side.folder / "images" / f"{side.photo(item)}.jpg").unlink()
        side.photo(item, 9)
    assert two.sync()[2] == [] and equal(two) and two.sync() == (0, 0, [])


def test_photos_the_server_refuses(two):
    serv = two.server
    with serv:
        ben = sign_in("ben")
        private = add(ben, new_collection(ben)[0], title="Ben's")
    serv.run("INSERT INTO images (item_id, name, position) VALUES (?, ?, 1)", private, "f" * 32)
    serv.photo(serv.add(serv.new()[0], title="Mine"))
    shutil.copy(next((serv.folder / "images").glob("*.jpg")), serv.folder / "images" / f"{'f' * 32}.jpg")

    def call(method, name, content=None, key=KEY):
        with serv:
            return browser().request(method, f"/sync/photos/{name}", headers={"authorization": f"Bearer {key}"}, content=content).status_code
    made = lambda kind="JPEG", size=(20, 20), **more: (file := io.BytesIO(), Image.new("RGB", size).save(file, kind, **more))[0].getvalue()
    exif = Image.Exif()
    exif[271] = "Camera"
    good = made()
    for content in (b"", b"<script>", good[:-200], made("PNG"), made(size=(2001, 5)), made(exif=exif), b"x" * (config.MAX_UPLOAD_MB * 1024 * 1024 + 1)):
        assert call("PUT", "a" * 32, content) == 400
    for name in ("A" * 32, "a" * 31, "..%2F..%2Fx", "a" * 32 + ".jpg"):
        assert call("PUT", name, good) in (400, 404)
    assert call("PUT", "a" * 32, good) == 200 and call("PUT", "b" * 32, good, key="wrong") == 401
    assert call("GET", "a" * 32) == 404 and call("GET", "f" * 32) == 404 and call("GET", "f" * 32, key="wrong") == 401   # not saved yet, and Ben's
    home = next(uid for uid, doc in serv.docs().items() if doc["kind"] == "collection")
    stolen = {**GOOD, "collection": home, "photo:" + "d" * 32: ["f" * 32, "photo", None], "photos": ["d" * 32]}
    assert push(two, {"c" * 32: stolen}).status_code == 400 and (serv.folder / "images" / f"{'f' * 32}.jpg").exists()


def test_syncing_from_the_page(two, monkeypatch):
    desk = two.desktop
    desk.photo(desk.add(desk.new()[0], title="Book"))
    monkeypatch.setattr(syncing, "wait", lambda seconds: syncing._finished.wait(20 if seconds else 0))
    with desk:
        assert desk.client.post("/server/sync").headers["location"] == "/server"
        page = desk.client.get("/server").text
        assert "Synced. 0 changes came" in page and "Last synced" in page and "Synced. 0" not in desk.client.get("/server").text
        two.server.edit(other(two, desk, "item", 1), notes="There")
        desk.edit(1, notes="Here")
        desk.client.post("/server/sync")
        assert "Synced. Nothing else had changed. 1 needs your decision." in desk.client.get("/server").text
        syncing._finished.clear()
        try:
            syncing.job.update(photos=40, sent=7)
            page = desk.client.get("/server").text
            assert "7 of 40 photos" in page and "Sync now" not in page and "Disconnect" not in page
            assert desk.client.post("/server/disconnect").status_code == 409
        finally:
            syncing._finished.set()
        two.cut = "before"
        desk.client.post("/collections/1/items", data={"title": "More"})
        desk.client.post("/server/sync")
        assert "cut" in desk.client.get("/server").text


def test_connecting_again_after_disconnecting(two):
    desk, serv = two.desktop, two.server
    books, _ = desk.new()
    kept, gone = desk.add(books, title="Kept"), desk.add(books, title="Gone")
    desk.photo(kept)
    two.sync()
    with desk:
        desk.client.post("/server/disconnect")
    assert desk.rows("SELECT * FROM agreed") == [] and len(desk.rows("SELECT * FROM items")) == 2 and len(desk.files()) == 1
    desk.edit(kept, title="Kept here")
    desk.post(f"/items/{gone}/delete")
    serv.run("DELETE FROM computers")
    serv.run("INSERT INTO computers (user_id, name, key_hash) VALUES (1, 'PC', ?)", server.auth.hash_token(KEY))
    desk.run("INSERT INTO server (id, address, key, name, connected_at) VALUES (1, 'https://test', ?, 'PC', CURRENT_TIMESTAMP)", vault.lock(KEY))
    assert two.sync()[2] == ["Kept here"]
    assert len(desk.rows("SELECT * FROM collections")) == len(serv.rows("SELECT * FROM collections")) == 1   # no second copy of anything
    assert {r["title"] for r in desk.rows("SELECT title FROM items")} == {"Kept here", "Gone"}


def test_connecting_to_someone_elses_account(two):
    """A second person on the same server can't take over collections that already belong to the first."""
    desk, serv = two.desktop, two.server
    desk.add(desk.new()[0], title="Book")
    two.sync()
    serv.run("UPDATE computers SET user_id = 2")
    with pytest.raises(server.Problem, match="someone else's account"):
        two.sync()
    assert [r["owner_id"] for r in serv.rows("SELECT owner_id FROM collections")] == [1] and len(desk.rows("SELECT * FROM items")) == 1


# ---------- What the server accepts ----------

def push(two, things, key=KEY, **more):
    now = two.server.rows("SELECT history || '-1' AS history, number FROM sync")[0]
    with two.server:
        return browser().post("/sync/changes", headers={"authorization": f"Bearer {key}"}, content=json.dumps({**now, "things": things, **more}))


def test_other_peoples_things_stay_out_of_reach(two):
    serv = two.server
    with serv:
        ben = sign_in("ben")
        private, _ = new_collection(ben)
        secret = add(ben, private, title="Ben's")
    mine = serv.new("6-blank", "Mine")[0]
    with serv:
        reply = browser().get("/sync/changes", headers={"authorization": f"Bearer {KEY}"})
    assert "Ben's" not in reply.text and len([d for d in reply.json()["things"].values() if d["kind"] == "collection"]) == 1
    uid = lambda kind, n: serv.rows("SELECT uid FROM synced WHERE kind = ? AND row_id = ?", kind, n)[0]["uid"]
    with serv:
        connection = db.connect()
        doc = portable.docs(connection, 2)[uid("item", secret)]
        connection.close()
    assert push(two, {uid("item", secret): None}).status_code == 200   # as if it weren't there
    assert push(two, {uid("item", secret): {**doc, "title": "Taken"}}).status_code == 400
    assert push(two, {uid("item", secret): {**doc, "title": "Taken", "collection": uid("collection", mine)}}).status_code == 400
    assert push(two, {"a" * 32: {**doc, "title": "Planted"}}).status_code == 400
    assert serv.rows("SELECT title FROM items") == [{"title": "Ben's"}] and push(two, {}, key="wrong").status_code == 401
    assert push(two, {}, number=0).status_code == 409 and push(two, {}, history="x").status_code == 409


GOOD = {"kind": "item", "collection": "", "title": "T", "notes": "", "quantity": 1, "wanted": 0, "created_at": "2026-01-01 00:00:00", "tags": []}


@pytest.mark.parametrize("bad", [{"title": ""}, {"title": "x" * 301}, {"title": None}, {"title": ["x"]}, {"quantity": -1}, {"quantity": True}, {"quantity": 1.5}, {"wanted": 2},
    {"price_cents": -5}, {"price_cents": 10 ** 30}, {"acquired": "yesterday"}, {"created_at": "now"}, {"tags": ["a,b"]}, {"tags": [" a"]}, {"tags": "a"}, {"source_id": "../x"}, {"kind": "user"},
    {"kind": ["item"]}, {"extra": 1}, {"owner_id": 2}, {"collection": "b" * 32}, {"f:" + "c" * 32: "x"}, {"LINK": "javascript:alert(1)"}, {"LINK": 5}, {"RATING": 9}, {"RATING": True}, {"DATE": "x"},
    {"activity:" + "d" * 32: ["hacked", None, "2026-01-01 00:00:00"]}, {"activity:" + "d" * 32: ["picked", "{", "2026-01-01 00:00:00"]}, {"ink:" + "d" * 32: ["e" * 32, "2026-02-01", "2026-01-01"]},
    {"photos": ["d" * 32]}, *({"photo:" + "d" * 32: photo, "photos": ["d" * 32]} for photo in (1, ["../../x", "photo", None], ["e" * 32, "poster", None], ["e" * 32, "photo", 5], ["e" * 32, ["photo"], None])),
    {"photo:" + "d" * 32: ["e" * 32, "photo", None]}])
def test_bad_values_are_refused(two, bad):
    serv = two.server
    serv.post("/collections", starter="6-blank", name="C")
    for label, kind in (("LINK", "link"), ("RATING", "rating"), ("DATE", "date")):
        serv.post("/collections/1/fields", label=label, type=kind)
    ids = {r["label"]: r["uid"] for r in serv.rows("SELECT label, uid FROM fields JOIN synced ON kind = 'field' AND row_id = fields.id")}
    home = serv.rows("SELECT uid FROM synced WHERE kind = 'collection'")[0]["uid"]
    bad = {f"f:{ids[k]}" if k in ids else k: v for k, v in bad.items()}
    assert push(two, {"a" * 32: {**GOOD, "collection": home}}).status_code == 200
    reply = push(two, {"b" * 31 + "0": {**GOOD, "collection": home, **bad}})
    assert reply.status_code == 400 and reply.json()["problem"] and len(serv.rows("SELECT * FROM items")) == 1


def test_nonsense_is_refused(two):
    with two.server:
        for body in ("", "[]", "{", "[" * 100_000, '{"history": 1}', '{"history": "x", "number": 1, "things": 5}'):
            assert browser().post("/sync/changes", headers={"authorization": f"Bearer {KEY}"}, content=body).status_code in (400, 409)
    for things in ({"short": None}, {"a" * 32: 5}, {"a" * 32: []}, {"a" * 32: {}}):
        assert push(two, things).status_code == 400


def test_gifts_stay_secret(two):
    serv = two.server
    books, _ = serv.new()
    with serv:
        serv.client.post(f"/collections/{books}/items", data={"title": "Wanted", "wanted": "1"})
    two.sync()
    serv.run("INSERT INTO gifts (item_id, user_id) VALUES (1, 2)")
    two.sent.clear()
    assert two.sync() == (0, 0, [])
    two.desktop.edit(two.desktop.rows("SELECT id FROM items")[0]["id"], notes="Hardcover")
    two.sync()
    assert len(serv.rows("SELECT * FROM gifts")) == 1


# ---------- Anything at all ----------

WORDS = ["Salt", "Orbit", "Moth", "Fern", "Rook", "Tide"]


def act(rng, side):
    """Does one random thing through the app's own pages."""
    pick = lambda found: rng.choice(found) if found else None
    collection = pick(side.rows("SELECT * FROM collections"))
    todo = rng.randrange(20)
    if not collection or todo == 0:
        return side.new(rng.choice(["1-books", "3-pens", "4-inks"]), f"C{rng.randrange(1000)}")
    home = collection["id"]
    item = pick(side.rows("SELECT * FROM items WHERE collection_id = ?", home))
    field_list = side.rows("SELECT * FROM fields WHERE collection_id = ?", home)
    texts = [f for f in field_list if f["type"] == "text"]
    shelf = pick(side.rows("SELECT * FROM shelves WHERE collection_id = ? AND kind = 'manual'", home))
    if not item or todo <= 4:
        side.post(f"/collections/{home}/items", title=rng.choice(WORDS) + str(rng.randrange(1000)), quantity="1", tags=",".join(rng.sample(["a", "B", "b", "c"], 2)))
    elif todo <= 8 and texts and not item["wanted"]:
        value = {"title": {"title": str(rng.randrange(1000))}, "notes": {"notes": str(rng.randrange(3))}, "tags": {"tags": ",".join(rng.sample(["a", "b", "c", "D"], 2))},
                 "own": {f"f{rng.choice(texts)['id']}": str(rng.randrange(3))}}[rng.choice(["title", "notes", "tags", "own"])]
        side.edit(item["id"], **value)
    elif todo == 9:
        side.post(f"/items/{item['id']}/delete")
    elif todo == 10:
        side.post(f"/items/{item['id']}/pick")
    elif todo == 11:
        side.post(f"/collections/{home}/shelves", name="Shelf", **({"query": f"f{rng.choice(texts)['id']}=1&sort={rng.choice(['title', *(f"f{f['id']}" for f in texts)])}"} if texts and rng.random() < .5 else {}))
    elif todo <= 13 and shelf:
        ids = [r["id"] for r in side.rows("SELECT id FROM items WHERE collection_id = ?", home)]
        rng.shuffle(ids)
        side.post(f"/shelves/{shelf['id']}/{rng.choice(['items', 'order'])}", item=ids[:rng.randrange(1, len(ids) + 1)])
    elif todo == 14:
        side.post(f"/collections/{home}/fields", label=rng.choice(WORDS), type="text")
    elif todo == 15 and texts:
        field = rng.choice(texts)["id"]
        side.post(f"/fields/{field}/hidden", hidden="1")
        if rng.random() < .5:
            side.post(f"/fields/{field}/delete")
    elif todo == 16 and texts:
        side.post(f"/fields/{rng.choice(texts)['id']}", label=rng.choice(WORDS), role=rng.choice(["", "subtitle"]))
    elif todo == 17:
        pen, ink = (pick(side.rows("SELECT items.id FROM items JOIN collections ON collections.id = collection_id WHERE holds = ?", kind)) for kind in ("pens", "inks"))
        if pen and ink:
            side.post(f"/items/{pen['id']}/ink", ink=ink["id"])
        for link in side.rows("SELECT id FROM item_links WHERE ended IS NULL"):
            if rng.random() < .4:
                side.post(f"/links/{link['id']}/clean")
    elif todo == 18 and rng.random() < .3:
        side.post(f"/collections/{home}/delete", confirm=collection["name"])
    elif todo == 19:
        photos = side.photos(item["id"])
        if not photos or rng.random() < .5:
            side.photo(item["id"], rng.randrange(256))
        else:
            side.post(f"/images/{rng.choice(photos)['id']}/{rng.choice(['first', 'delete'])}")


def nothing_lost(base, before, after):
    """Each side still has everything it added itself, and every value it changed itself."""
    for uid, doc in before.items():
        old = base.get(uid)
        changed = [k for k in doc if not merge.same(k, doc[k], (old or {}).get(k)) and not (old and k == "query")]   # a filter only changes here when its field goes
        if "items" in changed and [i for i in (old or {}).get("items", []) if i in before] == doc["items"]:
            changed.remove("items")   # only shorter because an item was deleted
        if not changed:
            continue
        assert uid in after, ("gone", doc)
        for key in changed:
            if key in ("tags", "items", "options", "role", "pick_value", "query", "photos"):
                if key in ("tags", "items"):
                    assert {str(x).lower() for x in doc[key]} - {str(x).lower() for x in (old or {}).get(key, [])} <= {str(x).lower() for x in after[uid][key]}, (key, doc, after[uid])
                continue
            assert after[uid].get(key) == doc[key], (key, old, doc, after[uid])


@pytest.mark.parametrize("seed", range(int(os.environ.get("SYNC_RUNS", 12))))
def test_nothing_is_ever_lost(two, seed):
    rng = random.Random(seed)
    sides = (two.desktop, two.server)
    for side in sides:
        for _ in range(8):
            act(rng, side)
    two.sync()
    seen = 0
    for _ in range(6):
        base = [side.docs() for side in sides]
        for side in sides:
            for _ in range(rng.randrange(1, 9)):
                act(rng, side)
        before = [side.docs() for side in sides]
        two.cut, two.photos_left = rng.choice([None, None, "before", "after", "photos"]), 1
        if two.cut:
            try:
                two.sync()
            except server.Problem as problem:
                assert str(problem) == "cut"
            two.cut = None
        waiting = two.sync()[2]
        seen += bool(waiting)
        for old, mine, side in zip(base, before, sides):
            nothing_lost(old, mine, side.docs())
        assert waiting or equal(two)
        again = two.sync()
        assert again == (0, 0, waiting), two.why()   # it settles
        for side in sides:
            assert side.files() == {r["name"] for r in side.rows("SELECT name FROM images")}
            assert side.rows("PRAGMA foreign_key_check") == []
            for path in ["/"] + [f"/collections/{r['id']}" for r in side.rows("SELECT id FROM collections")]:
                with side:
                    assert side.client.get(path).status_code in (200, 303)
    for _ in range(8):   # whatever's left can be settled, whichever sides are chosen
        found, seen, _ = offered(two)
        if not found:
            break
        data = seen | {f"pick/{uid}/{key}": rng.choice(sides_) for (_, key), (uid, sides_) in found.items() if rng.random() < .8}
        with two.desktop:
            assert two.desktop.client.post("/server/decisions", data=data).status_code in (303, 422)
            assert syncing._finished.wait(20) and (syncing.job["said"] or (True,))[0], syncing.job
    while offered(two)[0]:
        pytest.fail(f"never settled: {two.last[0].conflicts}")
    assert two.sync() == (0, 0, []) and equal(two)
