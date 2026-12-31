-- Who can share with whom. Each connection is two rows, one for each person's list.
CREATE TABLE connections (
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    other_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, other_id)
);
-- Everyone who already shares something stays able to.
INSERT INTO connections (user_id, other_id)
    SELECT owner_id, user_id FROM shares JOIN collections ON collections.id = collection_id
    UNION SELECT user_id, owner_id FROM shares JOIN collections ON collections.id = collection_id;

-- Links that haven't been used yet. Only a hash is kept, as with sessions, so a copied database can't be used to join.
CREATE TABLE invites (
    id         INTEGER PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
