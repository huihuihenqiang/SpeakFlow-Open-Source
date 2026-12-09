CREATE TABLE IF NOT EXISTS preparations (
  user_id TEXT NOT NULL,
  scenario_id TEXT NOT NULL REFERENCES scenarios(id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  fact_signature TEXT NOT NULL,
  items TEXT NOT NULL,
  PRIMARY KEY(user_id, scenario_id, revision)
);
