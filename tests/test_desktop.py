"""The desktop app on its own: one person, no signing in, and nobody else gets in."""
import io
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from PIL import Image

from conftest import add, browser, new_collection, rows, sign_in
from app import backups, config, db, discogs, syncing, vault
from app.routes import collections
from desktop import service

KEY = "only-the-window-knows"


@pytest.fixture
def window(monkeypatch):
    """The app as its own window sees it. Ann is the one person here."""
    monkeypatch.setattr(config, "WINDOW_KEY", KEY)
    monkeypatch.setattr(config, "DESKTOP", True)
    monkeypatch.setattr(config, "TOKEN_KEY", "k" * 40)
    client = browser()
    client.headers["x-window-key"] = KEY
    return client


def photo(client, item, color=0):
    file = io.BytesIO()
    Image.new("RGB", (30, 20), (color, 90, 120)).save(file, "JPEG")
    assert client.post(f"/items/{item}/photos", files={"photos": ("a.jpg", file.getvalue(), "image/jpeg")}, data={"kind": "photo"}).status_code == 303
    return rows("SELECT name FROM images ORDER BY id DESC")[0]["name"]


def test_only_the_window_gets_in(window):
    books, _ = new_collection(window)
    add(window, books, title="Mine")
    assert "Mine" in window.get(f"/collections/{books}").text
    for headers in ({}, {"x-window-key": ""}, {"x-window-key": "wrong"}, {"x-window-key": KEY + "x"}, {"x-window-key": "é"}):
        other = browser()
        for path in ("/", f"/collections/{books}", "/healthz", "/static/style.css", "/login", "/backups"):
            reply = other.get(path, headers={k: v.encode() for k, v in headers.items()})
            assert reply.status_code == 403 and "Mine" not in reply.text
        assert other.post("/collections", data={"starter": "1-books"}, headers={k: v.encode() for k, v in headers.items()}).status_code == 403
    assert window.post("/collections", data={"starter": "1-books"}, headers={"origin": "https://elsewhere.test"}).status_code == 403


def test_pages_about_other_people_are_gone(window):
    books, _ = new_collection(window)
    for path in ("/people", "/users", "/account", "/login", "/setup", "/connect/x", "/join/x", "/computers/new", "/sync/hello", "/sync/changes"):
        assert window.get(path).status_code == 404, path
    for path in ("/logout", "/login", "/setup", "/users", "/people", "/account", f"/collections/{books}/shares"):
        assert window.post(path).status_code == 404, path


def test_nothing_links_to_a_missing_page(window):
    """Follows every link there is, and looks for words that only make sense with other people around."""
    records, _ = new_collection(window, "2-records")
    for starter in ("1-books", "3-pens", "4-inks", "5-trading-cards", "6-blank"):
        add(window, new_collection(window, starter)[0], title="Something")
    add(window, records, title="A record")
    window.post(f"/collections/{records}/items", data={"title": "Wanted", "wanted": "1"})
    window.post("/backups")
    todo, done = ["/"], set()
    while todo:
        path = todo.pop()
        if path in done:
            continue
        done.add(path)
        reply = window.get(path)
        assert reply.status_code in (200, 303), path
        if reply.status_code == 303:
            todo.append(reply.headers["location"])
        if "text/html" not in reply.headers.get("content-type", ""):
            continue
        for words in ("Sign out", "Your people", "Accounts", "everyone here", "an admin", "An admin", "Share with", "on the server", "Nightly", "your account"):
            assert words not in reply.text, (path, words)
        todo += [link for link in re.findall(r'href="(/[^"#?]*)', reply.text) if not link.startswith("/static")]
    assert {"/settings", "/backups", "/server", "/about", "/checklists"} <= done and len(done) > 30


