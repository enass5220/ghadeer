-- =============================================================================
-- FloodGuard :: 007_rain_forecast.sql
-- -----------------------------------------------------------------------------
-- Forecast flood risk: the flood model scores every road on Open-Meteo's hourly rain
-- forecast for the next 24 hours, so risky roads show up before a storm, not only
-- during it. Each road keeps its worst forecast hour. Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

ALTER TABLE road_segments
    ADD COLUMN IF NOT EXISTS forecast_flood_probability DECIMAL(4,3) NOT NULL DEFAULT 0.000
        CHECK (forecast_flood_probability BETWEEN 0 AND 1),
    ADD COLUMN IF NOT EXISTS forecast_peak_at TIMESTAMPTZ;

COMMENT ON COLUMN road_segments.forecast_flood_probability IS
    'Highest flood probability over the forecast window (next 24 h of Open-Meteo rain).';
COMMENT ON COLUMN road_segments.forecast_peak_at IS
    'Forecast hour at which forecast_flood_probability is reached; NULL when no rain is forecast.';

CREATE INDEX IF NOT EXISTS road_segments_forecast_probability_idx
    ON road_segments (forecast_flood_probability DESC);

-- One row per forecast run: what rain was expected, for the dashboard's forecast banner.
CREATE TABLE IF NOT EXISTS rain_forecasts (
    forecast_id         BIGSERIAL PRIMARY KEY,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    horizon_hours       SMALLINT NOT NULL CHECK (horizon_hours > 0),
    total_mm            DECIMAL(7,2) NOT NULL CHECK (total_mm >= 0),
    peak_1h_mm          DECIMAL(6,2) NOT NULL CHECK (peak_1h_mm >= 0),
    peak_rain_at        TIMESTAMPTZ,
    first_rain_at       TIMESTAMPTZ,
    wet_hours           SMALLINT NOT NULL CHECK (wet_hours >= 0),
    segments_scored     INT NOT NULL DEFAULT 0
);

COMMENT ON TABLE rain_forecasts IS 'Each Open-Meteo forecast run used to score roads ahead of rain.';

CREATE INDEX IF NOT EXISTS rain_forecasts_fetched_at_idx ON rain_forecasts (fetched_at DESC);

COMMIT;
