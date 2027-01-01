-- An item's history, photos and inks count as part of the item, as its tags already do.
CREATE TRIGGER activity_item_added AFTER INSERT ON activity BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = NEW.item_id;
END;
CREATE TRIGGER activity_item_deleted AFTER DELETE ON activity BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = OLD.item_id;
END;
CREATE TRIGGER images_item_added AFTER INSERT ON images BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = NEW.item_id;
END;
CREATE TRIGGER images_item_changed AFTER UPDATE ON images BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = NEW.item_id;
END;
CREATE TRIGGER images_item_deleted AFTER DELETE ON images BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = OLD.item_id;
END;
CREATE TRIGGER item_links_item_added AFTER INSERT ON item_links BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = NEW.item_id;
END;
CREATE TRIGGER item_links_item_changed AFTER UPDATE ON item_links BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = NEW.item_id;
END;
CREATE TRIGGER item_links_item_deleted AFTER DELETE ON item_links BEGIN
    UPDATE sync SET number = number + 1;
    UPDATE synced SET changed = (SELECT number FROM sync) WHERE kind = 'item' AND row_id = OLD.item_id;
END;

-- In the desktop app: how far it has read the server's changes, and how the last sync went.
ALTER TABLE server ADD COLUMN history TEXT;
ALTER TABLE server ADD COLUMN number INTEGER NOT NULL DEFAULT 0;
ALTER TABLE server ADD COLUMN synced_at TEXT;
ALTER TABLE server ADD COLUMN waiting TEXT NOT NULL DEFAULT '[]';   -- what was changed differently in both places, as a JSON list

-- In the desktop app: for each thing, what both sides last agreed on, and what the server has now. Blank means it isn't there.
-- The two only differ while something waits for a decision.
CREATE TABLE agreed (
    uid    TEXT PRIMARY KEY,
    base   TEXT,
    theirs TEXT
);
