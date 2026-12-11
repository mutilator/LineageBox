-- Where an album's journey started and ended (journeys.py), put on the map by its maker when the photos don't say:
-- a trip from home and back seldom has photos of the morning it left or the evening it came back, and home was one
-- place in some years and another in others, so each album keeps its own. NULL: the journey starts (or ends) at its
-- first (or last) photos, as it always has. The name is what the family calls it ("Home", "Grandma's"); '' names it
-- by the nearest town.
ALTER TABLE album ADD COLUMN start_lat REAL;
ALTER TABLE album ADD COLUMN start_lon REAL;
ALTER TABLE album ADD COLUMN start_name TEXT NOT NULL DEFAULT '';
ALTER TABLE album ADD COLUMN end_lat REAL;
ALTER TABLE album ADD COLUMN end_lon REAL;
ALTER TABLE album ADD COLUMN end_name TEXT NOT NULL DEFAULT '';