def test_one_discogs_token_does_everything(window, monkeypatch):
    monkeypatch.setattr(discogs, "whose", lambda token: "ann-on-discogs")
    assert "Record lookups are on" in window.post("/settings/discogs", data={"token": "a" * 40}).text
    assert rows("SELECT username FROM discogs_accounts") == [{"username": "ann-on-discogs"}] and config.DISCOGS_TOKEN == "a" * 40
    window.post("/settings/discogs/remove")
    assert rows("SELECT * FROM discogs_accounts") == [] and config.DISCOGS_TOKEN == ""


def test_restoring_a_backup(window):
    books, _ = new_collection(window)
    item = add(window, books, title="Before")
    kept, removed = photo(window, item, 10), photo(window, item, 20)
    window.post("/backups")
    first = backups.finished()[0]
    window.post(f"/images/{rows('SELECT id FROM images WHERE name = ?', removed)[0]['id']}/delete")
    window.post(f"/items/{item}", data={"title": "After", "quantity": "1"})
    later = photo(window, add(window, books, title="Added later"), 30)
    connection = db.connect()
    connection.execute("INSERT INTO server (id, address, key, name, history, number, connected_at) VALUES (1, 'https://now.test', 'k', 'PC', 'h', 9, '2026-01-01 00:00:00')")
    connection.execute("INSERT INTO agreed VALUES ('u', '{}', '{}')")
    connection.commit()
    connection.close()
    history = rows("SELECT history FROM sync")
    assert "Restore this backup" in window.get("/backups").text

    os.rename(first, first := first.with_name("collections-20260101-010000.tar"))   # backups made in the same second have the same name
    with syncing.paused():
        reply = window.post("/backups/restore", data={"name": first.name})
        assert reply.status_code == 500 and "syncing right now" in reply.text and len(rows("SELECT * FROM items")) == 2
    assert window.post("/backups/restore", data={"name": first.name}).headers["location"] == "/backups?restored=1"
    assert rows("SELECT title FROM items") == [{"title": "Before"}] and {r["name"] for r in rows("SELECT name FROM images")} == {kept, removed}
    assert {f.name for f in config.IMAGE_DIR.iterdir()} == {f"{n}{s}.jpg" for n in (kept, removed) for s in ("", "_small")}
    assert rows("SELECT address, history, number, waiting FROM server") == [{"address": "https://now.test", "history": None, "number": 0, "waiting": "[]"}]
    assert rows("SELECT * FROM agreed") == [] and rows("SELECT history FROM sync") != history
    assert rows("PRAGMA journal_mode") == [{"journal_mode": "wal"}] and rows("PRAGMA foreign_key_check") == []
    add(window, books, title="Still works")

    assert len(backups.finished()) == 2   # what was there just before can be put back too
    window.post("/backups/restore", data={"name": backups.finished()[0].name})
    assert {r["title"] for r in rows("SELECT title FROM items")} == {"After", "Added later"} and (config.IMAGE_DIR / f"{later}.jpg").exists()
    for name in ("", "../collections.db", "collections-20000101-000000.tar"):
        assert window.post("/backups/restore", data={"name": name}).status_code == 404


def test_a_damaged_backup_changes_nothing(window):
    new_collection(window)
    config.BACKUP_DIR.mkdir(exist_ok=True)
    (config.BACKUP_DIR / "collections-20260101-010000.tar").write_bytes(b"not a backup")
    reply = window.post("/backups/restore", data={"name": "collections-20260101-010000.tar"})
    assert reply.status_code == 500 and "be read" in reply.text and len(rows("SELECT * FROM collections")) == 1


def test_a_server_cannot_be_restored_from_its_page(ann):
    new_collection(ann)
    ann.post("/backups")
    assert "Restore this backup" not in ann.get("/backups").text
    assert ann.post("/backups/restore", data={"name": backups.finished()[0].name}).status_code == 404


# ---------- Opening it ----------

def test_where_data_goes(monkeypatch, tmp_path):
    monkeypatch.delenv("COLLECTIONIST_DATA", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "linux")
    assert service.data_folder() == tmp_path / "collectionist"
    monkeypatch.setenv("XDG_DATA_HOME", "not/a/full/path")
    assert service.data_folder() == Path.home() / ".local/share/collectionist"
    monkeypatch.setattr(sys, "platform", "darwin")
    assert service.data_folder() == Path.home() / "Library/Application Support/Collectionist"
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert service.data_folder() == tmp_path / "Local" / "Collectionist"


