-- A file another program saved again (scan.py, ingest.py): changed is set while it waits to be read again. Until then the
-- file goes on as the photo it was (image_id, size and time stay what they were when it was read), so the photo keeps
-- its place on the site; then the photo's row takes the file's new contents when the picture is the same, or the file
-- becomes a photo of its own. A changed file is no copy of its photo any more: whatever counts copies leaves it out.
-- Setting it by hand has a file read again, whatever its size and time.
ALTER TABLE file ADD COLUMN changed INTEGER NOT NULL DEFAULT 0;

-- A photo is searched by the folders it is in, so it is indexed again when they change: its folder renamed, the file
-- moved over the share, a copy gone. A reorganization (reorganize.py) changes no folder's meaning (from_folder_id), and
-- a photo not indexed yet is new to the index anyway. Only adds what isn't there yet, as 042's triggers do.
CREATE TRIGGER search_file_moved AFTER UPDATE OF image_id, missing, folder_id, from_folder_id ON file
WHEN old.image_id IS NOT new.image_id OR old.missing != new.missing
  OR coalesce(old.from_folder_id, old.folder_id) != coalesce(new.from_folder_id, new.folder_id)
BEGIN
  INSERT INTO search_stale SELECT i.id FROM image i WHERE i.id IN (old.image_id, new.image_id)
    AND EXISTS (SELECT 1 FROM search_fts WHERE rowid = i.id)
    AND NOT EXISTS (SELECT 1 FROM search_stale WHERE image_id = i.id);
END;
-- those whose folders changed before this: a file of theirs is gone from one place and there in another
INSERT INTO search_stale SELECT DISTINCT f.image_id FROM file f WHERE f.missing AND f.image_id IS NOT NULL
  AND EXISTS (SELECT 1 FROM file v WHERE v.image_id = f.image_id AND NOT v.missing)
  AND f.image_id NOT IN (SELECT image_id FROM search_stale);

-- An even area of a picture saved with tables of its own was taken for a lost disk block (check.py): looked at again.
UPDATE file SET damage = NULL, checked_at = NULL WHERE damage LIKE 'has a blank stretch%';

-- Photos of over 179 million pixels (a phone's 200-megapixel mode) were refused: read again.
UPDATE file SET changed = 1
  WHERE image_id IN (SELECT id FROM image WHERE error LIKE 'DecompressionBombError%');

-- Previews were made without looking at their photos' color profiles: made again, a few minutes a pass (ingest.recolor).
INSERT INTO settings(key, value) SELECT 'preview_colors', max(id) + 1 FROM image HAVING max(id) IS NOT NULL;
