import os
import re
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="collections-test-")   # never the real data

import pytest
from fastapi.testclient import TestClient

from app import auth, config, db
from app.main import app
from app.routes.users import create

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    """Every test starts with an empty data folder and two people."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "collections.db")
    monkeypatch.setattr(config, "IMAGE_DIR", tmp_path / "images")
    monkeypatch.setattr(config, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(config, "SET_ON_SERVER", set())
    for name, value in (("DISCOGS_TOKEN", ""), ("TOKEN_KEY", ""), ("BACKUP_HOUR", None), ("BACKUP_KEEP", 14)):   # the app changes these as it runs
        monkeypatch.setattr(config, name, value)
    auth._failures.clear()
    db.migrate()
    connection = db.connect()
    assert create(connection, "ann", "Ann", PASSWORD, "admin") is None
    assert create(connection, "ben", "Ben", PASSWORD, "member") is None
    connection.commit()
    connection.close()


def browser():
    return TestClient(app, base_url="https://test", headers={"origin": "https://test"}, follow_redirects=False)


def sign_in(username):
    client = browser()
    assert client.post("/login", data={"username": username, "password": PASSWORD}).status_code == 303
    return client


@pytest.fixture
def ann():
    return sign_in("ann")


@pytest.fixture
def ben():
    return sign_in("ben")


def rows(sql, *values):
    connection = db.connect()
    found = [dict(r) for r in connection.execute(sql, values)]
    connection.close()
    return found


def new_collection(client, starter="1-books"):
    """Returns the collection's ID and its fields as {label: input name}."""
    reply = client.post("/collections", data={"starter": starter})
    collection = int(reply.headers["location"].split("/")[-1])
    return collection, {r["label"]: f"f{r['id']}" for r in rows("SELECT * FROM fields WHERE collection_id = ?", collection)}


def add(client, collection, **data):
    reply = client.post(f"/collections/{collection}/items", data=data)
    assert reply.status_code == 303, reply.text
    return int(reply.headers["location"].split("/")[-1])


def titles(client, collection, query=""):
    page = client.get(f"/collections/{collection}?view=covers&{query}")
    assert page.status_code == 200
    return re.findall(r'<span class="cap"><b>(.*?)</b>', page.text)


def pytest_terminal_summary(terminalreporter):
    """On GitHub, shows what failed on the run's own page. The full log is only for people who are signed in."""
    failed = [*terminalreporter.stats.get("failed", []), *terminalreporter.stats.get("error", [])]
    if os.environ.get("GITHUB_ACTIONS") and failed:
        lines = [f"{r.nodeid}\n{str(r.longrepr)[-500:]}" for r in failed]
        for start in range(0, min(len(lines), 40), 5):   # it shows ten of these at most
            text = "\n\n".join(lines[start:start + 5]).replace("%", "%25").replace("\r", "").replace("\n", "%0A")
            terminalreporter.write_line(f"::error title={len(failed)} failed ({start + 1} on)::{text}")
