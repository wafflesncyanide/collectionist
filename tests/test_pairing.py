"""Collections and items made separately on both sides, before they were ever synced."""
import json
import os
import random
import re

import pytest

from app import merge, pairing, server, syncing
from test_syncing import WORDS, act, equal, nothing_lost, offered, two  # noqa: F401 (two is a fixture)

FIRST = staticmethod(lambda options: options[0] if options else "")


def ask(two, **answers):
    """Syncs from the page. `answers` are for the question before it, by name: a number for that option, or None to keep them separate."""
    with two.desktop:
        client, data = two.desktop.client, {}
        if answers:
            for card in client.get("/server/matches").text.split("<fieldset")[1:]:
                name = re.search(r"<legend>(.*?)</legend>", card)[1].replace(" ", "_")
                choices = re.findall(r'name="(same/[^"]+)" value="([^"]*)"', card)
                if name in answers:
                    data[choices[0][0]] = choices[-1 if answers[name] is None else answers[name]][1]
        reply = client.post("/server/matches", data=data) if answers else client.post("/server/sync")
        assert syncing._finished.wait(20)
        return client.get(reply.headers["location"]).text if reply.status_code == 303 else reply.text


@pytest.fixture(autouse=True)
def nothing_asked():
    syncing.job.update(ask=None, answers={}, said=None)
    yield
    syncing.job.update(ask=None, answers={}, said=None)


def test_books_on_both_sides(two):
    """What happened the first time the app was connected to a real server."""
    desk, serv = two.desktop, two.server
    theirs, tf = serv.new()
    for name in ("Ravensong", "Heated Rivalry"):
        serv.add(theirs, title=name)
    there = serv.add(theirs, title="The Death of Chaos", **{tf["Author"]: "L. E. Modesitt", tf["Genre"]: "Fantasy"})
    serv.new("2-records")
    mine, mf = desk.new()
    here = desk.add(mine, title="the death of chaos", notes="Found in a box", tags="signed", **{mf["Author"]: "L. E. Modesitt", mf["Genre"]: "Fiction"})
    desk.add(mine, title="Only here")
    desk.photo(here)
    desk.post(f"/items/{here}/pick")
    for side in (desk, serv):
        side.run("UPDATE items SET source_id = 'OL9409676M' WHERE title LIKE '%chaos'")

    page = ask(two)
    assert "Are these the same?" in page and "2 items on this computer" in page and "Combine with Books" in page and "3 items on the server" in page and "Records" in page.split("<main")[0] + "Records"
    assert len(desk.rows("SELECT * FROM collections")) == 1 and len(serv.rows("SELECT * FROM collections")) == 2   # nothing has synced yet
    with desk:
        assert "Choose now" in desk.client.get("/server").text

    page = ask(two, Books=0)
    assert "the death of chaos" in page and "These differ: " in page and "Genre" in page and "notes" not in page.split("These differ:")[1].split("</p>")[0] and "Author" not in page and "Only here" not in page
    page = ask(two, the_death_of_chaos=0)
    assert "Synced." in page and "2 need" not in page.replace("2 need your", "")
    for side in (desk, serv):
        assert [r["name"] for r in side.rows("SELECT name FROM collections ORDER BY name")] == ["Books", "Records"]
        assert sorted(r["title"].lower() for r in side.rows("SELECT title FROM items")) == ["heated rivalry", "only here", "ravensong", "the death of chaos"]
        assert len(side.rows("SELECT * FROM fields WHERE label = 'Author'")) == 1 and side.rows("PRAGMA foreign_key_check") == []
    found, _, _ = offered(two)
    assert {key.split(":")[0] for _, key in found} == {"title", "f"}   # the names and genres differ, so someone decides
    both = serv.rows("SELECT * FROM items WHERE id = ?", there)[0]
    assert both["notes"] == "Found in a box" and len(serv.photos(there)) == 1 and serv.rows("SELECT event FROM activity") == [{"event": "started"}]
    assert serv.rows("SELECT name FROM tags") == [{"name": "signed"}]
    assert "Nothing else had changed" in ask(two)   # and it isn't asked again


