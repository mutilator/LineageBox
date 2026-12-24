-- Whose photos are whose, read from the index alone: the photos of a thousand relatives at once ("family" in a search),
-- and each person's photos, how they were named and their clearest face (catalog.people). It begins as face_person did.
CREATE INDEX face_of_person ON face(person_id, assigned_by, image_id, quality);
DROP INDEX face_person;

-- What each photo is searched by is worked out differently: a tag or a person given to a copy, a folder's name as it is
-- written ("21st", "McDonald"), no month for a photo known only by its year, and the day it was taken. The worker's next
-- pass does them all again; until then each is found as it was. One of each group: its copies go with it.
INSERT OR IGNORE INTO search_stale(image_id) SELECT DISTINCT coalesce(i.dup_group_id, i.id) FROM image i
  WHERE i.id IN (SELECT rowid FROM search_fts);

-- New for you tells what is new by an event's number, so a number is never given twice: SQLite gives out the largest one
-- again once its row is gone (events are deleted after three months, or with the photo or face they are of), and what
-- came after counted as seen already. As 031 made it, but for AUTOINCREMENT, going on above every number seen.
CREATE TABLE outbox_new (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  at         TEXT NOT NULL,
  kind       TEXT NOT NULL,
  admins     INTEGER NOT NULL DEFAULT 0,
  to_account INTEGER REFERENCES account(id) ON DELETE CASCADE,
  by_account INTEGER REFERENCES account(id) ON DELETE SET NULL,
  image_id   INTEGER REFERENCES image(id) ON DELETE CASCADE,
  face_id    INTEGER REFERENCES face(id) ON DELETE CASCADE,
  share_id   INTEGER,
  comment_id INTEGER,
  data       TEXT NOT NULL DEFAULT '{}',
  key        TEXT
);
INSERT INTO outbox_new(id, at, kind, admins, to_account, by_account, image_id, face_id, share_id, comment_id, data, key)
  SELECT id, at, kind, admins, to_account, by_account, image_id, face_id, share_id, comment_id, data, key FROM outbox;
DROP TABLE outbox;
ALTER TABLE outbox_new RENAME TO outbox;
CREATE INDEX outbox_key ON outbox(key, at) WHERE key IS NOT NULL;
CREATE INDEX outbox_to ON outbox(to_account);
CREATE INDEX outbox_image ON outbox(image_id);
CREATE INDEX outbox_face ON outbox(face_id);
DELETE FROM sqlite_sequence WHERE name = 'outbox';
INSERT INTO sqlite_sequence(name, seq)
  SELECT 'outbox', max((SELECT coalesce(max(id), 0) FROM outbox), (SELECT coalesce(max(seen_id), 0) FROM outbox_seen));
