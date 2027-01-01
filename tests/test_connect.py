"""Connecting the desktop app to a server. The server is a second, real copy of the app with its own data folder."""
import html
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from conftest import PASSWORD, browser, rows, sign_in
from app import auth, config, manage, server

HERE = Path(__file__).resolve().parent.parent
MAKE = ("import sys; from app import db; from app.routes.users import create; db.migrate(); c = db.connect(); "
        "[create(c, n, n.title(), sys.argv[1], r) for n, r in (('cara', 'admin'), ('dan', 'member'), ('kid', 'child'))]; c.commit()")


class Server:
    def __init__(self, folder):
        self.file = folder / "collections.db"
        env = {**os.environ, "DATA_DIR": str(folder), "COOKIE_SECURE": "0", "DESKTOP": ""}
        subprocess.run([sys.executable, "-c", MAKE, PASSWORD], cwd=HERE, env=env, check=True, timeout=30)
        with socket.socket() as spare:
            spare.bind(("127.0.0.1", 0))
            port = spare.getsockname()[1]
        self.address = f"http://127.0.0.1:{port}"
        self.process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"], cwd=HERE, env=env)
        for _ in range(100):
            try:
                httpx.get(self.address + "/healthz")
                return
            except httpx.TransportError:
                time.sleep(0.1)
        raise RuntimeError("The second copy didn't start.")

    def sign_in(self, name):
        client = httpx.Client(base_url=self.address, headers={"origin": self.address})
        assert client.post("/login", data={"username": name, "password": PASSWORD}).status_code == 303
        return client

    def rows(self, sql):
        connection = sqlite3.connect(self.file)
        connection.row_factory = sqlite3.Row
        found = [dict(r) for r in connection.execute(sql)]
        connection.close()
        return found


@pytest.fixture(scope="module")
def hosted(tmp_path_factory):
    it = Server(tmp_path_factory.mktemp("server"))
    yield it
    it.process.terminate()
    it.process.wait(10)


@pytest.fixture
def desktop(monkeypatch, ann):
    monkeypatch.setattr(config, "DESKTOP", True)
    monkeypatch.setattr(config, "TOKEN_KEY", "k" * 40)
    return ann


def ask_to_connect(desktop, hosted, name="Office PC"):
    """Returns the address the person opens on the server."""
    assert desktop.post("/server", data={"address": hosted.address + "/collections/3?x=1", "name": name}).status_code == 303
    page = desktop.get("/server").text
    link = html.unescape(re.search(r'href="(http[^"]+/computers/new[^"]+)"', page)[1])
    assert "/static/server.js" in page and "isn't encrypted" in html.unescape(page)
    return link.removeprefix(hosted.address), re.search(r'class="code">([^<]+)<', page)[1]


def approve(person, link):
    key, name = (httpx.URL(link).params[n] for n in ("key", "name"))
    return person.post("/computers", data={"key": key, "name": name})


def test_connecting_and_disconnecting(desktop, hosted):
    cara = hosted.sign_in("cara")
    link, code = ask_to_connect(desktop, hosted)
    desktop.post("/server/check")
    assert "Approve this computer" in desktop.get("/server").text and hosted.rows("SELECT * FROM computers") == []
    page = cara.get(link).text
    assert "Connect Office PC?" in page and code in page and hosted.rows("SELECT * FROM computers") == []   # opening it approves nothing
    assert approve(cara, link).status_code == 303
    assert "Office PC is connected" in cara.get(link).text
    desktop.post("/server/check")
    page = desktop.get("/server").text
    assert "<h1>Connected</h1>" in page and "<b>Cara</b>" in page and "server.js" not in page
    assert "Office PC" in cara.get("/account").text

    key = server._key(rows("SELECT * FROM server")[0])
    saved = hosted.rows("SELECT * FROM computers")[0]
    assert key not in str(saved) and key not in link and saved["key_hash"] == auth.hash_token(key)
    assert key not in str(rows("SELECT * FROM server"))
    assert desktop.post("/server", data={"address": hosted.address, "name": "x"}).status_code == 409

    assert "still on this computer" in desktop.post("/server/disconnect").text
    assert hosted.rows("SELECT * FROM computers") == rows("SELECT * FROM server") == []


def test_removing_a_computer_on_the_server(desktop, hosted):
    cara, dan = hosted.sign_in("cara"), hosted.sign_in("dan")
    link, _ = ask_to_connect(desktop, hosted)
    approve(cara, link)
    desktop.post("/server/check")
    assert "someone else" in dan.get(link).text and "Office PC" not in dan.get("/account").text
    approve(dan, link)   # can't take over a computer that's already connected
    number = hosted.rows("SELECT id, user_id FROM computers")
    assert number[0]["user_id"] == 1
    dan.post(f"/computers/{number[0]['id']}/remove")
    assert len(hosted.rows("SELECT * FROM computers")) == 1
    cara.post(f"/computers/{number[0]['id']}/remove")
    desktop.post("/server/check")
    assert "Approve this computer" in desktop.get("/server").text   # it can be approved again with the same key
    approve(cara, link)
    desktop.post("/server/check")
    assert "<h1>Connected</h1>" in desktop.get("/server").text
    desktop.post("/server/disconnect")


