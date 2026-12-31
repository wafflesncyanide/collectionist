-- Things on a collection's wishlist are ordinary items that aren't owned yet.
ALTER TABLE items ADD COLUMN wanted INTEGER NOT NULL DEFAULT 0;

-- Who is buying something on someone else's wishlist. Never shown to the collection's owner.
CREATE TABLE gifts (
    item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE
);

-- Sharing gets one more choice, "wishlist". SQLite can't change the old rule, so this copies the table into a new one.
CREATE TABLE new_shares (
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    permission    TEXT NOT NULL,                 -- one of LEVELS in app/permissions.py, except "owner"
    PRIMARY KEY (collection_id, user_id)
);
INSERT INTO new_shares (collection_id, user_id, permission) SELECT collection_id, user_id, permission FROM shares;
DROP TABLE shares;
ALTER TABLE new_shares RENAME TO shares;
CREATE INDEX shares_user ON shares(user_id);
