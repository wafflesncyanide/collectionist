-- Groundwork for the desktop app: a permanent ID for everything that syncs, the order things changed in, and what was deleted.
-- The triggers below keep this up to date by themselves, so the rest of the app doesn't need to know about it.

-- One row. "number" goes up with every change. SQLite lets one change through at a time, so whoever has seen a number has seen every
-- lower one too. "history" changes when a backup is restored, because the numbers then start again from an older point.
CREATE TABLE sync (
    id      INTEGER PRIMARY KEY CHECK (id = 1),
    history TEXT NOT NULL,
    number  INTEGER NOT NULL
);
INSERT INTO sync VALUES (1, lower(hex(randomblob(16))), 1);

CREATE TABLE synced (
    uid            TEXT PRIMARY KEY,              -- can't clash with one made on another computer
    kind           TEXT NOT NULL,                 -- collection, field, item, shelf, image, link, activity or checklist
    row_id         INTEGER,                       -- its ID in this database only. Blank once it's deleted
    owner_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    collection_uid TEXT,                          -- blank for checklists, which don't belong to a collection
    changed        INTEGER NOT NULL,              -- the number from "sync" when it last changed
    UNIQUE (kind, row_id)
);
CREATE INDEX synced_changed ON synced(owner_id, changed);

-- Everything that's already here.
INSERT INTO synced SELECT lower(hex(randomblob(16))), 'collection', id, owner_id, NULL, 1 FROM collections;
UPDATE synced SET collection_uid = uid;
INSERT INTO synced SELECT lower(hex(randomblob(16))), 'field', t.id, parent.owner_id, parent.collection_uid, 1
    FROM fields AS t JOIN synced AS parent ON parent.kind = 'collection' AND parent.row_id = t.collection_id;
INSERT INTO synced SELECT lower(hex(randomblob(16))), 'item', t.id, parent.owner_id, parent.collection_uid, 1
    FROM items AS t JOIN synced AS parent ON parent.kind = 'collection' AND parent.row_id = t.collection_id;
INSERT INTO synced SELECT lower(hex(randomblob(16))), 'shelf', t.id, parent.owner_id, parent.collection_uid, 1
    FROM shelves AS t JOIN synced AS parent ON parent.kind = 'collection' AND parent.row_id = t.collection_id;
INSERT INTO synced SELECT lower(hex(randomblob(16))), 'image', t.id, parent.owner_id, parent.collection_uid, 1
    FROM images AS t JOIN synced AS parent ON parent.kind = 'item' AND parent.row_id = t.item_id;
INSERT INTO synced SELECT t.uid, 'link', t.id, parent.owner_id, parent.collection_uid, 1
    FROM item_links AS t JOIN synced AS parent ON parent.kind = 'item' AND parent.row_id = t.item_id;
INSERT INTO synced SELECT lower(hex(randomblob(16))), 'activity', t.id, parent.owner_id, parent.collection_uid, 1
    FROM activity AS t JOIN synced AS parent ON parent.kind = 'item' AND parent.row_id = t.item_id;
INSERT INTO synced SELECT lower(hex(randomblob(16))), 'checklist', id, owner_id, NULL, 1 FROM checklists WHERE owner_id IS NOT NULL;

-- From here on: added, changed and deleted, for each kind.
CREATE TRIGGER collections_added AFTER INSERT ON collections BEGIN
    UPDATE sync SET number = number + 1;
    INSERT INTO synced VALUES (lower(hex(randomblob(16))), 'collection', NEW.id, NEW.owner_id, NULL, (SELECT number FROM sync));
    UPDATE synced SET collection_uid = uid WHERE kind = 'collection' AND row_id = NEW.id;
END;
CREATE TRIGGER collections_changed AFTER UPDATE ON collections BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'collection' AND row_id = NEW.id;
END;
CREATE TRIGGER collections_deleted AFTER DELETE ON collections BEGIN
    UPDATE sync SET number = number + 1;
    -- Everything in it went too, so this one record is enough.
    DELETE FROM synced WHERE kind != 'collection' AND collection_uid = (SELECT uid FROM synced WHERE kind = 'collection' AND row_id = OLD.id);
    UPDATE synced SET changed = (SELECT number FROM sync), row_id = NULL WHERE kind = 'collection' AND row_id = OLD.id;
END;

CREATE TRIGGER fields_added AFTER INSERT ON fields BEGIN
    UPDATE sync SET number = number + 1;
    INSERT INTO synced SELECT lower(hex(randomblob(16))), 'field', NEW.id, owner_id, collection_uid, (SELECT number FROM sync)
        FROM synced WHERE kind = 'collection' AND row_id = NEW.collection_id;
END;
CREATE TRIGGER fields_changed AFTER UPDATE ON fields BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'field' AND row_id = NEW.id;
END;
CREATE TRIGGER fields_deleted AFTER DELETE ON fields BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync), row_id = NULL WHERE kind = 'field' AND row_id = OLD.id;
END;

