CREATE TABLE IF NOT EXISTS scenario_banners (
  scenario_id TEXT PRIMARY KEY REFERENCES scenarios(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  artwork BLOB NOT NULL
);
