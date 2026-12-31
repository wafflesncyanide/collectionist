"""Loads ready-made checklists for whole games from open sources. Only this file talks to them, and only when an admin asks.

What each source allows (read 2026-12-31):
  MTGJSON: MIT license. Offers whole-database files for this.
  Trading Card Dex: CC BY 4.0, so it's credited on every checklist, with a note that the layout was changed.
  basketball.cards: CC0, which asks for nothing. Credited anyway.
Beckett isn't used, because its site turns programs away.

Nothing from a source is trusted: sizes are capped, addresses are built here rather than taken from a file, and the pages
show all of it as plain text.
"""
import csv
import gzip
import io
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from typing import Callable

from app import checklists, config, db
from app.facts import LookupFailed

HOSTS = {"mtgjson.com", "codeload.github.com", "basketball.cards"}
SECONDS_APART = 0.5
MOST_BYTES = 150_000_000
MOST_LISTS, MOST_CARDS = 20_000, 1_000_000

_log = logging.getLogger("uvicorn.error")
_one = threading.Lock()   # one game at a time
status = {"game": None, "done": 0, "total": 0, "problem": "", "failed": None}


# ---------- Fetching ----------

class _SameSites(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, url):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in HOSTS:
            raise urllib.error.URLError("sent somewhere unexpected")
        return super().redirect_request(request, fp, code, message, headers, url)


_opener = urllib.request.build_opener(_SameSites)


def _open(url):
    with _opener.open(urllib.request.Request(url, headers={"User-Agent": config.USER_AGENT, "Accept": "*/*"}), timeout=60) as reply:
        data = reply.read(MOST_BYTES + 1)
    if len(data) > MOST_BYTES:
        raise ValueError("too big")
    return data


def _rows(data):
    """The lines of a CSV file, by column name."""
    return csv.DictReader(io.TextIOWrapper(data, encoding="utf-8-sig", newline=""))


def _in_order(cards):
    return sorted(cards, key=lambda c: [(0, int(p), "") if p.isdecimal() else (1, 0, p) for p in re.split(r"(\d+)", c["number"].casefold()) if p])


def _card(number, player, **more):
    return {"number": number.strip(), "player": player.strip(), **{k: v.strip() if isinstance(v, str) else v for k, v in more.items()}}


# ---------- Each source. They all give (its name there, set name, year, whether it's part of a bigger set, cards) ----------

def magic():
    sets = {row["code"]: row for row in _rows(io.BytesIO(_open("https://mtgjson.com/api/v5/csv/sets.csv"))) if row["isOnlineOnly"] != "true"}
    cards = {}
    with gzip.open(io.BytesIO(_open("https://mtgjson.com/api/v5/csv/cards.csv.gz"))) as file:
        for n, row in enumerate(_rows(file)):
            if n > MOST_CARDS:
                raise ValueError("too big")
            # A card with two faces is listed once for each, and some cards only exist online.
            if row["setCode"] in sets and row["side"] in ("", "a") and row["isOnlineOnly"] != "true":
                cards.setdefault(row["setCode"], []).append(_card(row["number"], row["name"], rarity=row["rarity"].capitalize()))
    return [(code, sets[code]["name"], sets[code]["releaseDate"][:4], False, _in_order(found)) for code, found in cards.items()]


def _trading_card_dex(repository, prefix):
    """Every set of a game, in one file. The README has the sets' proper names."""
    files = zipfile.ZipFile(io.BytesIO(_open(f"https://codeload.github.com/tradingcarddex/{repository}/zip/refs/heads/main")))
    if sum(file.file_size for file in files.infolist()) > MOST_BYTES:
        raise ValueError("too big")
    inside = {file.partition("/")[2]: file for file in files.namelist()}
    names = {path: name for name, path in re.findall(r"^\| \[(.+?)\]\([^)]*\) \|[^|]*\| \[`(.+?\.csv)`\]", files.read(inside["README.md"]).decode(), re.MULTILINE)}
    found = []
    for path, file in inside.items():
        if path.endswith(".csv"):
            name = names.get(path) or path.rpartition("/")[2].removeprefix(prefix).removesuffix(".csv").replace("-", " ")
            with files.open(file) as data:
                found.append((path, name, "", False, [_card(row["Number"], row["Name"], rarity=row["Rarity"]) for row in _rows(data)]))
    return found


def pokemon():
    return _trading_card_dex("Pokemon-Card-CSV", "Pokemon-")


def cyberpunk():
    return _trading_card_dex("Cyberpunk-Card-CSV", "Cyberpunk-")


def basketball():
    """Sets here reuse card numbers for the special cards inside them, so each kind of card gets its own checklist."""
    for entry in json.loads(_open("https://basketball.cards/api/dataset.json"))["checklists"]:
        slug, brand, year = str(entry["slug"]), str(entry["brand"]), str(entry["year"])
        if not re.fullmatch(r"[a-z0-9-]{1,120}", slug):
            continue
        time.sleep(SECONDS_APART)
        kinds = {}
        for row in _rows(io.BytesIO(_open(f"https://basketball.cards/checklists/{slug}.csv"))):
            kinds.setdefault(row["subset"].strip(), []).append(_card(row["number"], row["player"], team=row["team"], rookie=bool(row["rc"].strip())))
        for kind, cards in kinds.items():
            yield f"{slug}/{kind}", brand if kind in ("", "Base") else f"{brand} {kind}", year, not kind.startswith("Base"), cards


