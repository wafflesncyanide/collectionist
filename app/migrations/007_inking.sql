-- What a collection holds, if the app does something special with it: NULL, 'pens' or 'inks'.
ALTER TABLE collections ADD COLUMN holds TEXT;
UPDATE collections SET holds = 'inks' WHERE pick_event = 'inked'
   AND id IN (SELECT collection_id FROM fields WHERE role = 'color');
UPDATE collections SET holds = 'pens' WHERE holds IS NULL
   AND id IN (SELECT collection_id FROM fields WHERE label = 'Nib size')
   AND id IN (SELECT collection_id FROM fields WHERE label = 'Filling system');

-- Fields get one more role, "amount": how much is left, where 0 means used up.
-- The old table only allowed three, and SQLite can't change that, so this copies it into a new one.
CREATE TABLE new_fields (
    id            INTEGER PRIMARY KEY,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    label         TEXT NOT NULL,
    type          TEXT NOT NULL CHECK (type IN ('text', 'number', 'date', 'dropdown', 'rating', 'checkbox', 'color', 'link')),
    options       TEXT NOT NULL DEFAULT '[]',
    position      INTEGER NOT NULL,
    required      INTEGER NOT NULL DEFAULT 0,
    hidden        INTEGER NOT NULL DEFAULT 0,
    role          TEXT,                          -- one of ROLE_TYPES in app/fields.py
    pick_value    TEXT,
    lookup_key    TEXT,
    UNIQUE (collection_id, role)
);
INSERT INTO new_fields (id, collection_id, label, type, options, position, required, hidden, role, pick_value, lookup_key)
    SELECT id, collection_id, label, type, options, position, required, hidden, role, pick_value, lookup_key FROM fields;
DROP TABLE fields;
ALTER TABLE new_fields RENAME TO fields;
UPDATE fields SET role = 'amount' WHERE id IN (
    SELECT min(fields.id) FROM fields JOIN collections ON collections.id = collection_id
     WHERE holds = 'inks' AND label = 'Percent left' AND type = 'number' AND role IS NULL GROUP BY collection_id);

-- Two items that belong together for a while. For now, the ink (other_id) in a pen (item_id).
CREATE TABLE item_links (
    id       INTEGER PRIMARY KEY,
    uid      TEXT NOT NULL UNIQUE,               -- a permanent ID that can't clash with another computer's, for syncing later
    type     TEXT NOT NULL CHECK (type IN ('inked')),
    item_id  INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    other_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    started  TEXT NOT NULL,
    ended    TEXT                                -- blank while it's still going
);
CREATE UNIQUE INDEX item_links_now ON item_links(type, item_id) WHERE ended IS NULL;   -- one ink at a time
CREATE INDEX item_links_item ON item_links(item_id);
CREATE INDEX item_links_other ON item_links(other_id);