OPEN = """
import json, sys, urllib.request, urllib.error
from pathlib import Path
from desktop import service
folder = service.data_folder()
service.prepare(folder)
try:
    running = service.Service(folder)
except service.CannotStart as problem:
    print(json.dumps({"problem": str(problem)}))
    sys.exit()
def get(path, key=running.key):
    try:
        with urllib.request.urlopen(urllib.request.Request(running.address + path, headers={"X-Window-Key": key})) as reply:
            return reply.status
    except urllib.error.HTTPError as error:
        return error.code
result = {"address": running.address, "key": running.key, "home": get("/"), "other": get("/", "x"), "settings": get("/settings")}
running.stop()
print(json.dumps(result))
"""


def open_app(folder):
    """Opens and closes the real thing in a program of its own, without the window."""
    import json
    done = subprocess.run([sys.executable, "-c", OPEN], cwd=Path(__file__).parent.parent, env={**os.environ, "COLLECTIONIST_DATA": str(folder)}, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def look(folder, sql):
    connection = sqlite3.connect(folder / "collections.db")
    found = connection.execute(sql).fetchall()
    connection.commit()
    connection.close()
    return found


def test_opening_it(tmp_path):
    folder = tmp_path / "new" / "place"
    first = open_app(folder)
    assert (first["home"], first["settings"], first["other"]) == (200, 200, 403) and first["address"].startswith("http://127.0.0.1:")
    assert os.name == "nt" or folder.stat().st_mode & 0o077 == 0   # nobody else can look inside
    assert look(folder, "SELECT username, role FROM users") == [("owner", "admin")]
    second = open_app(folder)
    assert second["address"] == first["address"] and second["key"] != first["key"] and len(look(folder, "SELECT * FROM users")) == 1
    assert first["key"] not in (folder / "collectionist.log").read_text("utf-8")


def test_a_backup_is_made_before_an_update(tmp_path):
    folder = tmp_path / "data"
    open_app(folder)
    for old in folder.glob("backups/*.tar"):
        old.unlink()
    newest = look(folder, "PRAGMA user_version")[0][0]
    look(folder, f"PRAGMA user_version = {newest + 1}")
    assert "newer version" in open_app(folder)["problem"] and not list(folder.glob("backups/*.tar"))
    look(folder, "DROP TABLE ink_tokens")   # back to just before the last update
    look(folder, f"PRAGMA user_version = {newest - 1}")
    assert open_app(folder)["home"] == 200 and look(folder, "PRAGMA user_version")[0][0] == newest
    with tarfile.open(sorted(folder.glob("backups/*.tar"))[0]) as tar:
        tar.extract("collections.db", tmp_path / "out", filter="data")
    assert look(tmp_path / "out", "PRAGMA user_version")[0][0] == newest - 1


# ---------- On Linux ----------

on_linux = pytest.mark.skipif(sys.platform != "linux", reason="only for Linux")

@pytest.fixture(autouse=True)
def same_environment():
    before = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(before)


@on_linux
def test_adding_it_to_the_menu(monkeypatch, tmp_path):
    from desktop import linux
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setenv("APPIMAGE", "/opt/My Apps/Collectionist.AppImage")
    linux.get_ready()
    entry = tmp_path / "share/applications/collectionist.desktop"
    assert 'Exec="/opt/My Apps/Collectionist.AppImage"' in entry.read_text("utf-8") and "TryExec=/opt/My Apps/Collectionist.AppImage\n" in entry.read_text("utf-8")
    icon = tmp_path / "share/icons/hicolor/scalable/apps/collectionist.svg"
    assert icon.read_text("utf-8").startswith("<svg") and f"\nIcon={icon}\n" in entry.read_text("utf-8")
    monkeypatch.setenv("APPIMAGE", "/opt/Collectionist.AppImage")   # moved
    linux.get_ready()
    assert 'Exec="/opt/Collectionist.AppImage"' in entry.read_text("utf-8")
    monkeypatch.setenv("APPIMAGE", '/tmp/x" --bad "$(touch y).AppImage')
    linux.get_ready()
    assert "bad" not in entry.read_text("utf-8")
    monkeypatch.delenv("APPIMAGE")   # run some other way
    entry.unlink()
    linux.get_ready()
    assert not entry.exists()


@on_linux
def test_programs_it_opens_get_the_systems_libraries(monkeypatch):
    from desktop import linux
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("APPIMAGE", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/inside/the/package")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    linux.get_ready()
    assert "LD_LIBRARY_PATH" not in os.environ
    monkeypatch.setenv("LD_LIBRARY_PATH", "/inside/the/package")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usual")
    linux.get_ready()
    assert os.environ["LD_LIBRARY_PATH"] == "/usual"


@on_linux
def test_finding_certificates(monkeypatch, tmp_path):
    import ssl
    from types import SimpleNamespace
    from desktop import linux
    (tmp_path / "certs.pem").write_text("x")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setattr(linux, "CERTIFICATES", (str(tmp_path / "missing"), str(tmp_path / "certs.pem")))
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: SimpleNamespace(cafile="/found"))
    linux.get_ready()
    assert "SSL_CERT_FILE" not in os.environ
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: SimpleNamespace(cafile=None))
    linux.get_ready()
    assert os.environ["SSL_CERT_FILE"] == str(tmp_path / "certs.pem")


