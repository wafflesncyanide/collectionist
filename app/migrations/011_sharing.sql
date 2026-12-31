-- Who else may use a collection. The owner isn't listed here. "edit" includes "view".
CREATE TABLE shares (
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    permission    TEXT NOT NULL CHECK (permission IN ('view', 'edit')),
    PRIMARY KEY (collection_id, user_id)
);
CREATE INDEX shares_user ON shares(user_id);

-- A Discogs username the owner typed in, to give people a link to their want list there.
ALTER TABLE collections ADD COLUMN wants_name TEXT;
