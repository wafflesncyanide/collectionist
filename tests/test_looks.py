import re
import sqlite3

import pytest

from app import config, covers, db
from conftest import add, new_collection, rows


def page(client, collection, query=""):
    reply = client.get(f"/collections/{collection}?{query}")
    assert reply.status_code == 200
    return reply.text


def pockets(html):
    return re.findall(r'</span><b>(.*?)</b>', html)


def test_each_starter_has_its_look(ann):
    looks = {s: page(ann, new_collection(ann, s)[0]) for s in ("1-books", "3-pens", "5-trading-cards")}
    assert ">Tray</a>" in looks["3-pens"] and ">Binder</a>" in looks["5-trading-cards"]
    assert ">Tray</a>" not in looks["1-books"] and ">Binder</a>" not in looks["1-books"]
    assert [r["look"] for r in rows("SELECT look FROM collections ORDER BY id")] == ["shelf", "tray", "binder"]


def test_choosing_a_look(ann, ben):
    collection, _ = new_collection(ann)
    add(ann, collection, title="One")
    form = {"name": "Books", "title_label": "Title"}
    assert 'class="grid portrait planks"' in page(ann, collection)
    for look, shown in (("grid", 'class="grid portrait"'), ("tray", 'class="tray"'), ("binder", 'class="binder"'), ("nonsense", 'class="binder"')):
        ann.post(f"/collections/{collection}/settings", data={**form, "look": look})
        assert shown in page(ann, collection)
    assert '<option value="binder" selected>' in ann.get(f"/collections/{collection}/settings").text
    assert 'class="grid portrait"' in page(ann, collection, "view=covers") and "<table>" in page(ann, collection, "view=list")
    assert 'class="binder"' in page(ann, collection, "view=tray")            # an old address still works
    assert ben.post(f"/collections/{collection}/settings", data={**form, "look": "grid"}).status_code == 404


def test_the_tray_shows_colors_and_inks(ann):
    pens, p = new_collection(ann, "3-pens")
    inks, i = new_collection(ann, "4-inks")
    heron = add(ann, pens, title="Heron", **{p["Color"]: "#123456", p["Brand"]: "Quillmere"})
    rook = add(ann, pens, title="Rook <b>")
    assert page(ann, pens).count(">Empty</span>") == 2 and page(ann, pens) == page(ann, pens)
    dusk, plain = add(ann, inks, title="Dusk", **{i["Color"]: "#abcdef"}), add(ann, inks, title="Plain")
    ann.post(f"/items/{heron}/ink", data={"ink": dusk})
    ann.post(f"/items/{rook}/ink", data={"ink": plain})
    html = page(ann, pens)
    assert 'fill="#123456"' in html and 'fill="#abcdef"' in html and "background:#abcdef" in html
    assert "Dusk</span>" in html and "Plain</span>" in html and "Empty" not in html and "Rook <b>" not in html
    ann.post("/links/1/clean")
    assert page(ann, pens).count(">Empty</span>") == 1


def test_binder_pages(ann):
    cards, _ = new_collection(ann, "5-trading-cards")
    for n in range(20):
        add(ann, cards, title=f"Player {n:02}")
        if n == 4:
            html = page(ann, cards)
            assert html.count('class="pocket" aria-hidden="true"') == 13 and 'class="page unused"' in html and 'aria-label="Pages"' not in html
    first, second = page(ann, cards, "sort=title"), page(ann, cards, "sort=title&page=2")
    assert pockets(first) == [f"Player {n:02}" for n in range(18)] and "Pages 1 and 2 of 3" in first
    assert pockets(second) == ["Player 18", "Player 19"] and "Page 3 of 3" in second and 'aria-label="Page 3"' in second
    assert "view=list&amp;page" not in second and "page=2" not in re.search(r'<div class="looks".*?</div>', second, re.S)[0]
    assert pockets(page(ann, cards, "sort=title&q=Player+07&view=binder")) == ["Player 07"]
    assert page(ann, cards, "view=covers").count('class="cap"') == 20


def test_the_crate(ann):
    records, r = new_collection(ann, "2-records")
    assert "Nothing here yet" in page(ann, records) and 'id="crate"' not in page(ann, records)
    for n in range(10):
        add(ann, records, title=f"Album {n}", **{r["Artist"]: '"><b>Coin'} if n == 0 else {})
    html = page(ann, records, "sort=title")
    sleeves = re.findall(r'<li style="--d:(\d)"( hidden)?( aria-hidden="true")?><a href="/items/\d+" aria-label="(.*?)"', html)
    assert [int(s[0]) for s in sleeves] == list(range(10)) and [bool(s[1]) for s in sleeves] == [False] * 8 + [True] * 2
    assert [bool(s[2]) for s in sleeves] == [False] + [True] * 9 and html.count('tabindex="-1">') >= 9
    assert '<p role="status"><b>Album 0</b>' in html and "1 of 10" in html and '"><b>Coin' not in html
    assert 'class="flip" hidden' in page(ann, records, "q=Album+3") and "Album 3" in page(ann, records, "q=Album+3")


