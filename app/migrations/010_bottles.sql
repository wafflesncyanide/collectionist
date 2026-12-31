-- Inks move from the plain grid to bottles on a shelf. Any other look someone has chosen is left alone.
UPDATE collections SET look = 'bottles' WHERE look = 'grid' AND holds = 'inks';
