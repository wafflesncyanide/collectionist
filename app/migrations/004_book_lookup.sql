-- Collections can now look things up in more than one place. The old column only allowed 'discogs'.
ALTER TABLE collections RENAME COLUMN lookup TO old_lookup;
ALTER TABLE collections ADD COLUMN lookup TEXT;   -- NULL, 'discogs' or 'openlibrary'
UPDATE collections SET lookup = old_lookup;
ALTER TABLE collections DROP COLUMN old_lookup;

-- Turn it on for book collections made before this existed.
UPDATE collections SET lookup = 'openlibrary'
 WHERE lookup IS NULL AND id IN (SELECT collection_id FROM fields WHERE label = 'Author')
   AND id IN (SELECT collection_id FROM fields WHERE label = 'ISBN');
UPDATE fields SET lookup_key = CASE label
    WHEN 'Author' THEN 'author' WHEN 'Series' THEN 'series' WHEN 'Genre' THEN 'genre'
    WHEN 'Format' THEN 'format' WHEN 'ISBN' THEN 'isbn' END
 WHERE lookup_key IS NULL AND collection_id IN (SELECT id FROM collections WHERE lookup = 'openlibrary');
