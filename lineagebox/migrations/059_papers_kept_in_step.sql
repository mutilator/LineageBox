-- What is worked out from a historical paper's pages (042_historical.sql) follows every change of them. Until now only
-- words a person corrected had a paper summed up again: one put together of scans that had each been summed up alone
-- kept the summary of its first page, and one read again the summary of the first reading. And moving a page didn't
-- count for the search, which went on saying the number the page had.
DROP TRIGGER paper_page_changed;
CREATE TRIGGER paper_page_changed AFTER UPDATE OF n, text, blank ON paper_page BEGIN
  INSERT INTO search_stale SELECT new.paper_id WHERE NOT EXISTS (SELECT 1 FROM search_stale WHERE image_id = new.paper_id);
END;

-- Summed up again (paper_cards.waiting, by card_at) once a page's words change, or a page comes or goes; never a card
-- the family wrote.
DROP TRIGGER paper_words_corrected;
CREATE TRIGGER paper_words_changed AFTER UPDATE OF text ON paper_page WHEN new.text IS NOT old.text BEGIN
  UPDATE document SET card_at = NULL
    WHERE image_id = new.paper_id AND card_at IS NOT NULL AND coalesce(card_model, '') != 'family';
END;
CREATE TRIGGER paper_page_came AFTER INSERT ON paper_page BEGIN
  UPDATE document SET card_at = NULL
    WHERE image_id = new.paper_id AND card_at IS NOT NULL AND coalesce(card_model, '') != 'family';
END;
CREATE TRIGGER paper_page_went AFTER DELETE ON paper_page BEGIN
  UPDATE document SET card_at = NULL
    WHERE image_id = old.paper_id AND card_at IS NOT NULL AND coalesce(card_model, '') != 'family';
END;

-- The papers these missed. Those put together of scans are indexed again.
INSERT INTO search_stale SELECT DISTINCT paper_id FROM paper_page WHERE n > 1 AND image_id IS NOT NULL
  AND paper_id NOT IN (SELECT image_id FROM search_stale);
-- Those with a page read since their card was made are summed up again, and those a scan was put with since (when it
-- was, paper_check says: a person's word that it is a paper, from that moment) or taken out of (the changes kept to undo).
CREATE TEMP TABLE taken_out AS SELECT json_extract(p.value, '$.paper_id') AS paper_id, max(c.at) AS at
  FROM change_log c, json_each(c.undo, '$.before.paper_page') p
  WHERE c.summary LIKE 'Took page % out of a document' AND c.undone_at IS NULL GROUP BY 1;
UPDATE document SET card_at = NULL WHERE card_at IS NOT NULL AND coalesce(card_model, '') != 'family'
  AND (EXISTS (SELECT 1 FROM paper_page p LEFT JOIN paper_check k ON k.image_id = p.image_id
               WHERE p.paper_id = document.image_id
                 AND (p.read_at > document.card_at
                      OR p.n > 1 AND p.image_id IS NOT NULL AND (k.at IS NULL OR k.at >= document.card_at)))
       OR EXISTS (SELECT 1 FROM temp.taken_out t WHERE t.paper_id = document.image_id AND t.at >= document.card_at));
DROP TABLE temp.taken_out;

-- A page the AI couldn't read waits by itself (historical.PAGE_ITEM): the waits kept by paper are let go of, and those
-- pages are tried on the next pass.
DELETE FROM retry WHERE stage = 'papers' AND item_id IN (SELECT image_id FROM document);

-- Names that say Mrs., Sr. or Jr. were matched as if they didn't, and linked for sure to a man or his father: the papers
-- with a link to someone who isn't known to be a woman by a name with Mrs., or by a name that says Sr. or Jr. where the
-- tree's doesn't (or the other way), are summed up again, and their names matched as they are now. Links people
-- confirmed stay.
UPDATE document SET card_at = NULL WHERE card_at IS NOT NULL AND coalesce(card_model, '') != 'family'
  AND image_id IN (
    SELECT x.paper_id FROM paper_person x JOIN person p ON p.id = x.person_id
    JOIN (SELECT 'mrs' AS word UNION SELECT 'sr' UNION SELECT 'jr' UNION SELECT 'ii' UNION SELECT 'iii') w
    WHERE x.state = 'auto' AND CASE word
      WHEN 'mrs' THEN coalesce(p.sex, '') != 'female' AND ' ' || replace(x.name, '.', ' ') LIKE '% mrs %'
      ELSE (' ' || replace(replace(x.name, '.', ' '), ',', ' ') || ' ' LIKE '% ' || word || ' %')
        != (' ' || replace(replace(p.name, '.', ' '), ',', ' ') || ' ' LIKE '% ' || word || ' %') END);

-- Paper files left out by mistake are read once more on the next pass, as ingest --retry-errors does: web pages that
-- never say where their head ends, taken to have no words, and Word and OpenDocument files locked with a password,
-- taken to be damaged. Those something else in the catalog is about (an upload) stay as they are.
CREATE TEMP TABLE read_again AS SELECT i.id FROM image i
  WHERE i.media = 'document' AND (i.format = 'html' AND i.error LIKE 'not a paper:%'
                                  OR i.format IN ('docx', 'odt') AND i.error LIKE 'paper: %')
    AND i.id NOT IN (SELECT image_id FROM upload) AND i.id NOT IN (SELECT image_id FROM face)
    AND i.id NOT IN (SELECT image_id FROM analysis) AND i.id NOT IN (SELECT image_id FROM image_tag)
    AND i.id NOT IN (SELECT image_id FROM image_person) AND i.id NOT IN (SELECT image_id FROM video_frame)
    AND i.id NOT IN (SELECT image_id FROM transcript);
UPDATE file SET image_id = NULL WHERE image_id IN (SELECT id FROM temp.read_again);
DELETE FROM image WHERE id IN (SELECT id FROM temp.read_again);
DROP TABLE temp.read_again;