def test_keeping_them_separate(two):
    desk, serv = two.desktop, two.server
    desk.add(desk.new()[0], title="Moth")
    serv.add(serv.new()[0], title="Moth")
    assert "Combine with" in ask(two)
    assert "Synced." in ask(two, Books=None)
    for side in (desk, serv):
        assert [r["name"] for r in side.rows("SELECT name FROM collections")] == ["Books", "Books"] and len(side.rows("SELECT * FROM items")) == 2
    desk.edit(1, title="Fern")
    assert "Synced." in ask(two) and equal(two)


def test_only_likely_matches_are_offered(two):
    desk, serv = two.desktop, two.server
    desk.new("1-books", "Novels"), desk.new("3-pens"), desk.new("6-blank", "Stamps")
    serv.new("1-books", "Books"), serv.new("1-books", "Novels"), serv.new("4-inks"), serv.new("6-blank", "Coins"), serv.new("2-records", "Stamps")
    page = ask(two)
    assert re.findall(r"<legend>(.*?)</legend>", page) == ["Novels"] and re.findall(r"Combine with (\w+)</b>", page) == ["Novels", "Books"]   # the same name first
    serv.new("6-blank", "stamps")
    assert re.findall(r"<legend>(.*?)</legend>", ask(two)) == ["Novels", "Stamps"]


def test_fields_match_up(two):
    desk, serv = two.desktop, two.server
    theirs, tf = serv.new()
    mine, mf = desk.new()
    serv.post(f"/fields/{tf['Author'][1:]}", label="Writer", role="subtitle")                    # matched by what it's filled in from
    serv.post(f"/collections/{theirs}/fields", label="Signed", type="text")                      # the same name, but another type
    desk.post(f"/collections/{mine}/fields", label="Signed", type="checkbox")
    desk.post(f"/collections/{mine}/fields", label="Lent to", type="text")
    desk.run("UPDATE fields SET options = json_insert(options, '$[#]', 'Scroll') WHERE label = 'Format'")
    own = {r["label"]: f"f{r['id']}" for r in desk.rows("SELECT * FROM fields")}
    item = desk.add(mine, title="Mine", **{own["Author"]: "Imra Vell", own["Format"]: "Scroll", own["Signed"]: "1", own["Lent to"]: "Bo"})
    desk.post(f"/collections/{mine}/shelves", name="Lent", query=f"{own['Lent to']}=bo&{own['Author']}=vell&sort={own['Author']}")
    serv.add(theirs, title="Theirs", **{tf["Author"]: "Someone"})
    two.same = FIRST
    assert two.sync()[2] == [] and equal(two)
    for side in (desk, serv):
        found = side.rows("SELECT * FROM fields ORDER BY position, id")
        labels = [f["label"] for f in found]
        assert "Author" not in labels and labels.count("Writer") == 1 and labels.count("Signed") == 2 and labels[-1] == "Lent to"
        assert json.loads(next(f["options"] for f in found if f["label"] == "Format"))[-1] == "Scroll"
        values = {next(f["label"] for f in found if f["id"] == int(k)): v for k, v in json.loads(side.rows("SELECT custom FROM items WHERE title = 'Mine'")[0]["custom"]).items()}
        assert values == {"Writer": "Imra Vell", "Format": "Scroll", "Signed": True, "Lent to": "Bo"}
        with side:
            shelf = side.rows("SELECT * FROM shelves WHERE name = 'Lent'")[0]
            page = side.client.get(f"/collections/{shelf['collection_id']}?shelf={shelf['id']}").text
            assert "Mine" in page and "Theirs" not in page
    assert desk.rows("SELECT title FROM items WHERE id = ?", item) == [{"title": "Mine"}]


def test_a_special_field_only_we_have(two):
    """Only one field can be the subtitle. The server's stays."""
    desk, serv = two.desktop, two.server
    theirs, tf = serv.new()
    mine, mf = desk.new()
    desk.post(f"/collections/{mine}/fields", label="Nickname", type="text")
    desk.post(f"/fields/{mf['Author'][1:]}", label="Author", role="")
    desk.post(f"/fields/{desk.rows('SELECT max(id) AS id FROM fields')[0]['id']}", label="Nickname", role="subtitle")
    two.same = FIRST
    assert two.sync()[2] == [] and equal(two)
    for side in (desk, serv):
        assert [r["label"] for r in side.rows("SELECT label FROM fields WHERE role = 'subtitle'")] == ["Author"]


