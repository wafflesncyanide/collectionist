import json
import re
import sqlite3
from datetime import date, timedelta

import pytest

from app import config, db
from conftest import add, new_collection, rows


def ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


@pytest.fixture
def desk(ann):
    """Two pens and two inks, one of them used up."""
    pens, p = new_collection(ann, "3-pens")
    inks, i = new_collection(ann, "4-inks")
    return {"pens": pens, "inks": inks, "left": i["Percent left"],
            "heron": add(ann, pens, title="Heron", **{p["Brand"]: "Quillmere"}), "rook": add(ann, pens, title="Rook"),
            "dusk": add(ann, inks, title="Dusk", **{i["Brand"]: "Ardenne", i["Color"]: "#1f4e79", i["Percent left"]: "80"}),
            "empty": add(ann, inks, title="Dregs", **{i["Percent left"]: "0"})}


def ink(client, pen, ink, day=""):
    return client.post(f"/items/{pen}/ink", data={"ink": ink, "day": day})


def test_inking_and_cleaning_show_in_both_histories(ann, desk):
    page = ann.get(f"/items/{desk['heron']}").text
    assert "Dusk, Ardenne</option>" in page and "Dregs (used up)</option>" in page
    assert ink(ann, desk["heron"], desk["dusk"], ago(10)).status_code == 303
    page = ann.get(f"/items/{desk['heron']}").text
    assert "Inked with" in page and "10 days" in page and "Ink this pen" not in page
    assert "Heron" in ann.get(f"/items/{desk['dusk']}").text
    listed = ann.get("/inked").text
    assert "1 inked, 1 empty" in listed and "Quillmere" in listed and "#1f4e79" in listed

    assert ann.post("/links/1/clean", data={"day": ago(3)}).status_code == 303
    for item in (desk["heron"], desk["dusk"]):
        page = ann.get(f"/items/{item}").text
        assert "History</h3>" in page and "7 days" in page
    assert "No pens are inked" in ann.get("/inked").text
    assert re.fullmatch(r"[0-9a-f-]{36}", rows("SELECT uid FROM item_links")[0]["uid"])


def test_things_that_cannot_be_right(ann, desk):
    heron, dusk = desk["heron"], desk["dusk"]
    for reply, message in ((ink(ann, heron, dusk, ago(-1)), "in the future"), (ink(ann, heron, dusk, "soon"), "Enter a date"),
                           (ink(ann, heron, ""), "Choose an ink"), (ink(ann, heron, desk["rook"]), "fountain pen inks"),
                           (ink(ann, dusk, dusk), "fountain pens")):
        assert reply.status_code == 422 and message in reply.text
    assert ink(ann, heron, 999).status_code == 404 and rows("SELECT * FROM item_links") == []

    ink(ann, heron, dusk, ago(5))
    assert "already inked" in ink(ann, heron, desk["empty"]).text
    assert "before the pen was inked" in ann.post("/links/1/clean", data={"day": ago(6)}).text
    ann.post("/links/1/clean", data={"day": ago(2)})
    ann.post("/links/1/clean", data={"day": ago(1)})        # a second click changes nothing
    assert rows("SELECT ended FROM item_links") == [{"ended": ago(2)}]
    assert "still had its last ink" in ink(ann, heron, dusk, ago(4)).text
    assert ink(ann, heron, dusk, ago(2)).status_code == 303  # cleaned and filled again the same day


def test_cleaned_by_mistake(ann, desk):
    ink(ann, desk["heron"], desk["dusk"], ago(5))
    assert ann.post("/links/1/clean", data={"from": "list"}).headers["location"] == "/inked?cleaned=1"
    assert "/links/1/reopen" in ann.get("/inked?cleaned=1").text and "It isn't cleaned yet" in ann.get(f"/items/{desk['heron']}").text
    ann.post("/links/1/reopen")
    assert rows("SELECT started, ended FROM item_links") == [{"started": ago(5), "ended": None}]
    ann.post("/links/1/clean")
    ink(ann, desk["heron"], desk["empty"])
    assert "inked again since" in ann.post("/links/1/reopen").text
    assert ann.post("/links/2/delete", data={"from": "ink"}).headers["location"] == f"/items/{desk['empty']}#inking"
    assert len(rows("SELECT * FROM item_links")) == 1


