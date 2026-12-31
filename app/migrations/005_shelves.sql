-- A manual shelf holds the items someone chose, in their order. A smart one is a saved filter that fills itself.
CREATE TABLE shelves (
    id            INTEGER PRIMARY KEY,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('manual', 'smart')),
    query         TEXT NOT NULL DEFAULT ''       -- smart only: the filter and sort, as in the page address
);
CREATE INDEX shelves_collection ON shelves(collection_id);

CREATE TABLE shelf_items (
    shelf_id INTEGER NOT NULL REFERENCES shelves(id) ON DELETE CASCADE,
    item_id  INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    PRIMARY KEY (shelf_id, item_id)
);
CREATE INDEX shelf_items_item ON shelf_items(item_id);
