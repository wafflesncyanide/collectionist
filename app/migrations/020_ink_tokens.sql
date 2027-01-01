-- Each person's own Fountain Pen Companion token, for looking up inks. It's encrypted (see app/vault.py).
CREATE TABLE ink_tokens (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    token   TEXT NOT NULL
);
