-- The adults who look after each child account.
CREATE TABLE guardians (
    child_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    adult_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (child_id, adult_id)
);
CREATE INDEX guardians_adult ON guardians(adult_id);

-- People an adult has ticked as Family, so that adult's children can share with them.
CREATE TABLE family (
    adult_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (adult_id, person_id)
);
CREATE INDEX family_person ON family(person_id);

ALTER TABLE invites ADD COLUMN kind TEXT NOT NULL DEFAULT 'connect';   -- or 'child', to make a child account

-- Turned off by an admin, so a child's adult can't turn it back on.
ALTER TABLE users ADD COLUMN locked INTEGER NOT NULL DEFAULT 0;
UPDATE users SET locked = 1 WHERE NOT active;
