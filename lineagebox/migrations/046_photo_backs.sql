-- The backs of prints scanned front and back (photo_backs.py; Settings → Folders, Cleanup → Backs of prints). An Epson
-- FastFoto saves each print's front as Name_0001.jpg (as scanned) and Name_0001_a.jpg (touched up), and its back as
-- Name_0001_b.jpg: which back each front has, the date its back gave it, and that date still to go into its file.
CREATE TABLE photo_back (
  front_id   INTEGER PRIMARY KEY REFERENCES image(id) ON DELETE CASCADE,
  back_id    INTEGER NOT NULL REFERENCES image(id) ON DELETE CASCADE,
  found_at   TEXT NOT NULL,
  dated      TEXT,  -- the date its back gave it, as the date box reads it; NULL: none (or it was dated by hand before)
  to_write   TEXT,  -- that date, or the one someone put right, still to write into its file (writeback.py)
  written_at TEXT   -- when a date was last written into its file
);
CREATE INDEX photo_back_back ON photo_back(back_id);

-- What is on each back, looked at once (again for a new model or question): how much of it is bare paper, where the
-- writing is and which way up, and what the AI read there.
CREATE TABLE back_reading (
  image_id    INTEGER PRIMARY KEY REFERENCES image(id) ON DELETE CASCADE,
  model       TEXT,                       -- NULL when no AI was asked: nothing written on it, or not a back
  version     INTEGER NOT NULL,
  read_at     TEXT NOT NULL,
  paper       REAL NOT NULL,              -- the share of it that is bare paper: almost all of a back
  box         TEXT,                       -- [x0, y0, x1, y1], where the writing is, in fractions; NULL: none
  turn        INTEGER NOT NULL DEFAULT 0, -- degrees clockwise that put the writing the right way up
  handwritten TEXT NOT NULL DEFAULT '',   -- as the AI copied them: the words written by hand,
  printed     TEXT NOT NULL DEFAULT '',   -- those a machine printed (a photo lab's numbers and date),
  written     TEXT NOT NULL DEFAULT '',   -- and the date, as it is written there
  date_text   TEXT,                       -- that date as the date box reads it; NULL when there is none to read
  more        INTEGER NOT NULL DEFAULT 0, -- words written by hand besides the date: worth keeping
  sure        REAL,                       -- how likely the least likely part of the date was to the AI
  checked     TEXT,                       -- someone looked at it: 'right', 'fixed', 'kept'
  checked_at  TEXT
);