@on_linux
def test_the_sandbox_is_only_left_out_where_it_cannot_work(monkeypatch):
    from desktop import linux
    for allowed in (True, False):
        monkeypatch.delenv("QTWEBENGINE_DISABLE_SANDBOX", raising=False)
        monkeypatch.setattr(linux, "can_sandbox", lambda: allowed)
        linux.get_ready()
        assert ("QTWEBENGINE_DISABLE_SANDBOX" in os.environ) != allowed


def test_only_the_right_tools_are_used(monkeypatch, tmp_path):
    from desktop import build
    monkeypatch.setattr(build, "WORK", tmp_path)
    with pytest.raises(SystemExit, match="--fetch"):   # never downloads without being told to
        build.tool("runtime", False)
    monkeypatch.setattr(build.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"something else"))
    with pytest.raises(SystemExit, match="wasn't kept"):
        build.tool("runtime", True)
    assert not (tmp_path / "tools/runtime").exists()
    (tmp_path / "tools/runtime").write_bytes(b"changed later")
    with pytest.raises(SystemExit, match="isn't the file"):
        build.tool("runtime", False)


@on_linux
def test_laying_out_the_package(tmp_path):
    from desktop import build
    (tmp_path / "program").mkdir()
    (tmp_path / "program/collectionist").write_text("x")
    build.lay_out(tmp_path / "program", tmp_path / "AppDir")
    assert (tmp_path / "AppDir/AppRun").read_text("utf-8") == "x" and (tmp_path / "AppDir/.DirIcon").read_text("utf-8").startswith("<svg")
    entry = (tmp_path / "AppDir/collectionist.desktop").read_text("utf-8")
    assert "\nExec=collectionist\n" in entry and "\nIcon=collectionist\n" in entry and "TryExec" not in entry


def test_a_mac_loses_only_the_empty_folder(tmp_path):
    from desktop import mac
    versions = tmp_path / "Qt" / "lib" / "QtWebEngineCore.framework" / "Versions"
    (versions / "A" / "Resources").mkdir(parents=True)
    mac.tidy(tmp_path)   # nothing to do
    (versions / "Resources").mkdir()
    mac.tidy(tmp_path)
    assert [x.name for x in versions.iterdir()] == ["A"] and (versions / "A" / "Resources").is_dir()
    (versions / "Resources").mkdir()
    (versions / "Resources" / "needed").touch()
    mac.tidy(tmp_path)
    assert (versions / "Resources" / "needed").exists()
