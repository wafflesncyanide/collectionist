-- Records move from the plain grid to the new record crate. Any other look someone has chosen is left alone.
UPDATE collections SET look = 'crate'
 WHERE look = 'grid' AND cover_shape = 'square' AND (lookup = 'discogs' OR pick_event = 'played');
