-- Apps let in to the catalog through its API and MCP endpoint (connect.py, web/routes/connect.py; docs/api.md): an AI
-- assistant or a script acting as the account that let it in, never more than that account may do. An app that
-- registers itself (OAuth dynamic client registration) is an api_client; the person signs in, picks look only or look
-- and change, and the app gets a code once (api_code) and trades it for its tokens (api_grant). A token made by hand on
-- the Connected apps page is an api_grant with no client. Only SHA-256 hashes of codes and tokens are kept.
CREATE TABLE api_client (
  id            TEXT PRIMARY KEY,               -- its client_id, random
  name          TEXT NOT NULL,                  -- as the app calls itself, shown when it asks to be let in
  redirect_uris TEXT NOT NULL,                  -- JSON list: where the person is sent back with the code
  created_at    TEXT NOT NULL,
  ip            TEXT
) WITHOUT ROWID;
CREATE TABLE api_code (
  hash           TEXT PRIMARY KEY,              -- sha256 of the code
  client_id      TEXT NOT NULL REFERENCES api_client(id) ON DELETE CASCADE,
  account_id     INTEGER REFERENCES account(id) ON DELETE CASCADE,  -- NULL: the house, without family accounts
  redirect_uri   TEXT NOT NULL,
  challenge      TEXT NOT NULL,                 -- PKCE: base64url(sha256(the app's verifier))
  scope          TEXT NOT NULL CHECK (scope IN ('read', 'write')),
  expires_at     TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE api_grant (
  id             INTEGER PRIMARY KEY,
  account_id     INTEGER REFERENCES account(id) ON DELETE CASCADE,  -- NULL: the house, without family accounts
  client_id      TEXT REFERENCES api_client(id) ON DELETE CASCADE,  -- NULL: a token made by hand
  name           TEXT NOT NULL,
  scope          TEXT NOT NULL CHECK (scope IN ('read', 'write')),
  access_hash    TEXT NOT NULL UNIQUE,
  access_expires TEXT,                          -- NULL: until it is taken back (a token made by hand)
  refresh_hash   TEXT UNIQUE,                   -- an app's, to get a new access token; changed each time it is used
  refresh_expires TEXT,
  created_at     TEXT NOT NULL,
  last_used_at   TEXT,
  last_ip        TEXT
);
CREATE INDEX api_grant_account ON api_grant(account_id);