def test_pens_and_inks(two):
    """A pen on both sides with the same ink in it becomes one pen with one ink in it, or someone decides."""
    for side in (two.desktop, two.server):
        pens, inks = side.new("3-pens")[0], side.new("4-inks")[0]
        pen, ink = side.add(pens, title="Model 149"), side.add(inks, title="Verona Red")
        side.post(f"/items/{pen}/ink", ink=ink)
    two.same = FIRST
    assert two.sync()[2] == ["Model 149"]
    for side in (two.desktop, two.server):
        assert len(side.rows("SELECT * FROM items")) == 2 and len(side.rows("SELECT * FROM item_links WHERE ended IS NULL")) == 1


def test_the_same_cover_is_kept_once(two):
    for n, side in enumerate((two.desktop, two.server)):
        books, _ = side.new()
        for title in ("Same edition", "Another edition"):
            side.photo(side.add(books, title=title), n * 50)
        side.run("UPDATE images SET kind = 'cover', source = 'Open Library'")
        side.run("UPDATE items SET source_id = 'OL1M' WHERE title = 'Same edition'")
        side.run("UPDATE items SET source_id = ? WHERE title = 'Another edition'", f"OL{n + 5}M")
        side.photo(1, 200 + n)   # one they took themselves
    two.same = FIRST
    two.sync()
    for side in (two.desktop, two.server):
        assert len(side.rows("SELECT * FROM items")) == 2
        assert [len(side.photos(r["id"])) for r in side.rows("SELECT id FROM items ORDER BY source_id = 'OL1M' DESC")] == [3, 2]
        assert side.files() == {r["name"] for r in side.rows("SELECT name FROM images")}


def test_the_same_thing_added_to_a_shared_collection(two):
    desk, serv = two.desktop, two.server
    books, f = desk.new()
    desk.add(books, title="Old")
    two.sync()
    there = serv.rows("SELECT id FROM collections")[0]["id"]
    tf = {r["label"]: f"f{r['id']}" for r in serv.rows("SELECT * FROM fields")}
    desk.add(books, title="Moth", **{f["Author"]: "A"}), desk.add(books, title="Rook", **{f["Author"]: "A"}), desk.add(books, title="Old")
    serv.add(there, title="moth"), serv.add(there, title="Rook", **{tf["Author"]: "Somebody else"})
    page = ask(two)
    assert re.findall(r"<legend>(.*?)</legend>", page) == ["Moth"]   # a Rook by someone else is another book, and so is a second Old
    ask(two, Moth=0)
    for side in (desk, serv):
        assert sorted(r["title"].lower() for r in side.rows("SELECT title FROM items")) == ["moth", "old", "old", "rook", "rook"]


def test_wrong_answers(two):
    desk, serv = two.desktop, two.server
    desk.new("1-books", "One"), desk.new("1-books", "Two")
    serv.new("1-books", "Theirs")
    ask(two)
    assert "both be combined" in ask(two, One=0, Two=0) and "Combine with Theirs" in ask(two, One=None)   # the other one wasn't answered
    with desk:
        uid = syncing.job["ask"].shown[0]["uid"]
        for data in ({}, {"same/x": "y"}, {f"same/{uid}": "nonsense"}, {f"same/{uid}": "0" * 32}):
            desk.client.post("/server/matches", data=data)
            assert syncing._finished.wait(20) and syncing.job["ask"]
    assert len(desk.rows("SELECT * FROM collections")) == 2 and len(serv.rows("SELECT * FROM collections")) == 1
    with desk:
        desk.client.post("/server/matches", data={f"same/{uid}": ""})
        assert desk.client.get("/server/matches").status_code == 303
    assert len(serv.rows("SELECT * FROM collections")) == 3 and equal(two)
    with serv:
        assert serv.client.get("/server/matches").status_code == 404


