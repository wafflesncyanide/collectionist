-- The cards in a set: pasted in by someone, or loaded by app/library.py. See app/checklists.py for who can use one.
CREATE TABLE checklists (
    id         INTEGER PRIMARY KEY,
    owner_id   INTEGER REFERENCES users(id) ON DELETE CASCADE,   -- blank for the library's
    name       TEXT NOT NULL,                     -- goes in a card's "Brand and set" field
    year       INTEGER,
    state      TEXT NOT NULL DEFAULT 'private',   -- or 'suggested' to admins, or 'everyone' once one approves it
    revision   INTEGER NOT NULL DEFAULT 1,        -- goes up with each change, so an admin approves what they read
    size       INTEGER NOT NULL DEFAULT 0,        -- how many cards
    game       TEXT,                              -- library only: one of GAMES in app/library.py
    source_id  TEXT,                              -- library only: what the source calls it
    part       INTEGER NOT NULL DEFAULT 0,        -- library only: 1 for special cards that come inside a bigger set
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (game, source_id)
);
CREATE INDEX checklists_owner ON checklists(owner_id);

CREATE TABLE checklist_cards (
    checklist_id INTEGER NOT NULL REFERENCES checklists(id) ON DELETE CASCADE,
    key          TEXT NOT NULL,                   -- the number in its plainest form, for matching
    position     INTEGER NOT NULL,
    number       TEXT NOT NULL,
    player       TEXT NOT NULL,
    team         TEXT NOT NULL DEFAULT '',
    rookie       INTEGER NOT NULL DEFAULT 0,
    rarity       TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (checklist_id, key)
) WITHOUT ROWID;

-- Tells the app which fields describe a card, so their labels can still be renamed.
UPDATE fields SET lookup_key = CASE label WHEN 'Brand and set' THEN 'card_set' WHEN 'Card number' THEN 'card_number' WHEN 'Year' THEN 'card_year'
                                          WHEN 'Team' THEN 'card_team' WHEN 'Parallel' THEN 'card_parallel' WHEN 'Rookie' THEN 'card_rookie' END
 WHERE lookup_key IS NULL AND collection_id IN (SELECT collection_id FROM fields WHERE label = 'Card number')
   AND collection_id IN (SELECT collection_id FROM fields WHERE label = 'Brand and set');
