-- Music behind slideshows (music.py): the family's own tracks, uploaded on the Slideshow music page and kept in the
-- data folder's music/ by their SHA-256. account_id: who added one, who hears it in their slideshows; NULL: added
-- without family accounts, the house's (everyone's). everyone: an admin's, for everyone's slideshows. LineageBox's
-- own tracks are files in the web app's static/audio/slideshow, not rows here.
CREATE TABLE music (
  id         INTEGER PRIMARY KEY,
  account_id INTEGER REFERENCES account(id) ON DELETE CASCADE,
  everyone   INTEGER NOT NULL DEFAULT 0,
  name       TEXT NOT NULL,
  file       TEXT NOT NULL,      -- in data/music: <sha256><extension>
  sha256     TEXT NOT NULL,
  bytes      INTEGER NOT NULL,
  seconds    REAL,               -- as ffprobe measured it; NULL without ffmpeg
  added_at   TEXT NOT NULL
);
CREATE INDEX music_account ON music(account_id);
-- Whether LineageBox's own tracks play too, for each account (NULL: the house); none: they do.
CREATE TABLE music_choice (
  account_id INTEGER REFERENCES account(id) ON DELETE CASCADE,
  built_in   INTEGER NOT NULL
);
CREATE UNIQUE INDEX music_choice_whose ON music_choice(coalesce(account_id, 0));
-- A slideshow saved as a video: the tracks looped under it (music.files_of keys, in the order they play), or NULL
-- for none.
ALTER TABLE slideshow_video ADD COLUMN music TEXT;
