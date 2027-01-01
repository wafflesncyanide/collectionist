-- On a server: the computers each person has connected. Only a hash of the key is kept, as with sessions.
CREATE TABLE computers (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    key_hash   TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen  TEXT
);
CREATE INDEX computers_user ON computers(user_id);

-- In the desktop app: the one server it's connected to, if any. The key is encrypted (see app/vault.py).
CREATE TABLE server (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    address      TEXT NOT NULL,
    key          TEXT NOT NULL,
    name         TEXT NOT NULL,                  -- what this computer is called there
    person       TEXT,                           -- whose account it is there
    connected_at TEXT                            -- blank until someone approves it
);
