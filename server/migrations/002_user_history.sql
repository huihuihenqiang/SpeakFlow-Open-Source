-- Lookups used by account export, per-period usage and transcript revisions.
CREATE INDEX IF NOT EXISTS questions_by_attempt ON question_attempts(practice_attempt_id);
CREATE INDEX IF NOT EXISTS transcript_revision_history ON transcript_revisions(segment_id,created_at);
CREATE INDEX IF NOT EXISTS usage_by_user_date ON usage_ledger(user_id,created_at);
CREATE INDEX IF NOT EXISTS voice_by_user_date ON live_sessions(user_id,created_at);
CREATE INDEX IF NOT EXISTS review_due ON review_items(user_id,done,due_date);
