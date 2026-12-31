-- Each person's own Discogs sign-in, for their want list. The token is encrypted (see app/vault.py).
CREATE TABLE discogs_accounts (
    user_id  INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    username TEXT NOT NULL,
    token    TEXT NOT NULL
);
