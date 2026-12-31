-- Where a collection looks things up, and which fact fills in each field.
ALTER TABLE collections ADD COLUMN lookup TEXT CHECK (lookup IN ('discogs'));
ALTER TABLE fields ADD COLUMN lookup_key TEXT;
-- The Discogs release an item came from. The facts themselves are saved in the item.
ALTER TABLE items ADD COLUMN source_id TEXT;
-- Where a picture came from, if it isn't your own photo. Decide what sharing (step 4) does with these.
ALTER TABLE images ADD COLUMN source TEXT;

-- Turn it on for record collections made before this existed.
UPDATE collections SET lookup = 'discogs'
 WHERE title_label = 'Album' AND id IN (SELECT collection_id FROM fields WHERE label = 'Artist');
UPDATE fields SET lookup_key = CASE label
    WHEN 'Artist' THEN 'artist' WHEN 'Genre' THEN 'genre' WHEN 'Label' THEN 'label'
    WHEN 'Pressing year' THEN 'year' WHEN 'Catalog number' THEN 'catno' WHEN 'Speed' THEN 'speed' END
 WHERE collection_id IN (SELECT id FROM collections WHERE lookup = 'discogs');
