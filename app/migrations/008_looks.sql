-- How a collection is laid out: one of LOOKS in app/routes/collections.py. Nothing changes for most collections.
ALTER TABLE collections ADD COLUMN look TEXT NOT NULL DEFAULT 'grid';
UPDATE collections SET look = 'shelf' WHERE cover_shape = 'portrait';
UPDATE collections SET look = 'binder'
 WHERE id IN (SELECT collection_id FROM fields WHERE label = 'Card number')
   AND id IN (SELECT collection_id FROM fields WHERE label = 'Parallel');
UPDATE collections SET look = 'tray' WHERE holds = 'pens';

-- Pens get a color, for drawing them. A color field someone already added is used if there is one.
UPDATE fields SET role = 'color' WHERE id IN (
    SELECT min(fields.id) FROM fields JOIN collections ON collections.id = collection_id
     WHERE holds = 'pens' AND type = 'color' AND role IS NULL AND NOT hidden
       AND collection_id NOT IN (SELECT collection_id FROM fields WHERE role = 'color') GROUP BY collection_id);
INSERT INTO fields (collection_id, label, type, position, role)
    SELECT id, CASE WHEN EXISTS (SELECT 1 FROM fields WHERE collection_id = collections.id AND label = 'Color' COLLATE NOCASE)
                    THEN 'Pen color' ELSE 'Color' END, 'color',
           (SELECT coalesce(max(position), 0) + 1 FROM fields WHERE collection_id = collections.id), 'color'
      FROM collections WHERE holds = 'pens' AND id NOT IN (SELECT collection_id FROM fields WHERE role = 'color');
