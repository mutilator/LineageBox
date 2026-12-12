-- What a place put on the map by hand is called, when it was found by its name ("Cooperstown, New York"): the list of
-- towns that comes with LineageBox has none under 5,000 people, and named such a spot after a bigger town nearby. ''
-- for a spot clicked on the map, which its nearest town names as before (places.py).
ALTER TABLE image_place ADD COLUMN name TEXT NOT NULL DEFAULT '';
ALTER TABLE folder_place ADD COLUMN name TEXT NOT NULL DEFAULT '';
