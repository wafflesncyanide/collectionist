"""The checklist library, with small stand-ins for each source. Nothing here goes online. Ann is an admin, Ben isn't."""
import gzip
import io
import json
import urllib.error
import urllib.request
import zipfile

import pytest

from app import checklists, db, library
from app.facts import LookupFailed
from conftest import new_collection, rows
from test_cards import paste, saved
from test_family import kid


def zipped(folder, files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name, text in files.items():
            z.writestr(f"{folder}-main/{name}", text)
    return data.getvalue()


MAGIC = """setCode,number,name,rarity,side,isOnlineOnly
LEA,10,Air Elemental,uncommon,,
LEA,2,"Ankh, of Mishra",rare,,
LEA,95★,Shiny,common,,
LEA,7,Fire // Ice,common,a,
LEA,7,Fire // Ice,common,b,
LEA,8,Online Thing,common,,true
MTGO,1,Digital,common,,
"""
MAGIC_CARDS, MAGIC_SETS = "https://mtgjson.com/api/v5/csv/cards.csv.gz", "https://mtgjson.com/api/v5/csv/sets.csv"
POKEMON = "https://codeload.github.com/tradingcarddex/Pokemon-Card-CSV/zip/refs/heads/main"
BASKETBALL = "https://basketball.cards/api/dataset.json"
PAGES = {
    MAGIC_SETS: b"code,name,releaseDate,isOnlineOnly\nLEA,Limited Edition Alpha,1993-08-05,false\nMTGO,Online Set,2002-01-01,true\n",
    MAGIC_CARDS: gzip.compress(MAGIC.encode()),
    POKEMON: zipped("Pokemon-Card-CSV", {
        "README.md": "| Set Name | Cards | CSV File |\n| [Sun & Moon: Promos](https://x) | 2 | [`SM/Pokemon-Sun-Moon-Promos.csv`](SM/x) |\n",
        "SM/Pokemon-Sun-Moon-Promos.csv": "Name,Number,Rarity,URL\nPikachu,1/102,Rare Holo,https://x\nPikachu,1/102,Rare,https://x\nMew,TG01/TG30,,https://x\n",
        "Base/Pokemon-Base-Set-2.csv": "Name,Number,Rarity,URL\n<script>alert(1)</script>,4/130,Common,https://x\n"}),
    "https://codeload.github.com/tradingcarddex/Cyberpunk-Card-CSV/zip/refs/heads/main": zipped("Cyberpunk-Card-CSV", {
        "README.md": "", "sets/Cyberpunk-Beta.csv": "Name,Number,Rarity,URL\nAdam Smasher,β001,Epic,https://x\n"}),
    BASKETBALL: json.dumps({"checklists": [
        {"slug": "2023-24-panini-prizm-basketball", "brand": "Panini Prizm", "year": 2023, "csv": "https://elsewhere.example/x.csv"},
        {"slug": "../../etc", "brand": "Bad", "year": 2023}]}).encode(),
    "https://basketball.cards/checklists/2023-24-panini-prizm-basketball.csv":
        b"number,player,team,subset,rc,ebay_url\n1,Franz Wagner,Orlando Magic,Base,,x\n2,New Kid,Utah Jazz,Base,RC,x\n1,Jayson Tatum,Boston Celtics,Fireworks,,x\nDS-AB,Al Bee,Miami Heat,Fireworks,,x\n"}


@pytest.fixture
def pages(monkeypatch):
    """The sources' pages, which a test can change."""
    found = dict(PAGES)

    def fetch(url):
        if isinstance(found[url], Exception):
            raise found[url]
        return found[url]
    monkeypatch.setattr(library, "_open", fetch)
    monkeypatch.setattr(library, "SECONDS_APART", 0)
    return found


def lists(game):
    return [(r["name"], r["year"], r["part"], r["size"]) for r in rows("SELECT * FROM checklists WHERE game = ? ORDER BY id", game)]


def cards_of(name):
    return [(r["number"], r["player"], r["team"] or r["rarity"], r["rookie"]) for r in rows(
        "SELECT checklist_cards.* FROM checklist_cards JOIN checklists ON checklists.id = checklist_id WHERE name = ? ORDER BY position", name)]


# ---------- Reading each source ----------

def test_magic(pages):
    library.load("magic")
    assert lists("magic") == [("Limited Edition Alpha", 1993, 0, 4)]   # online-only sets and cards are left out
    assert cards_of("Limited Edition Alpha") == [("2", "Ankh, of Mishra", "Rare", 0), ("7", "Fire // Ice", "Common", 0), ("10", "Air Elemental", "Uncommon", 0), ("95★", "Shiny", "Common", 0)]


def test_pokemon_and_cyberpunk(pages):
    library.load("pokemon")
    library.load("cyberpunk")
    assert sorted(lists("pokemon")) == [("Base Set 2", None, 0, 1), ("Sun & Moon: Promos", None, 0, 2)]
    assert cards_of("Sun & Moon: Promos") == [("1/102", "Pikachu", "Rare Holo", 0), ("TG01/TG30", "Mew", "", 0)]
    assert cards_of("Beta") == [("β001", "Adam Smasher", "Epic", 0)]


def test_basketball_keeps_each_kind_of_card_apart(pages):
    library.load("basketball")
    assert lists("basketball") == [("Panini Prizm", 2023, 0, 2), ("Panini Prizm Fireworks", 2023, 1, 2)]
    assert cards_of("Panini Prizm") == [("1", "Franz Wagner", "Orlando Magic", 0), ("2", "New Kid", "Utah Jazz", 1)]
    assert cards_of("Panini Prizm Fireworks") == [("1", "Jayson Tatum", "Boston Celtics", 0), ("DS-AB", "Al Bee", "Miami Heat", 0)]


@pytest.mark.parametrize("typed, printed", [("1", "1/102"), ("001", "1/102"), ("1/102", "1/102"), ("tg1", "TG01/TG30"), ("b1", "β001"), ("b001", "β001"), ("10", "#10"), ("ds-ab", "DS-AB")])
def test_numbers_match_however_they_are_typed(typed, printed):
    assert checklists.key(typed) == checklists.key(printed)


def test_different_numbers_stay_different():
    assert len({checklists.key(n) for n in ("1", "10", "100", "101", "1a", "a1", "A/115", "B/115", "95", "95★", "10a")}) == 11


# ---------- Loading again, and problems ----------

def test_loading_again_updates_without_repeating(pages):
    library.load("magic")
    before = rows("SELECT * FROM checklists")
    library.load("magic")
    assert rows("SELECT * FROM checklists") == before
    pages[MAGIC_CARDS] = gzip.compress((MAGIC + "LEA,11,Newly Found,rare,,\n").encode())
    library.load("magic")
    assert lists("magic") == [("Limited Edition Alpha", 1993, 0, 5)] and rows("SELECT id FROM checklists") == [{"id": before[0]["id"]}]


@pytest.mark.parametrize("problem", [OSError("no network"), urllib.error.HTTPError("x", 503, "busy", {}, None), b"", b"<html>Sorry</html>",
                                     gzip.compress(b"a,b\n1,2\n"), PAGES[MAGIC_CARDS][:60]])
def test_a_bad_download_changes_nothing(pages, problem):
    library.load("magic")
    before = rows("SELECT * FROM checklist_cards"), rows("SELECT * FROM settings")
    pages[MAGIC_CARDS] = problem
    with pytest.raises(LookupFailed):
        library.load("magic")
    assert (rows("SELECT * FROM checklist_cards"), rows("SELECT * FROM settings")) == before


@pytest.mark.parametrize("game, address", [("pokemon", POKEMON), ("basketball", BASKETBALL)])
@pytest.mark.parametrize("reply", [b"", b"not what was expected", b"[]", b"{}"])
def test_other_bad_downloads(pages, game, address, reply):
    pages[address] = reply
    with pytest.raises(LookupFailed):
        library.load(game)
    assert rows("SELECT * FROM checklists") == []


def test_only_the_named_sites_are_followed():
    for url in ("http://mtgjson.com/x", "https://elsewhere.example/x", "file:///etc/passwd"):
        with pytest.raises(urllib.error.URLError):
            library._SameSites().redirect_request(urllib.request.Request("https://mtgjson.com/"), None, 302, "", {}, url)


# ---------- The pages ----------

def finish(client, game):
    assert client.post(f"/library/{game}").headers["location"] == "/library"
    assert library._one.acquire(timeout=20)   # waits for it
    library._one.release()


def test_admins_load_and_remove_a_game(ann, ben, pages):
    for path in ("/library/pokemon", "/library/pokemon/remove"):
        assert ben.post(path).status_code == 403
    assert ben.get("/library").status_code == 403 and ann.post("/library/nonsense").status_code == 404
    finish(ann, "pokemon")
    assert "2 checklists, 3 cards" in ann.get("/library").text
    found = ben.get("/checklists?q=promos").text
    assert "Sun &amp; Moon: Promos" in found and "Pokémon" in found
    ann.post("/library/pokemon/remove")
    assert rows("SELECT * FROM checklists") == rows("SELECT * FROM checklist_cards") == rows("SELECT * FROM settings") == []


def test_only_one_loads_at_a_time_and_problems_show(ann, pages):
    with library._one:
        assert ann.post("/library/pokemon").status_code == 409
    pages[BASKETBALL] = OSError("no network")
    finish(ann, "basketball")
    assert "could not be reached" in ann.get("/library").text


def test_nobody_changes_the_library(ann, ben, pages):
    library.load("pokemon")
    one = rows("SELECT id FROM checklists WHERE name = 'Base Set 2'")[0]["id"]
    page = ann.get(f"/checklists/{one}").text
    assert "Trading Card Dex" in page and "CC BY 4.0" in page and "<script>alert" not in page and "/edit" not in page
    for client in (ann, ben):
        for path in ("edit", "delete", "suggest", "decline"):
            assert client.post(f"/checklists/{one}/{path}", data={"name": "x", "cards": "1 x", "save": "1"}).status_code in (403, 409), path
    assert len(lists("pokemon")) == 2 and rows("SELECT state FROM checklists WHERE id = ?", one) == [{"state": "everyone"}]


def test_searching(ann, ben, pages):
    for game in library.GAMES:
        library.load(game)
    paste(ben, "Prizm Secret")
    connection = db.connect()
    find = lambda user, text, games=None: [c["name"] for c in checklists.search(
        connection, connection.execute("SELECT * FROM users WHERE id = ?", (user,)).fetchone(), text, games)]
    assert find(1, "prizm 2023-24") == find(1, "2023 PRIZM") == ["Panini Prizm", "Panini Prizm Fireworks"]   # whole sets first
    assert find(1, "lea") == ["Limited Edition Alpha"] and find(1, "zzz") == []
    assert "Prizm Secret" in find(2, "prizm") and "Prizm Secret" not in find(1, "prizm")
    assert find(1, "prizm", ["magic"]) == [] and find(2, "prizm", ["magic"]) == ["Prizm Secret"]
    connection.close()


# ---------- Using it ----------

def test_a_stack_of_pokemon(ann, pages):
    library.load("pokemon")
    library.load("basketball")
    cards, f = new_collection(ann, "5a-card-games")
    page = ann.get(f"/collections/{cards}/stack?q=o").text
    assert "Sun &amp; Moon: Promos" in page and "Prizm" not in page   # no basketball in a card game collection
    promos = rows("SELECT id FROM checklists WHERE name LIKE 'Sun%'")[0]["id"]
    send = lambda number, **more: ann.post(f"/collections/{cards}/stack", data={"checklist": promos, "number": number, **more})
    assert send("1").status_code == 303 and send("1").status_code == 409
    assert send("1", parallel="Reverse holo").status_code == 303   # kept apart from the regular one
    custom = json.loads(rows("SELECT custom FROM items ORDER BY id")[0]["custom"])
    assert custom[f["Card number"][1:]] == "1/102" and custom[f["Rarity"][1:]] == "Rare Holo" and custom[f["Set"][1:]] == "Sun & Moon: Promos"
    assert "1 of 2" in ann.get(f"/collections/{cards}/sets").text
    assert ann.post(f"/collections/{cards}/sets/{promos}/want", data={"number": "TG01/TG30"}).status_code == 303
    before = rows("SELECT * FROM items")
    ann.post("/library/pokemon/remove")
    assert len(before) == 3 and rows("SELECT * FROM items") == before


def test_children_can_use_the_library(ben, pages):
    library.load("basketball")
    max_, _ = kid(ben, "max")
    cards, _ = new_collection(max_, "5-trading-cards")
    assert "Panini Prizm" in max_.get(f"/collections/{cards}/stack?q=prizm").text
    assert max_.post(f"/collections/{cards}/stack", data={"checklist": 1, "number": "2"}).status_code == 303
    assert saved(cards) == [("2", "New Kid", "Utah Jazz", True, 1, 0)]


def test_adding_by_name(ann, pages):
    """Magic cards had no printed numbers before 1998."""
    pages[MAGIC_CARDS] = gzip.compress((MAGIC + "LEA,20,Forest,common,,\nLEA,21,Forest,common,,\nLEA,22,Deep Forest,common,,\n").encode())
    library.load("magic")
    cards, f = new_collection(ann, "5a-card-games")
    send = lambda number, **more: ann.post(f"/collections/{cards}/stack", data={"checklist": 1, "number": number, **more})
    assert send("air ele").status_code == 303 and send("ANKH, of mishra").status_code == 303
    page = send("forest")   # two with exactly that name, so the third isn't offered
    assert page.status_code == 422 and "Which one is it?" in page.text and page.text.count('name="pick"') == 2
    assert send("forest", pick="21").status_code == 303
    again = send("air ele")
    assert again.status_code == 409 and 'value="10"' in again.text   # so the next press is about the right card
    assert send("nothing like it").status_code == 422
    assert [(r["title"], json.loads(r["custom"])[f["Card number"][1:]]) for r in rows("SELECT * FROM items ORDER BY id")] == [("Air Elemental", "10"), ("Ankh, of Mishra", "2"), ("Forest", "21")]
