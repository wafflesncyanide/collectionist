-- One row for each CSV file. The file's text is kept only until it has been imported or replaced.
CREATE TABLE imports (
    id            INTEGER PRIMARY KEY,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    file_name     TEXT NOT NULL,
    content       TEXT NOT NULL,
    finished_at   TEXT
);
CREATE INDEX imports_collection ON imports(collection_id);

-- Which import an item came from, so an import can be undone.
ALTER TABLE items ADD COLUMN import_id INTEGER REFERENCES imports(id) ON DELETE SET NULL;
CREATE INDEX items_import ON items(import_id);
