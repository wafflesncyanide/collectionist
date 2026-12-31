-- Each numbered file runs once, in order. Never edit one that has been deployed:
-- add a new file instead.

CREATE TABLE users (
    id            INTEGER PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name  TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('admin', 'member', 'child')),
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Only a hash of the cookie is kept, so a copied database can't be used to sign in.
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);

CREATE TABLE collections (
    id          INTEGER PRIMARY KEY,
    owner_id    INTEGER NOT NULL REFERENCES users(id),
    name        TEXT NOT NULL,
    title_label TEXT NOT NULL DEFAULT 'Title',   -- "Album" for records, "Player" for cards
    cover_shape TEXT NOT NULL DEFAULT 'portrait' CHECK (cover_shape IN ('portrait', 'square', 'wide')),
    pick_event  TEXT NOT NULL DEFAULT 'picked' CHECK (pick_event IN ('picked', 'started', 'played', 'inked')),
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX collections_owner ON collections(owner_id);

-- "role" tells the app what a field is for, so labels can be renamed freely:
--   subtitle: shown under the title    status: changed by "Go with this"    color: draws a swatch
CREATE TABLE fields (
    id            INTEGER PRIMARY KEY,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    label         TEXT NOT NULL,
    type          TEXT NOT NULL CHECK (type IN ('text', 'number', 'date', 'dropdown', 'rating', 'checkbox', 'color', 'link')),
    options       TEXT NOT NULL DEFAULT '[]',    -- dropdown choices, as a JSON list
    position      INTEGER NOT NULL,
    required      INTEGER NOT NULL DEFAULT 0,
    hidden        INTEGER NOT NULL DEFAULT 0,
    role          TEXT CHECK (role IN ('subtitle', 'status', 'color')),
    pick_value    TEXT,                          -- status only: the choice "Go with this" sets
    UNIQUE (collection_id, role)
);

-- "custom" holds the collection's own fields as JSON, keyed by field ID: {"12": "Sci-fi"}
CREATE TABLE items (
    id            INTEGER PRIMARY KEY,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    title         TEXT NOT NULL,
    notes         TEXT NOT NULL DEFAULT '',
    price_cents   INTEGER,
    acquired      TEXT,
    quantity      INTEGER NOT NULL DEFAULT 1,
    custom        TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(custom)),
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX items_collection ON items(collection_id);

-- Files live in the images folder as <name>.jpg and <name>_small.jpg.
CREATE TABLE images (
    id       INTEGER PRIMARY KEY,
    item_id  INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    name     TEXT NOT NULL UNIQUE,
    kind     TEXT NOT NULL DEFAULT 'photo' CHECK (kind IN ('cover', 'front', 'back', 'photo')),
    position INTEGER NOT NULL
);
CREATE INDEX images_item ON images(item_id, position);

CREATE TABLE tags (
    id       INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name     TEXT NOT NULL COLLATE NOCASE,
    UNIQUE (owner_id, name)
);
CREATE TABLE item_tags (
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    tag_id  INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (item_id, tag_id)
);

CREATE TABLE activity (
    id            INTEGER PRIMARY KEY,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id),
    event         TEXT NOT NULL CHECK (event IN ('picked', 'started', 'finished', 'played', 'inked')),
    before_status TEXT,                          -- lets "Undo" put the old status back
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX activity_item ON activity(item_id, id);
