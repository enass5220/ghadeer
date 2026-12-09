-- =============================================================================
-- FloodGuard :: 009_external_feed.sql
-- -----------------------------------------------------------------------------
-- Flood reports pulled from an outside citizen site (Mawasim, mawasim-ly.netlify.app),
-- with its owner's agreement. They are stored as flood_reports with
-- source_type = 'external_feed' and keep the outside id, so every sync updates the same row:
--  * external_source / external_id: where the report came from, unique together.
--  * external_kind: the outside site's own report type (trapped, closed, deep, caution, drain).
--  * external_place / external_note / external_url: its place name, note and map link.
-- Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

ALTER TABLE flood_reports DROP CONSTRAINT IF EXISTS flood_reports_source_type_check;
ALTER TABLE flood_reports ADD CONSTRAINT flood_reports_source_type_check CHECK (source_type IN (
    'crowd_report', 'traffic_anomaly', 'historical_basin', 'ai_prediction', 'external_feed'));

ALTER TABLE flood_reports
    ADD COLUMN IF NOT EXISTS external_source VARCHAR(32),
    ADD COLUMN IF NOT EXISTS external_id VARCHAR(128),
    ADD COLUMN IF NOT EXISTS external_kind VARCHAR(32),
    ADD COLUMN IF NOT EXISTS external_place TEXT,
    ADD COLUMN IF NOT EXISTS external_note TEXT,
    ADD COLUMN IF NOT EXISTS external_url TEXT;

COMMENT ON COLUMN flood_reports.external_source IS
    'Outside site an external_feed report came from, e.g. mawasim.';
COMMENT ON COLUMN flood_reports.external_id IS
    'The report''s id on that site; unique per source so each sync updates one row.';
COMMENT ON COLUMN flood_reports.external_kind IS
    'The outside site''s report type (Mawasim: trapped, closed, deep, caution, drain).';

-- NULLs are distinct, so the app's own reports never collide here.
CREATE UNIQUE INDEX IF NOT EXISTS flood_reports_external_uniq
    ON flood_reports (external_source, external_id);

COMMIT;
