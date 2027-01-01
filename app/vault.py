"""Encrypts people's own tokens before they're saved.

The key comes from the server's TOKEN_KEY setting, or from a file the app makes beside the database. It's never
in the database or a backup, so a copy of either doesn't give the tokens away. If the key changes, people enter theirs again.
"""
import base64
import hashlib
import os
import secrets

from cryptography.fernet import Fernet, InvalidToken

from app import config

SHORTEST_KEY = 32


def prepare():
    """Run when the app starts. Makes a key the first time, if the server hasn't set one."""
    if config.TOKEN_KEY:
        return
    file = config.DATA_DIR / "token.key"
    if not file.exists():
        unfinished = config.DATA_DIR / "token.key.new"
        unfinished.unlink(missing_ok=True)
        with open(unfinished, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as new:   # nobody else can read it
            new.write(secrets.token_urlsafe(48))
        unfinished.replace(file)
    config.TOKEN_KEY = file.read_text("utf-8").strip()


def ready():
    return len(config.TOKEN_KEY) >= SHORTEST_KEY


def _box():
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(config.TOKEN_KEY.encode()).digest()))


def lock(secret):
    return _box().encrypt(secret.encode()).decode()


def unlock(locked):
    """Returns the secret, or None if it was saved with a different key."""
    try:
        return _box().decrypt(locked.encode()).decode()
    except InvalidToken:
        return None
