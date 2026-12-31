import io
import shutil
import sqlite3
import threading
from collections import namedtuple
from datetime import datetime, timedelta

import pytest
from PIL import Image

from conftest import add, new_collection, rows, sign_in, titles
from app import backups, config, db, manage


def test_backup_and_restore(ann):
    collection, fields = new_collection(ann)
    item = add(ann, collection, title="Kept", tags="blue", **{fields["Author"]: "Someone"})
    picture = io.BytesIO()
    Image.new("RGB", (50, 50), "green").save(picture, "PNG")
    ann.post(f"/items/{item}/photos", files={"photos": ("a.png", picture.getvalue())})
    ann.post(f"/collections/{collection}/shelves", data={"name": "Mine"})
    ann.post(f"/items/{item}/shelves", data={"shelf": "1"})
    image = rows("SELECT id FROM images")[0]["id"]
    before = ann.get(f"/images/{image}").content
    tables = ["users", "collections", "fields", "items", "images", "tags", "item_tags", "shelves", "shelf_items"]
    saved = [rows(f"SELECT * FROM {t}") for t in tables]

    file = manage.backup(keep=14)   # made while a session is open, as it would be in use

    ann.post(f"/items/{item}/delete")
    add(ann, collection, title="Added later")
    manage.restore(file)

    assert [rows(f"SELECT * FROM {t}") for t in tables] == saved
    assert ann.get("/").headers["location"] == "/login"   # backups hold no sign-ins
    again = sign_in("ann")
    assert titles(again, collection) == ["Kept"]
    assert again.get(f"/images/{image}").content == before
    aside = next(config.DATA_DIR.glob("before-restore-*"))
    assert sqlite3.connect(aside / "collections.db").execute("SELECT title FROM items").fetchall() == [("Added later",)]


def test_a_bad_backup_changes_nothing(ann, tmp_path):
    collection, _ = new_collection(ann)
    add(ann, collection, title="Safe")
    file = manage.backup(keep=14)
    data = bytearray(file.read_bytes())
    start = data.index(b"SQLite format 3")
    data[start + 4096:start + 40960] = b"\xff" * 36864
    bad = tmp_path / "bad.tar"
    bad.write_bytes(data)
    with pytest.raises(backups.BackupFailed):
        manage.restore(bad)
    assert titles(ann, collection) == ["Safe"]


def test_old_backups_are_removed():
    config.BACKUP_DIR.mkdir()
    for n in range(5):
        (config.BACKUP_DIR / f"collections-2020010{n}-000000.tar").touch()
    (config.BACKUP_DIR / "my-own-file.tar").touch()
    newest = manage.backup(keep=2)
    assert sorted(f.name for f in config.BACKUP_DIR.iterdir()) == ["collections-20200104-000000.tar", newest.name, "my-own-file.tar"]


def test_migrations_run_once():
    db.migrate()
    db.migrate()
    assert rows("PRAGMA user_version")[0]["user_version"] == len(db.MIGRATIONS)


def old_backup(when):
    config.BACKUP_DIR.mkdir(exist_ok=True)
    (config.BACKUP_DIR / f"collections-{when:%Y%m%d-%H%M%S}.tar").touch()


@pytest.mark.parametrize("last, now, due", [
    (None, "2026-12-30 12:00", True), ("2026-12-30 01:00", "2026-12-30 12:00", False), ("2026-12-30 00:30", "2026-12-30 00:59", False),
    ("2026-12-30 00:30", "2026-12-30 01:00", True), ("2026-12-29 14:00", "2026-12-30 00:59", False), ("2026-12-29 14:00", "2026-12-30 01:00", True),
    ("2026-12-20 01:00", "2026-12-30 00:10", True)])   # the last is a server that was off for days
def test_when_a_backup_is_due(monkeypatch, last, now, due):
    monkeypatch.setattr(config, "BACKUP_HOUR", 1)
    if last:
        old_backup(datetime.fromisoformat(last))
    assert backups.is_due(datetime.fromisoformat(now)) == due


class Nights:
    """Stands in for the wait between checks, and stops after a few."""
    def __init__(self, rounds):
        self.rounds, self.waits = rounds, []

    def is_set(self):
        return len(self.waits) >= self.rounds

    def wait(self, seconds):
        self.waits.append(seconds)


