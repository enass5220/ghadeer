-- =============================================================================
-- FloodGuard :: 003_weather_24h.sql
-- -----------------------------------------------------------------------------
-- 24-hour rainfall total on each weather poll: the flood model's antecedent-rain
-- feature. Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

ALTER TABLE weather_observations
    ADD COLUMN IF NOT EXISTS precipitation_24h_mm DECIMAL(7,2)
        CHECK (precipitation_24h_mm IS NULL OR precipitation_24h_mm >= 0);

COMMENT ON COLUMN weather_observations.precipitation_24h_mm IS
    'Total precipitation over the 24 hours up to the poll (Open-Meteo hourly history).';

COMMIT;
