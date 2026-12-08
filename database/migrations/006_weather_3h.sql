-- =============================================================================
-- FloodGuard :: 006_weather_3h.sql
-- -----------------------------------------------------------------------------
-- 3-hour rainfall total on each weather poll: the flood model's short-burst feature
-- (flash floods follow intense showers). Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

ALTER TABLE weather_observations
    ADD COLUMN IF NOT EXISTS precipitation_3h_mm DECIMAL(7,2)
        CHECK (precipitation_3h_mm IS NULL OR precipitation_3h_mm >= 0);

COMMENT ON COLUMN weather_observations.precipitation_3h_mm IS
    'Total precipitation over the 3 hours up to the poll (Open-Meteo hourly history).';

COMMIT;