def test_ink_bottles(ann):
    inks, i = new_collection(ann, "4-inks")
    add(ann, inks, title="Dusk", **{i["Color"]: "#1f4e79", i["Percent left"]: "50", i["Brand"]: "Quillmere"})
    add(ann, inks, title="Dregs", **{i["Color"]: "#b3202e", i["Percent left"]: "0", i["Brand"]: "Quillmere"})
    add(ann, inks, title="Vial", **{i["Bottle or sample"]: "Sample"})
    html = page(ann, inks)
    assert ">Bottles</a>" in html and 'fill="#1f4e79"' in html and "Quillmere, used up" in html
    assert 'fill="#b3202e"' not in html                                       # nothing left to draw
    assert html.count("url(#in-sample)") == 1 and 'fill="#1f4e79"' in page(ann, inks, "view=covers")


def test_bottles_fill_and_keep_their_shape():
    surface = lambda **ink: float(re.search(r'<rect y="([\d.]+)"', covers.bottle(**ink))[1])
    assert surface(left=100) < surface() < surface(left=50) < surface(left=1) and surface(left=750) == surface(left=100)
    assert "<rect y=" not in covers.bottle(left=0) and "<rect y=" not in covers.bottle(left=-5)
    assert covers.bottle("Quillmere") == covers.bottle("Quillmere") and "<b>" not in covers.bottle(color='"><b>')


def test_upgrading_moves_records_and_inks(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "old.db")
    old = sqlite3.connect(config.DB_FILE)
    old.executescript(";".join(m.read_text("utf-8") for m in db.MIGRATIONS[:8]) + """;
        INSERT INTO users (username, display_name, password_hash, role) VALUES ('a', 'A', 'x', 'admin');
        INSERT INTO collections (owner_id, name, cover_shape, look, lookup, pick_event) VALUES (1, 'Records', 'square', 'grid', 'discogs', 'played'),
            (1, 'On a shelf', 'square', 'shelf', 'discogs', 'played'), (1, 'Coasters', 'square', 'grid', NULL, 'picked'), (1, 'Inks', 'wide', 'grid', NULL, 'inked');
        UPDATE collections SET holds = 'inks' WHERE name = 'Inks';
        PRAGMA user_version = 8;""")
    old.close()
    db.migrate()
    assert [r["look"] for r in rows("SELECT look FROM collections ORDER BY id")] == ["crate", "shelf", "grid", "bottles"]


def test_upgrading_sets_looks_and_adds_pen_colors(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "old.db")
    old = sqlite3.connect(config.DB_FILE)
    old.executescript(";".join(m.read_text("utf-8") for m in db.MIGRATIONS[:7]) + """;
        INSERT INTO users (username, display_name, password_hash, role) VALUES ('a', 'A', 'x', 'admin');
        INSERT INTO collections (owner_id, name, cover_shape, holds) VALUES (1, 'Books', 'portrait', NULL), (1, 'Records', 'square', NULL),
            (1, 'Cards', 'portrait', NULL), (1, 'Pens', 'wide', 'pens'), (1, 'More pens', 'wide', 'pens'), (1, 'Old pens', 'wide', 'pens');
        INSERT INTO fields (collection_id, label, type, position, role) VALUES (3, 'Card number', 'text', 1, NULL), (3, 'Parallel', 'text', 2, NULL),
            (4, 'Brand', 'text', 7, 'subtitle'), (5, 'Barrel', 'color', 1, NULL), (5, 'Trim', 'color', 2, NULL), (6, 'Color', 'text', 1, NULL);
        INSERT INTO items (collection_id, title, custom) VALUES (5, 'Heron', '{"4": "#123456"}');
        PRAGMA user_version = 7;""")
    old.close()
    db.migrate()
    assert [r["look"] for r in rows("SELECT look FROM collections ORDER BY id")] == ["shelf", "grid", "binder", "tray", "tray", "tray"]
    assert [tuple(r.values()) for r in rows("SELECT collection_id, label, type, position FROM fields WHERE role = 'color' ORDER BY collection_id")] == [
        (4, "Color", "color", 8), (5, "Barrel", "color", 1), (6, "Pen color", "color", 2)]
    assert len(rows("SELECT * FROM fields")) == 8 and rows("SELECT custom FROM items")[0]["custom"] == '{"4": "#123456"}'