CREATE TRIGGER items_added AFTER INSERT ON items BEGIN
    UPDATE sync SET number = number + 1;
    INSERT INTO synced SELECT lower(hex(randomblob(16))), 'item', NEW.id, owner_id, collection_uid, (SELECT number FROM sync)
        FROM synced WHERE kind = 'collection' AND row_id = NEW.collection_id;
END;
CREATE TRIGGER items_changed AFTER UPDATE ON items BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = NEW.id;
END;
CREATE TRIGGER items_deleted AFTER DELETE ON items BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync), row_id = NULL WHERE kind = 'item' AND row_id = OLD.id;
END;

CREATE TRIGGER shelves_added AFTER INSERT ON shelves BEGIN
    UPDATE sync SET number = number + 1;
    INSERT INTO synced SELECT lower(hex(randomblob(16))), 'shelf', NEW.id, owner_id, collection_uid, (SELECT number FROM sync)
        FROM synced WHERE kind = 'collection' AND row_id = NEW.collection_id;
END;
CREATE TRIGGER shelves_changed AFTER UPDATE ON shelves BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'shelf' AND row_id = NEW.id;
END;
CREATE TRIGGER shelves_deleted AFTER DELETE ON shelves BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync), row_id = NULL WHERE kind = 'shelf' AND row_id = OLD.id;
END;

CREATE TRIGGER images_added AFTER INSERT ON images BEGIN
    UPDATE sync SET number = number + 1;
    INSERT INTO synced SELECT lower(hex(randomblob(16))), 'image', NEW.id, owner_id, collection_uid, (SELECT number FROM sync)
        FROM synced WHERE kind = 'item' AND row_id = NEW.item_id;
END;
CREATE TRIGGER images_changed AFTER UPDATE ON images BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'image' AND row_id = NEW.id;
END;
CREATE TRIGGER images_deleted AFTER DELETE ON images BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync), row_id = NULL WHERE kind = 'image' AND row_id = OLD.id;
END;

CREATE TRIGGER item_links_added AFTER INSERT ON item_links BEGIN
    UPDATE sync SET number = number + 1;
    INSERT INTO synced SELECT NEW.uid, 'link', NEW.id, owner_id, collection_uid, (SELECT number FROM sync)
        FROM synced WHERE kind = 'item' AND row_id = NEW.item_id;
END;
CREATE TRIGGER item_links_changed AFTER UPDATE ON item_links BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'link' AND row_id = NEW.id;
END;
CREATE TRIGGER item_links_deleted AFTER DELETE ON item_links BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync), row_id = NULL WHERE kind = 'link' AND row_id = OLD.id;
END;

CREATE TRIGGER activity_added AFTER INSERT ON activity BEGIN
    UPDATE sync SET number = number + 1;
    INSERT INTO synced SELECT lower(hex(randomblob(16))), 'activity', NEW.id, owner_id, collection_uid, (SELECT number FROM sync)
        FROM synced WHERE kind = 'item' AND row_id = NEW.item_id;
END;
CREATE TRIGGER activity_changed AFTER UPDATE ON activity BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'activity' AND row_id = NEW.id;
END;
CREATE TRIGGER activity_deleted AFTER DELETE ON activity BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync), row_id = NULL WHERE kind = 'activity' AND row_id = OLD.id;
END;

-- the library's are left out, as each copy of the app loads its own
CREATE TRIGGER checklists_added AFTER INSERT ON checklists WHEN NEW.owner_id IS NOT NULL BEGIN
    UPDATE sync SET number = number + 1;
    INSERT INTO synced VALUES (lower(hex(randomblob(16))), 'checklist', NEW.id, NEW.owner_id, NULL, (SELECT number FROM sync));
END;
CREATE TRIGGER checklists_changed AFTER UPDATE ON checklists WHEN NEW.owner_id IS NOT NULL BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'checklist' AND row_id = NEW.id;
END;
CREATE TRIGGER checklists_deleted AFTER DELETE ON checklists WHEN OLD.owner_id IS NOT NULL BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync), row_id = NULL WHERE kind = 'checklist' AND row_id = OLD.id;
END;

-- An item's tags count as part of the item, and a shelf's contents and their order as part of the shelf.
CREATE TRIGGER item_tags_added AFTER INSERT ON item_tags BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = NEW.item_id;
END;
CREATE TRIGGER item_tags_deleted AFTER DELETE ON item_tags BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = OLD.item_id;
END;
CREATE TRIGGER shelf_items_added AFTER INSERT ON shelf_items BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'shelf' AND row_id = NEW.shelf_id;
END;
CREATE TRIGGER shelf_items_changed AFTER UPDATE ON shelf_items BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'shelf' AND row_id = NEW.shelf_id;
END;
CREATE TRIGGER shelf_items_deleted AFTER DELETE ON shelf_items BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'shelf' AND row_id = OLD.shelf_id;
END;
