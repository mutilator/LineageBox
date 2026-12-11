-- The kind of album it is, in its maker's words ("Vacations", "Holidays", "School"): the Albums page shows one kind at
-- a time when asked. One for each album, or none (''), as its maker or an admin sets it under Rename.
ALTER TABLE album ADD COLUMN category TEXT NOT NULL DEFAULT '';
