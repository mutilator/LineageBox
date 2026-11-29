-- The pages of a paper each person is on (historical.py): a chapter of a family history names a hundred people, each
-- on a page or two of it, and someone's link to it should open it at their pages. A JSON list of page numbers
-- (paper_page.n), kept in step when pages move or are taken out; NULL: not known, the whole paper.
ALTER TABLE paper_person ADD COLUMN pages TEXT;