@dataclass
class Game:
    name: str
    kind: str       # "sport" or "game"
    covers: str
    source: str
    site: str
    license: str
    license_link: str
    fetch: Callable


CC_BY = ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/")
GAMES = {
    "magic": Game("Magic: The Gathering", "game", "Every printed set since 1993. Online-only sets are left out.",
                  "MTGJSON", "https://mtgjson.com", "MIT", "https://mtgjson.com/license/", magic),
    "pokemon": Game("Pokémon", "game", "Every set the source lists. It doesn't give years.",
                    "Trading Card Dex", "https://github.com/tradingcarddex/Pokemon-Card-CSV", *CC_BY, pokemon),
    "cyberpunk": Game("Cyberpunk", "game", "Every set, including the beta decks.",
                      "Trading Card Dex", "https://github.com/tradingcarddex/Cyberpunk-Card-CSV", *CC_BY, cyberpunk),
    "basketball": Game("Basketball", "sport", "Most sets from the 2023-24 season on, with a separate checklist for each kind of special card.",
                       "basketball.cards", "https://basketball.cards/checklists/", "CC0", "https://creativecommons.org/publicdomain/zero/1.0/", basketball)}


# ---------- Saving ----------

def _save(connection, game, source_id, name, year, part, cards):
    """Adds or updates one checklist. Returns False if it has nothing usable."""
    found = {}
    for card in cards:
        card["key"] = checklists.key(card["number"])
        if card["key"] and card["player"] and len(card["number"]) <= 30:
            found.setdefault(card["key"], {**card, **{k: card.get(k, "")[:200] for k in ("player", "team", "rarity")}})   # a few sources repeat a number
    name, year = " ".join(name.split())[:200], int(year) if re.fullmatch(r"[12]\d{3}", year) else None
    if not found or not name:
        return False
    old = connection.execute("SELECT id FROM checklists WHERE game = ? AND source_id = ?", (game, source_id)).fetchone()
    if old:
        connection.execute("UPDATE checklists SET name = ?, year = ?, part = ? WHERE id = ?", (name, year, part, old["id"]))
        saved = [(c["number"], c["player"], c["team"], bool(c["rookie"]), c["rarity"]) for c in checklists.cards(connection, old["id"])]
        if saved == [(c["number"], c["player"], c.get("team", ""), bool(c.get("rookie")), c["rarity"]) for c in found.values()]:
            return True
    list_id = old["id"] if old else connection.execute(
        "INSERT INTO checklists (name, year, state, game, source_id, part) VALUES (?, ?, 'everyone', ?, ?, ?)", (name, year, game, source_id, part)).lastrowid
    checklists.save_cards(connection, list_id, list(found.values()))
    return True


def load(game):
    """Fetches a game and saves it one set at a time, so other people can keep using the app meanwhile."""
    connection = db.connect()
    try:
        found, done = GAMES[game].fetch(), 0
        status["total"] = len(found) if isinstance(found, list) else 0
        for one in found:
            if done >= MOST_LISTS:
                raise ValueError("too many sets")
            done += _save(connection, game, *one)
            connection.commit()
            status["done"] = done
        if not done:
            raise ValueError("nothing there")
        connection.execute("INSERT OR REPLACE INTO settings (name, value) VALUES (?, datetime('now'))", (f"library_{game}",))
        connection.commit()
        _log.info("Library: loaded %s sets for %s", done, game)
    except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError, csv.Error, zipfile.BadZipFile) as error:
        connection.rollback()
        _log.warning("Library: loading %s failed: %r", game, error)
        reached = isinstance(error, urllib.error.HTTPError) or not isinstance(error, OSError)
        raise LookupFailed(f"{GAMES[game].source} {'sent something unexpected' if reached else 'could not be reached'}. Anything already loaded still works. Try again later.") from None
    finally:
        connection.close()


def _work(game):
    try:
        load(game)
    except LookupFailed as problem:
        status.update(problem=str(problem), failed=game)
    except Exception:   # a bug or a full disk: say so rather than leaving the page waiting
        _log.exception("Library: loading %s failed", game)
        status.update(problem="Something went wrong. The app's log has the details.", failed=game)
    finally:
        status["game"] = None
        _one.release()


def start(game):
    """Loads a game in the background. Returns False if one is already loading."""
    if not _one.acquire(blocking=False):
        return False
    status.update(game=game, done=0, total=0, problem="", failed=None)
    threading.Thread(target=_work, args=(game,), daemon=True, name="library").start()
    return True


def loaded(connection):
    """How many checklists and cards each game has, and when it was last loaded all the way through."""
    dates = {row["name"].removeprefix("library_"): row["value"] for row in connection.execute("SELECT * FROM settings WHERE name LIKE 'library_%'")}
    return {row["game"]: {**dict(row), "loaded_at": dates.get(row["game"])} for row in connection.execute(
        "SELECT game, count(*) AS lists, sum(size) AS cards FROM checklists WHERE game IS NOT NULL GROUP BY game")}


def remove(connection, game):
    connection.execute("DELETE FROM checklists WHERE game = ?", (game,))
    connection.execute("DELETE FROM settings WHERE name = ?", (f"library_{game}",))
