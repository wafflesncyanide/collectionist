"""The first visit, and the settings an admin can change. Nothing here goes online. Ann is an admin, Ben isn't."""
import os
import subprocess
import sys
import threading

import pytest

from app import backups, config, db, discogs, settings, vault
from app.facts import LookupFailed
from conftest import PASSWORD, browser, rows, sign_in

TOKEN = "MadeUpToken" * 2
FIRST = {"display_name": "Zoe", "username": "zoe", "password": PASSWORD, "again": PASSWORD}


@pytest.fixture
def empty():
    """A new install, before anyone has an account."""
    connection = db.connect()
    connection.execute("DELETE FROM users")
    connection.commit()
    connection.close()


@pytest.fixture
def key():
    vault.prepare()


@pytest.fixture
def accepted(monkeypatch):
    monkeypatch.setattr(discogs, "whose", lambda token: "someone")


def restart():
    config.TOKEN_KEY, config.DISCOGS_TOKEN, config.BACKUP_HOUR, config.BACKUP_KEEP = "", "", None, 14
    vault.prepare()
    connection = db.connect()
    settings.load(connection)
    connection.close()


# ---------- The first visit ----------

def test_the_first_visit_makes_an_admin(empty):
    new = browser()
    assert new.get("/").headers["location"] == "/login" and new.get("/login").headers["location"] == "/setup"
    assert "Welcome to Collectionist" in new.get("/setup").text
    assert new.post("/setup", data=FIRST).headers["location"] == "/settings?new=1"
    assert "all set" in new.get("/settings?new=1").text   # already signed in
    assert [(u["username"], u["role"]) for u in rows("SELECT * FROM users")] == [("zoe", "admin")]
    assert config.BACKUP_HOUR == 1 and config.BACKUP_KEEP == 14


def test_setup_ends_once_there_is_an_account(empty):
    assert browser().post("/setup", data=FIRST).status_code == 303
    late = browser()
    assert late.get("/setup").headers["location"] == "/login" and late.get("/login").status_code == 200
    assert late.post("/setup", data={**FIRST, "username": "eve"}).status_code == 403
    assert len(rows("SELECT * FROM users")) == 1


def test_only_one_of_many_at_once_is_first(empty):
    replies, start = [], threading.Barrier(6)

    def go(n):
        client = browser()
        start.wait()
        replies.append(client.post("/setup", data={**FIRST, "username": f"zoe{n}"}).status_code)
    everyone = [threading.Thread(target=go, args=(n,)) for n in range(6)]
    [t.start() for t in everyone], [t.join() for t in everyone]
    assert sorted(replies) == [303] + [403] * 5 and len(rows("SELECT * FROM users")) == 1


@pytest.mark.parametrize("change, says", [({"again": "different"}, "match"), ({"password": "short", "again": "short"}, "10 characters"),
                                          ({"username": "a b"}, "letters"), ({"display_name": " "}, "Enter a name")])
def test_mistakes_keep_what_was_typed(empty, change, says):
    reply = browser().post("/setup", data={**FIRST, **change})
    assert reply.status_code == 422 and says in reply.text and PASSWORD not in reply.text and rows("SELECT * FROM users") == []
    assert ('value="Zoe"' in reply.text) or "display_name" in change


def test_setup_from_another_site_is_refused(empty):
    assert browser().post("/setup", data=FIRST, headers={"origin": "https://evil.example"}).status_code == 403
    assert rows("SELECT * FROM users") == []


def test_the_https_note(empty, monkeypatch):
    assert "/static/https.js" in browser().get("/setup").text
    monkeypatch.setattr(config, "COOKIE_SECURE", False)   # chosen on the server, so sign-in works either way
    assert "/static/https.js" not in browser().get("/setup").text


# ---------- The settings page ----------

def test_only_admins(ann, ben):
    assert ann.get("/settings").status_code == 200 and "/settings" in ann.get("/account").text
    assert "/settings" not in ben.get("/account").text and ben.get("/settings").status_code == 403
    for path in ("discogs", "discogs/remove", "backups"):
        assert ben.post(f"/settings/{path}", data={"token": TOKEN, "hour": "3", "keep": "3"}).status_code == 403
        assert browser().post(f"/settings/{path}").headers["location"] == "/login"
    assert rows("SELECT * FROM settings") == []


def test_a_discogs_token(ann, key, accepted):
    assert not discogs.ready()
    reply = ann.post("/settings/discogs", data={"token": f" {TOKEN} "})
    assert "Record lookups are on" in reply.text and config.DISCOGS_TOKEN == TOKEN
    assert TOKEN not in reply.text + ann.get("/settings").text and TOKEN not in str(rows("SELECT * FROM settings"))
    assert TOKEN.encode() not in config.DB_FILE.read_bytes()
    restart()
    assert config.DISCOGS_TOKEN == TOKEN
    ann.post("/settings/discogs/remove")
    assert not discogs.ready()
    restart()
    assert not discogs.ready()


def test_a_token_discogs_refuses(ann, key, monkeypatch):
    def refuse(token):
        raise LookupFailed("Discogs didn't accept that token.")
    monkeypatch.setattr(discogs, "whose", refuse)
    assert "Not saved." in ann.post("/settings/discogs", data={"token": TOKEN}).text
    assert ann.post("/settings/discogs", data={"token": "<b>"}).status_code == 422 and not discogs.ready() and rows("SELECT * FROM settings") == []