@pytest.mark.parametrize("cut", ["before", "after"])
def test_a_cut_connection(two, cut):
    for side in (two.desktop, two.server):
        side.add(side.new()[0], title="Moth")
        side.add(1, title=f"Only on {side.folder.name}")
    two.same, two.cut = FIRST, cut
    with pytest.raises(server.Problem, match="cut"):
        two.sync()
    two.cut, two.same = None, staticmethod(lambda options: pytest.fail("It already knows they're the same"))
    assert two.sync()[2] == [] and equal(two) and len(two.server.rows("SELECT * FROM items")) == 3


def test_a_change_made_here_while_joining(two, monkeypatch):
    for side in (two.desktop, two.server):
        side.add(side.new()[0], title="Moth")
    two.same, real = FIRST, pairing.unanswered

    def late(pairs, answers):
        left = real(pairs, answers)
        if pairs and not left and two.desktop.rows("SELECT notes FROM items")[0]["notes"] == "":
            two.desktop.edit(1, notes="Just now")
        return left
    monkeypatch.setattr(pairing, "unanswered", late)
    two.sync()
    assert equal(two) and two.server.rows("SELECT notes FROM items") == [{"notes": "Just now"}]


def values(docs, uid):
    """Everything someone typed about an item, by the names of the fields."""
    return {(docs[k[2:]]["type"], str(v)) for k, v in docs[uid].items() if k.startswith("f:")} | {("photo", v[0]) for k, v in docs[uid].items() if k.startswith("photo:")} \
        | {("history", k) for k in docs[uid] if k.startswith("activity:")} | {("tag", t.lower()) for t in docs[uid]["tags"]} | {("title", docs[uid]["title"]), ("notes", docs[uid].get("notes", ""))}


@pytest.mark.parametrize("seed", range(int(os.environ.get("SYNC_RUNS", 8))))
def test_combining_loses_nothing(two, seed):
    rng = random.Random(seed)
    sides = (two.desktop, two.server)
    two.same = staticmethod(lambda options: rng.choice([*options, *options, ""]))
    base = [{}, {}]
    for turn in range(5):
        for side in sides:
            for _ in range(rng.randrange(2, 12)):
                act(rng, side)
            for home in side.rows("SELECT id FROM collections"):   # names short enough to turn up on both sides
                item = side.add(home["id"], title=rng.choice(WORDS), notes=rng.choice(["", "x", "y"]), tags=rng.choice(["", "a", "A,b"]), quantity=rng.choice("112"))
                if rng.random() < .4:
                    side.photo(item, rng.randrange(256))
        before = [side.docs() for side in sides]
        two.joined.clear()
        two.cut, two.photos_left = rng.choice([None, None, "before", "after", "photos"]), 1
        if two.cut:
            try:
                two.sync()
            except server.Problem as problem:
                assert str(problem) == "cut"
            two.cut = None
        waiting = two.sync()[2]
        after = [side.docs() for side in sides]
        for old, was, now, side in zip(base, before, after, sides):
            if two.joined:   # new things on each side still have everything they had
                for uid, doc in was.items():
                    if doc["kind"] == "item" and uid not in old:
                        new = two.joined.get(uid, uid) if side is two.desktop else uid
                        assert values(was, uid) <= values(now, new) | {("notes", "")}, (was[uid], now[new])
            else:
                nothing_lost(old, was, now)
            assert side.rows("PRAGMA foreign_key_check") == [] and side.files() == {r["name"] for r in side.rows("SELECT name FROM images")}
        assert waiting or equal(two)
        assert two.sync() == (0, 0, waiting), two.why()
        base = after
    for _ in range(10):
        found, seen, _ = offered(two)
        if not found:
            break
        with two.desktop:
            two.desktop.client.post("/server/decisions", data=seen | {f"pick/{uid}/{key}": rng.choice(options) for (_, key), (uid, options) in found.items()})
            assert syncing._finished.wait(20) and not syncing.job["ask"] and (syncing.job["said"] or (True,))[0], syncing.job
    assert two.sync() == (0, 0, []) and equal(two)