def test_a_server_that_cannot_be_reached(desktop):
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{closed.getsockname()[1]}"
        reply = desktop.post("/server", data={"address": address, "name": "PC"})
        assert reply.status_code == 422 and "be reached" in reply.text and address in reply.text and rows("SELECT * FROM server") == []
        connection = sqlite3.connect(config.DB_FILE)
        from app import vault
        connection.execute("INSERT INTO server (id, address, key, name, person, connected_at) VALUES (1, ?, ?, 'PC', 'Cara', '2026-01-01 00:00:00')", (address, vault.lock("key")))
        connection.commit()
        assert desktop.post("/server/check").status_code == 502 and rows("SELECT connected_at FROM server")[0]["connected_at"]   # still connected
        assert "Remove this computer on your account page" in desktop.post("/server/disconnect").text and rows("SELECT * FROM server") == []


@pytest.mark.parametrize("typed, tidy", [("collections.example.com", "https://collections.example.com"), (" https://Shelf.example:8443/login?next=/ ", "https://shelf.example:8443"),
    ("http://10.0.0.5:6450", "http://10.0.0.5:6450"), ("http://[::1]:80/", "http://[::1]:80")])
def test_addresses(typed, tidy):
    assert server.tidy_address(typed) == tidy


@pytest.mark.parametrize("typed", ["", "ftp://example.com", "file:///etc/passwd", "https://", "https://me:secret@example.com", "https://example.com:port", "two words"])
def test_bad_addresses(typed):
    with pytest.raises(server.Problem):
        server.tidy_address(typed)


@pytest.mark.parametrize("status, body, message", [(200, b"<html>", "no Collectionist server"), (404, b"<html>", "no Collectionist server"), (200, b"[]", "no Collectionist server"),
    (302, b"", "somewhere else"), (502, b"", "working properly"), (200, b'{"app": "collectionist", "sync": 99}', "Update this app"), (401, b'{"app": "collectionist", "sync": 0}', "Update the server")])
def test_other_answers(monkeypatch, status, body, message):
    import io, urllib.error

    def opened(request, timeout):
        if status == 200:
            return io.BytesIO(body)
        raise urllib.error.HTTPError(request.full_url, status, "", {}, io.BytesIO(body))
    monkeypatch.setattr(server._opener, "open", opened)
    with pytest.raises(server.Problem, match=message):
        server.ask("https://x.example", "key", "/sync/hello")


KEY = "a-key"
NEW = {"key": auth.hash_token(KEY), "name": "Laptop"}


def hello(key=KEY):
    return browser().get("/sync/hello", headers={"authorization": f"Bearer {key}"}).status_code


def test_when_a_key_stops_working(ann, ben):
    assert hello() == 401
    ben.post("/computers", data=NEW)
    assert hello() == 200 and hello("another") == hello("") == hello(NEW["key"]) == 401
    assert ben.get("/sync/hello").status_code == 401   # being signed in isn't enough
    ann.post("/users/2/active", data={"active": "0"})
    ann.post("/users/2/active", data={"active": "1"})
    assert hello() == 401

    ben = sign_in("ben")
    ben.post("/computers", data=NEW)
    ann.post("/users/2/password", data={"password": PASSWORD})
    assert hello() == 401

    ben = sign_in("ben")
    ben.post("/computers", data=NEW)
    assert "disconnects your computers" in ben.get("/account").text
    ben.post("/account", data={"current": PASSWORD, "new": PASSWORD + "2", "again": PASSWORD + "2"})
    assert hello() == 401 and "disconnects your computers" not in ben.get("/account").text


def test_children_cannot_connect_computers(ben):
    ben.post("/computers", data=NEW)
    connection = sqlite3.connect(config.DB_FILE)
    connection.execute("UPDATE users SET role = 'child' WHERE id = 2")
    connection.commit()
    assert hello() == 401 and ben.get("/computers/new", params=NEW).status_code == ben.post("/computers", data=NEW).status_code == 403


@pytest.mark.parametrize("bad", [{"key": "x", "name": "PC"}, {"key": NEW["key"].upper() + "0", "name": "PC"}, {"key": NEW["key"], "name": "  "}, {}])
def test_incomplete_links(ben, bad):
    assert ben.get("/computers/new", params=bad).status_code == ben.post("/computers", data=bad).status_code == 400
    assert rows("SELECT * FROM computers") == []


def test_signing_in_first_keeps_the_link():
    reply = browser().get("/computers/new", params=NEW)
    assert reply.status_code == 303 and NEW["key"] in reply.headers["location"] and browser().post("/computers", data=NEW).headers["location"] == "/login"


def test_backups_do_not_bring_back_computers(ann):
    ann.post("/computers", data=NEW)
    manage.restore(manage.backup(keep=14))
    assert hello() == 401


def test_each_side_only_has_its_own_pages(ann, monkeypatch):
    assert ann.get("/server").status_code == ann.post("/server", data={"address": "http://10.0.0.1", "name": "x"}).status_code == 404
    assert "Connect to a server" not in ann.get("/account").text
    monkeypatch.setattr(config, "DESKTOP", True)
    assert "Connect to a server" in ann.get("/account").text
    assert ann.get("/computers/new", params=NEW).status_code == ann.post("/computers", data=NEW).status_code == hello() == 404
