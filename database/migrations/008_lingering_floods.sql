-- =============================================================================
-- FloodGuard :: 008_lingering_floods.sql
-- -----------------------------------------------------------------------------
-- Standing water that lingers for days after rain:
--  * weather_observations.precipitation_72h_mm: the flood model's 3-day rain feature.
--  * flood_reports.field_verified_at: an operator saw this water. Such reports fade over
--    days, not hours, and come back to the operator for a re-check.
--  * road_segments.known_flood_count / known_flood_at: roads an operator confirmed flooded.
--    They are flagged like chronic basins whatever their terrain score, since the elevation
--    data is too coarse to see every dip. basin_risk_score stays the terrain-only score the
--    model uses as a feature.
-- Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

ALTER TABLE weather_observations
    ADD COLUMN IF NOT EXISTS precipitation_72h_mm DECIMAL(7,2)
        CHECK (precipitation_72h_mm IS NULL OR precipitation_72h_mm >= 0);
COMMENT ON COLUMN weather_observations.precipitation_72h_mm IS
    'Total precipitation over the 72 hours up to the poll (Open-Meteo hourly history).';

ALTER TABLE flood_reports ADD COLUMN IF NOT EXISTS field_verified_at TIMESTAMPTZ;
COMMENT ON COLUMN flood_reports.field_verified_at IS
    'Last time an operator confirmed this water on site; such reports decay slowly.';

ALTER TABLE road_segments
    ADD COLUMN IF NOT EXISTS known_flood_count INT NOT NULL DEFAULT 0
        CHECK (known_flood_count >= 0),
    ADD COLUMN IF NOT EXISTS known_flood_at TIMESTAMPTZ;
COMMENT ON COLUMN road_segments.known_flood_count IS
    'Times an operator confirmed this road flooded (field checks).';

-- Backfill from the field checks logged so far.
UPDATE road_segments s
SET known_flood_count = v.n, known_flood_at = v.last_at
FROM (
    SELECT segment_id, COUNT(*) AS n, MAX(verified_at) AS last_at
    FROM ai_field_verifications
    WHERE actual_verified_state AND segment_id IS NOT NULL
    GROUP BY segment_id
) v
WHERE s.segment_id = v.segment_id AND s.known_flood_count = 0;

CREATE INDEX IF NOT EXISTS road_segments_known_flood_idx
    ON road_segments (segment_id) WHERE known_flood_count > 0;

COMMIT;
