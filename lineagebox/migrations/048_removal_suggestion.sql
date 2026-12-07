-- Photos family members suggested for removal (removal.py): a member can't move to Removed what they didn't upload,
-- so they suggest it, and an admin removes or keeps it on Cleanup → Suggested for removal. One row per photo and
-- account; reason: the list it was suggested from ("blank or blurry"). Removing the photo, or an admin keeping it,
-- takes it off that list; the rows stay, so a photo kept and kept no more is listed again.
CREATE TABLE removal_suggestion (
  image_id   INTEGER NOT NULL REFERENCES image(id) ON DELETE CASCADE,
  account_id INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
  reason     TEXT,
  at         TEXT NOT NULL,
  PRIMARY KEY (image_id, account_id)
);
CREATE INDEX removal_suggestion_account ON removal_suggestion(account_id);