def test_the_nightly_run(ann, monkeypatch):
    monkeypatch.setattr(config, "BACKUP_HOUR", 1)
    monkeypatch.setattr(backups, "last_failure", "")
    disk = namedtuple("disk", "free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: disk(1000))
    nights = Nights(1)
    backups.nightly(nights)
    assert nights.waits == [backups.RETRY_SECONDS] and backups.finished() == []
    assert "enough free disk space" in ann.get("/account").text
    monkeypatch.setattr(shutil, "disk_usage", lambda path: disk(10 ** 12))
    nights = Nights(3)
    backups.nightly(nights)
    assert nights.waits == [backups.CHECK_SECONDS] * 3 and len(backups.finished()) == 1   # one, not three
    assert 'role="alert"' not in ann.get("/account").text


def test_admins_are_warned_when_backups_stop(ann, ben, monkeypatch):
    old_backup(datetime.now() - timedelta(days=2))
    assert "for over a day" not in ann.get("/account").text   # not scheduled, so nobody expects one
    monkeypatch.setattr(config, "BACKUP_HOUR", 1)
    assert "for over a day" in ann.get("/account").text and "for over a day" not in ben.get("/account").text


def test_the_backups_page(ann, ben):
    assert "No backups yet" in ann.get("/backups").text and "Nightly backups are off" in ann.get("/backups").text
    assert ann.post("/backups").headers["location"] == "/backups?made=1"
    assert "Backed up and checked." in ann.get("/backups?made=1").text and "MB</span>" in ann.get("/backups").text
    assert ben.get("/backups").status_code == ben.post("/backups").status_code == 403 and "/backups" not in ben.get("/account").text
    with backups._only_one():
        reply = ann.post("/backups")
    assert reply.status_code == 500 and "already running" in reply.text and len(backups.finished()) == 1


def test_a_failed_backup_keeps_the_old_ones(ann, monkeypatch):
    for n in range(3):
        old_backup(datetime(2020, 1, 1 + n))
    (config.BACKUP_DIR / "unfinished-old").mkdir()
    monkeypatch.setattr(backups, "check", lambda file: {"files": 99})
    with pytest.raises(backups.BackupFailed):
        backups.make(keep=1)
    assert len(list(config.BACKUP_DIR.iterdir())) == 3   # and nothing half-made is left behind


def test_checking_changes_nothing(ann, capsys):
    collection, _ = new_collection(ann)
    item = add(ann, collection, title="Kept")
    picture = io.BytesIO()
    Image.new("RGB", (50, 50)).save(picture, "PNG")
    ann.post(f"/items/{item}/photos", files={"photos": ("a.png", picture.getvalue())})
    manage.backup()
    before = sorted(p for p in config.DATA_DIR.rglob("*"))
    capsys.readouterr()
    manage.check()
    assert "2 people, 1 collections, 1 items, 1 of 1 photos" in capsys.readouterr().out
    assert sorted(p for p in config.DATA_DIR.rglob("*")) == before
    cut = config.DATA_DIR / "cut.tar"
    cut.write_bytes(backups.finished()[0].read_bytes()[:30000])
    with pytest.raises(backups.BackupFailed):
        manage.check(cut)


def test_it_starts_and_stops_with_the_app(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setattr(config, "BACKUP_HOUR", 1)
    monkeypatch.setattr(config, "SET_ON_SERVER", {"BACKUP_HOUR"})
    running = lambda: [t for t in threading.enumerate() if t.name == "nightly-backup"]
    with TestClient(app, base_url="https://test"):
        threads = running()
        for _ in range(100):
            if backups.finished():
                break
            threading.Event().wait(.05)
        assert len(threads) == 1 and len(backups.finished()) == 1
    threads[0].join(5)
    assert not running()


def test_the_check_button(ann, ben):
    collection, _ = new_collection(ann)
    add(ann, collection, title="One")
    name = backups.make()[0].name
    assert f'value="{name}"' in ann.get("/backups").text
    page = ann.post("/backups/check", data={"name": name}).text
    assert "2 people, 1 collection, 1 item and 0 photos" in page and "already missing" not in page
    assert ben.post("/backups/check", data={"name": name}).status_code == 403
    for wrong in ("", "../collections.db", "collections-20200101-000000.tar"):
        assert ann.post("/backups/check", data={"name": wrong}).status_code == 404
    backups.finished()[0].write_bytes(b"broken")
    reply = ann.post("/backups/check", data={"name": name})
    assert reply.status_code == 500 and "can&#39;t be read" in reply.text
