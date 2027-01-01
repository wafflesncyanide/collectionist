"""The desktop app's side: the server it's connected to. Only this file talks to it."""
import http.client
import json
import secrets
import ssl
import sys
import urllib.error
import urllib.request
from urllib.parse import urlencode, urlsplit

from app import auth, config, vault
from app.computers import SYNC, code


MOST_BYTES = 200_000_000   # of one answer. 20,000 books come to about 10 million


class Problem(Exception):
    """Something to tell the person, in plain words."""


class NotApproved(Problem):
    pass


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):   # so the key can never be sent to another site
        return None


_opener = urllib.request.build_opener(_NoRedirects)


def tidy_address(text):
    """Turns what someone typed or pasted into just https://name:port."""
    text = text.strip()
    try:
        parts = urlsplit(text if "://" in text else f"https://{text}")
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        parts = None
    if not parts or parts.scheme not in ("http", "https") or not parts.hostname or parts.username or not parts.netloc.isascii() or " " in parts.netloc:
        raise Problem("That doesn't look like a web address. Copy it from your browser while Collectionist is open.")
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}{port}"


class Changed(Problem):
    """Something changed on the server in the meantime, so what we worked out no longer holds."""


def _request(address, key, path, method="GET", data=None, seconds=10):
    """Returns (status, what came back)."""
    request = urllib.request.Request(address + path, method=method, data=data, headers={
        "Content-Type": "application/octet-stream",
        "Authorization": f"Bearer {key}", "Origin": address, "User-Agent": config.USER_AGENT})
    try:
        with _opener.open(request, timeout=seconds) as reply:
            status, body = 200, reply.read(MOST_BYTES)
    except urllib.error.HTTPError as error:
        status, body = error.code, error.read(1_000_000)
        if 300 <= status < 400:
            raise Problem("That address sends visitors somewhere else. Use the one your browser shows once Collectionist is open.") from None
    except (OSError, ValueError, http.client.HTTPException) as error:   # covers time-outs and every kind of network trouble
        if isinstance(getattr(error, "reason", error), ssl.SSLCertVerificationError):
            raise Problem("The server's security certificate isn't one this computer trusts.") from error
        mac = " Also check that your Mac lets Collectionist use your network: System Settings, Privacy & Security, Local Network." if sys.platform == "darwin" else ""
        raise Problem("The server can't be reached. Check the address, and that you're on the right network." + mac) from error
    if status >= 500:
        raise Problem("The server isn't working properly right now. Try again in a minute.")
    return status, body


def ask(address, key, path, method="GET", send=None, photo=None, seconds=10):
    """Sends one request, with a photo or something to put in JSON, and returns the answer. Raises Problem if it didn't work."""
    status, body = _request(address, key, path, method, photo if send is None else json.dumps(send).encode(), seconds)
    try:
        answer = json.loads(body)
        if answer["app"] != "collectionist":
            raise ValueError
        theirs = int(answer["sync"])
    except (ValueError, KeyError, TypeError):
        raise Problem("There's no Collectionist server that can sync at that address. It may need updating.") from None
    if theirs != SYNC:
        raise Problem(f"Update {'this app' if theirs > SYNC else 'the server'} first. The two versions can't sync with each other.")
    if status == 401:
        raise NotApproved("The server hasn't approved this computer.")
    if status == 409:
        raise Changed("Something changed on the server.")
    if status in (400, 413):
        raise Problem(f"The server didn't accept it. {str(answer.get('problem', ''))[:300]}")
    if status != 200:
        raise Problem("The server couldn't do that. Try again in a minute.")
    return answer


def current(db):
    return db.execute("SELECT * FROM server").fetchone()


def _key(saved):
    key = vault.unlock(saved["key"])
    if not key:
        raise Problem("This computer's saved key can't be read any more. Disconnect, then connect again.")
    return key


def start(db, address, name):
    """Checks that a server is there, and saves a new key for it. The key does nothing until it's approved."""
    key = secrets.token_urlsafe(32)
    try:
        ask(address, key, "/sync/hello")
    except NotApproved:   # as it should be
        pass
    db.execute("INSERT OR REPLACE INTO server (id, address, key, name) VALUES (1, ?, ?, ?)", (address, vault.lock(key), name))


def approval(saved):
    """Returns (the page on the server to open, the code it should show)."""
    key_hash = auth.hash_token(_key(saved))
    return f"{saved['address']}/computers/new?" + urlencode({"name": saved["name"], "key": key_hash}), code(key_hash)


def check(db):
    """Asks the server whether this computer is approved, and remembers the answer."""
    saved = current(db)
    try:
        answer = ask(saved["address"], _key(saved), "/sync/hello")
    except NotApproved:
        db.execute("UPDATE server SET connected_at = NULL")
        return False
    db.execute("UPDATE server SET person = ?, connected_at = coalesce(connected_at, CURRENT_TIMESTAMP)", (str(answer["person"])[:80],))
    return True


def changes(saved):
    """What changed on the server since the last sync, or everything if it has a new history."""
    answer = ask(saved["address"], _key(saved), "/sync/changes?" + urlencode({"since": saved["number"], "history": saved["history"] or ""}), seconds=120)
    things, deleted = answer.get("things"), answer.get("deleted")
    if not (isinstance(things, dict) and isinstance(deleted, list) and type(answer.get("number")) is int and isinstance(answer.get("history"), str)):
        raise Problem("The server's answer didn't make sense. Nothing was changed.")
    return answer


def send(saved, history, number, things):
    """Returns the server's new number, or None if something changed there since the number given."""
    try:
        return int(ask(saved["address"], _key(saved), "/sync/changes", "POST", {"history": history, "number": number, "things": things}, seconds=300)["number"])
    except Changed:
        return None


def missing_photos(saved, names):
    """Which of these photos the server doesn't have yet."""
    return list(ask(saved["address"], _key(saved), "/sync/photos/missing", "POST", {"names": names}, seconds=60)["missing"])


def send_photo(saved, name, data):
    ask(saved["address"], _key(saved), f"/sync/photos/{name}", "PUT", photo=data, seconds=120)


def get_photo(saved, name):
    """A photo's file, or None if the server has lost it."""
    status, body = _request(saved["address"], _key(saved), f"/sync/photos/{name}", seconds=120)
    if status not in (200, 404):
        raise Problem("The server couldn't send a photo. Try again in a minute.")
    return body if status == 200 else None


def disconnect(db):
    """Forgets the server. Returns whether the server was told too. Nothing in any collection changes."""
    saved = current(db)
    db.execute("DELETE FROM server")
    db.execute("DELETE FROM agreed")
    try:
        if saved:
            ask(saved["address"], _key(saved), "/sync/goodbye", "POST")
    except NotApproved:
        pass
    except Problem:
        return False
    return True
