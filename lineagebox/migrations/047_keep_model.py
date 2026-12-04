"""A library described before qwen3.5:4b became the default model (1.15.0) keeps the model it was described with.

Descriptions are kept per model, so a new default would describe every photo again, after a 3.4 GB download, on a
library whose model nobody chose (it came from the image's docker/config.toml or the defaults). The model most of its
descriptions came from is written into the settings instead, as if chosen on the Settings page, where Settings → AI
changes it. A model chosen in config.toml, the environment or on the Settings page stays as it is, and a library
with no descriptions yet takes the new default.
"""
import json

NEW_DEFAULT = "qwen3.5:4b"


def upgrade(con, cfg):
    if cfg.ollama_model != NEW_DEFAULT:
        return  # chosen in a config.toml or the environment: that choice stands
    if con.execute("SELECT 1 FROM settings WHERE key = 'ollama_model'").fetchone():
        return  # chosen on the Settings page
    row = con.execute("SELECT model FROM analysis GROUP BY model ORDER BY COUNT(*) DESC LIMIT 1").fetchone()
    if row and row[0] != NEW_DEFAULT:
        con.execute("INSERT INTO settings(key, value) VALUES ('ollama_model', ?)", (json.dumps(row[0]),))