def test_picking_a_pair(ann, desk):
    for _ in range(8):
        answer = ann.get(f"/collections/{desk['pens']}/pick").json()
        assert answer["partner"]["title"] == "Dusk" and answer["total"] == 2   # never the used-up one
    done = ann.post(answer["go"]).json()
    assert done["message"].endswith("is now inked with Dusk.")
    for _ in range(8):
        other = ann.get(f"/collections/{desk['pens']}/pick").json()
        assert other["pick"]["id"] != answer["pick"]["id"] and other["total"] == 1 and not other["again"]
    assert ann.post(done["undo"]).json() == {"message": "Undone."} and rows("SELECT * FROM item_links") == []

    from_ink = ann.get(f"/collections/{desk['inks']}/pick").json()             # the other way round
    assert from_ink["pick"]["title"] == "Dusk" and from_ink["partner"]["title"] in ("Heron", "Rook")
    assert from_ink["go"] == f"/items/{from_ink['partner']['id']}/ink/{desk['dusk']}"
    ink(ann, desk["heron"], desk["dusk"]), ink(ann, desk["rook"], desk["dusk"])
    assert "already inked" in ann.get(f"/collections/{desk['pens']}/pick").json()["message"]
    assert "already inked" in ann.get(f"/collections/{desk['inks']}/pick").json()["message"]
    assert "already inked" in ann.post(from_ink["go"]).json()["message"] and len(rows("SELECT * FROM item_links")) == 2


def test_when_every_ink_is_used_up(ann, desk):
    ann.post(f"/items/{desk['dusk']}", data={"title": "Dusk", desk["left"]: "0"})
    assert "used up" in ann.get(f"/collections/{desk['pens']}/pick").json()["message"]
    assert "used up" in ann.get(f"/collections/{desk['inks']}/pick").json()["message"]


def test_pens_alone_are_still_picked(ann):
    pens, _ = new_collection(ann, "3-pens")
    pen = add(ann, pens, title="Heron")
    assert "start an Inks collection" in ann.get(f"/items/{pen}").text
    answer = ann.get(f"/collections/{pens}/pick").json()
    assert "partner" not in answer and answer["go"] == f"/items/{pen}/pick"
    assert ann.post(answer["go"]).json()["undo"] == "/activity/1/undo"


def test_nobody_elses_pens_or_inks_are_used(ann, ben, desk):
    pens, _ = new_collection(ben, "3-pens")
    pen = add(ben, pens, title="Mine")
    assert "Dusk" not in ben.get(f"/items/{pen}").text
    assert "partner" not in ben.get(f"/collections/{pens}/pick").json()
    assert ink(ben, pen, desk["dusk"]).status_code == 404 and ben.post(f"/items/{pen}/ink/{desk['dusk']}").status_code == 404
    ink(ann, desk["heron"], desk["dusk"])
    assert "Heron" not in ben.get("/inked").text and ben.get("/inked?cleaned=1").status_code == 404


def test_the_setting_and_deleting(ann, desk):
    ink(ann, desk["heron"], desk["dusk"])
    settings = {"name": "Pens", "title_label": "Model"}
    ann.post(f"/collections/{desk['pens']}/settings", data=settings)
    assert rows("SELECT holds FROM collections WHERE id = ?", desk["pens"])[0]["holds"] == "pens"
    ann.post(f"/collections/{desk['pens']}/settings", data={**settings, "holds": ""})
    assert "Inked with" in ann.get(f"/items/{desk['heron']}").text       # what's recorded still shows
    assert "including its 1 inking" in ann.get(f"/items/{desk['dusk']}").text
    ann.post(f"/items/{desk['dusk']}/delete")
    assert rows("SELECT * FROM item_links") == []


def test_upgrading_finds_pens_and_inks(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "old.db")
    old = sqlite3.connect(config.DB_FILE)
    old.executescript(";".join(m.read_text("utf-8") for m in db.MIGRATIONS[:6]) + """;
        INSERT INTO users (username, display_name, password_hash, role) VALUES ('a', 'A', 'x', 'admin');
        INSERT INTO collections (owner_id, name, pick_event) VALUES (1, 'My pens', 'picked'), (1, 'My inks', 'inked'), (1, 'Books', 'started');
        INSERT INTO fields (collection_id, label, type, options, position, required, hidden, role, pick_value, lookup_key) VALUES
            (1, 'Nib size', 'dropdown', '["Fine"]', 1, 0, 0, NULL, NULL, NULL), (1, 'Filling system', 'text', '[]', 2, 0, 1, NULL, NULL, NULL),
            (2, 'Color', 'color', '[]', 1, 0, 0, 'color', NULL, NULL), (2, 'Percent left', 'number', '[]', 2, 1, 0, NULL, NULL, NULL),
            (3, 'Read status', 'dropdown', '["Unread", "Reading"]', 1, 0, 0, 'status', 'Reading', 'x');
        INSERT INTO items (collection_id, title, custom) VALUES (2, 'Dusk', '{"4": 50}');
        PRAGMA user_version = 6;""")
    old.row_factory = sqlite3.Row
    before = [dict(r) for r in old.execute("SELECT * FROM fields ORDER BY id")]
    old.close()
    db.migrate()
    assert [r["holds"] for r in rows("SELECT holds FROM collections ORDER BY id")] == ["pens", "inks", None]
    before[3]["role"] = "amount"
    *kept, added = rows("SELECT * FROM fields ORDER BY id")
    assert kept == before and (added["collection_id"], added["label"]) == (1, "Color")   # a later update gives pens a color
    assert json.loads(rows("SELECT custom FROM items")[0]["custom"]) == {"4": 50} and rows("PRAGMA foreign_key_check") == []
