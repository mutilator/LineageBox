-- The documents a family tree's import or a reading into the family tree made of a scan had no pages (paper_page,
-- 042_historical.sql): they opened to nothing, and their words were never read. Each gets its first page, the scan it
-- is; one that got other scans since has them after it, and the people on those pages with them.
CREATE TEMP TABLE no_first_page AS SELECT d.image_id AS id FROM document d JOIN image i ON i.id = d.image_id
  WHERE i.media = 'photo' AND NOT EXISTS (SELECT 1 FROM paper_page p WHERE p.paper_id = d.image_id AND p.image_id = d.image_id);
UPDATE paper_person SET pages = (SELECT json_group_array(value + 1) FROM json_each(paper_person.pages))
  WHERE paper_id IN (SELECT id FROM temp.no_first_page)
    AND CASE WHEN json_valid(pages) THEN json_type(pages) = 'array' END;
UPDATE paper_page SET n = -n WHERE paper_id IN (SELECT id FROM temp.no_first_page);  -- out of each other's way first
UPDATE paper_page SET n = 1 - n WHERE paper_id IN (SELECT id FROM temp.no_first_page);
INSERT INTO paper_page(paper_id, n, image_id) SELECT id, 1, id FROM temp.no_first_page;
DROP TABLE temp.no_first_page;