def test_backup_times(ann):
    assert ann.post("/settings/backups", data={"hour": "4", "keep": "30"}).status_code == 200
    assert (config.BACKUP_HOUR, config.BACKUP_KEEP) == (4, 30)
    restart()
    assert (config.BACKUP_HOUR, config.BACKUP_KEEP) == (4, 30) and "at 4:00" in ann.get("/backups").text
    for bad in ({"hour": "24"}, {"hour": "x"}, {"keep": "0"}, {"keep": "366"}, {"keep": "-1"}, {"keep": "²"}, {"keep": ""}):
        assert ann.post("/settings/backups", data={"hour": "5", "keep": "5", **bad}).status_code == 422
    assert (config.BACKUP_HOUR, config.BACKUP_KEEP) == (4, 30)
    ann.post("/settings/backups", data={"hour": "", "keep": "30"})
    assert config.BACKUP_HOUR is None and "Nightly backups are off" in ann.get("/backups").text


def test_turning_backups_on_needs_no_restart(ann, monkeypatch):
    monkeypatch.setattr(backups, "CHECK_SECONDS", .02)
    with backups.schedule():
        threading.Event().wait(.1)
        assert backups.finished() == []
        ann.post("/settings/backups", data={"hour": "4", "keep": "5"})
        for _ in range(100):
            if backups.finished():
                break
            threading.Event().wait(.05)
        assert len(backups.finished()) == 1


def test_the_server_wins(ann, key, accepted, monkeypatch):
    """An install that sets everything on the server must not change."""
    ann.post("/settings/discogs", data={"token": TOKEN})
    ann.post("/settings/backups", data={"hour": "4", "keep": "30"})
    monkeypatch.setattr(config, "SET_ON_SERVER", {"DISCOGS_TOKEN", "BACKUP_HOUR", "BACKUP_KEEP"})
    config.DISCOGS_TOKEN, config.BACKUP_HOUR, config.BACKUP_KEEP = "from-the-server", 1, 14
    connection = db.connect()
    settings.load(connection)
    connection.close()
    assert ann.post("/settings/discogs", data={"token": TOKEN}).status_code == 409
    ann.post("/settings/backups", data={"hour": "9", "keep": "9"})
    ann.post("/settings/discogs/remove")
    assert (config.DISCOGS_TOKEN, config.BACKUP_HOUR, config.BACKUP_KEEP) == ("from-the-server", 1, 14)
    page = ann.get("/settings").text
    assert "from-the-server" not in page and page.count("be changed here") == 2 and "<select" not in page


# ---------- The key ----------

def test_the_app_makes_its_own_key():
    vault.prepare()
    file, first = config.DATA_DIR / "token.key", config.TOKEN_KEY
    assert vault.ready() and (os.name == "nt" or file.stat().st_mode & 0o777 == 0o600)
    restart()
    assert config.TOKEN_KEY == first
    config.TOKEN_KEY = "k" * 40   # one from the server is used instead
    vault.prepare()
    assert config.TOKEN_KEY == "k" * 40 and file.read_text("utf-8") == first


def test_backups_leave_the_key_out_and_a_new_key_is_survivable(ann, key, accepted):
    import tarfile
    ann.post("/settings/discogs", data={"token": TOKEN})
    file, _ = backups.make()
    with tarfile.open(file) as tar:
        assert [m.name for m in tar] == ["collections.db"]
    (config.DATA_DIR / "token.key").unlink()   # as if restored on another computer
    restart()
    assert not discogs.ready() and ann.get("/settings").status_code == 200


def test_a_key_that_is_too_short(ann, monkeypatch):
    config.TOKEN_KEY = "short"
    vault.prepare()
    assert "too short" in ann.get("/settings").text and ann.post("/settings/discogs", data={"token": TOKEN}).status_code == 409


# ---------- What the server sets ----------

@pytest.mark.parametrize("given, expected", [
    ({}, "[] None 14"),
    ({"DISCOGS_TOKEN": "", "BACKUP_HOUR": "", "BACKUP_KEEP": ""}, "[] None 14"),
    ({"DISCOGS_TOKEN": "t", "BACKUP_HOUR": "1", "BACKUP_KEEP": "14"}, "['BACKUP_HOUR', 'BACKUP_KEEP', 'DISCOGS_TOKEN'] 1 14"),
    ({"BACKUP_HOUR": "0"}, "['BACKUP_HOUR'] 0 14"), ({"BACKUP_HOUR": "99"}, "[] None 14")])
def test_reading_the_servers_settings(given, expected):
    kept = {k: v for k, v in os.environ.items() if k not in ("DISCOGS_TOKEN", "BACKUP_HOUR", "BACKUP_KEEP")}
    code = "from app import config as c; print(sorted(c.SET_ON_SERVER), c.BACKUP_HOUR, c.BACKUP_KEEP)"
    assert subprocess.run([sys.executable, "-c", code], env={**kept, **given}, capture_output=True, text=True, check=True).stdout.strip() == expected


def test_the_about_page(ben, monkeypatch):
    monkeypatch.setattr(config, "WEBSITE", "")
    page = ben.get("/about").text
    assert config.VERSION in page and "Affero" in page and "Trading Card Dex" in page and "Get the code" not in page
    monkeypatch.setattr(config, "WEBSITE", "https://example.com/app")
    assert "https://example.com/app" in ben.get("/about").text and browser().get("/about").status_code == 303
    assert f"## {config.VERSION}\n" in (config.Path(__file__).parent.parent / "CHANGELOG.md").read_text("utf-8")


def test_covers_work_without_setting_a_contact():
    assert config.WEBSITE.startswith("https://") and config.MUSICBRAINZ_CONTACT == config.WEBSITE
