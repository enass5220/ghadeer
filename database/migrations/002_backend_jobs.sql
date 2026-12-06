-- =============================================================================
-- FloodGuard :: 002_backend_jobs.sql
-- -----------------------------------------------------------------------------
-- Supporting columns and tables for the backend's scheduled jobs and admin flow.
-- Run after 001_init_postgis.sql. Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- flood_reports.confidence_updated_at
-- Time-decay applies C(t) = C0 * e^(-lambda * t) incrementally every run:
--   C <- C * e^(-lambda * hours since confidence_updated_at), then stamp NOW().
-- With a constant lambda this equals C0 * e^(-lambda * t) from the last
-- confirmation; when lambda switches (rain starts/stops) each interval decays at
-- the rate that applied during it, and repeated runs never compound.
-- -----------------------------------------------------------------------------
ALTER TABLE flood_reports
    ADD COLUMN IF NOT EXISTS confidence_updated_at TIMESTAMPTZ;

-- Existing rows start decaying from their last confirmation.
UPDATE flood_reports
SET confidence_updated_at = COALESCE(last_confirmed_at, created_at, NOW())
WHERE confidence_updated_at IS NULL;

ALTER TABLE flood_reports
    ALTER COLUMN confidence_updated_at SET DEFAULT NOW();

COMMENT ON COLUMN flood_reports.confidence_updated_at IS
    'When confidence_score was last set (report, confirm, deny, decay). Basis for time decay.';

-- -----------------------------------------------------------------------------
-- ai_field_verifications: ML retraining queue + link to the report it settled
-- -----------------------------------------------------------------------------
ALTER TABLE ai_field_verifications
    ADD COLUMN IF NOT EXISTS ready_for_training BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS trained_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS report_id UUID REFERENCES flood_reports(report_id) ON DELETE SET NULL;

COMMENT ON COLUMN ai_field_verifications.ready_for_training IS
    'TRUE when the row is a usable label not yet consumed by a training run.';
COMMENT ON COLUMN ai_field_verifications.trained_at IS
    'Set by the ML pipeline when the row was used for training.';

CREATE INDEX IF NOT EXISTS ai_field_verifications_training_queue_idx
    ON ai_field_verifications (verified_at) WHERE ready_for_training AND trained_at IS NULL;

-- -----------------------------------------------------------------------------
-- weather_observations: Open-Meteo poll log (latest row = current conditions)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS weather_observations (
    observation_id      BIGSERIAL PRIMARY KEY,
    observed_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    latitude            DOUBLE PRECISION NOT NULL,
    longitude           DOUBLE PRECISION NOT NULL,
    precipitation_mm_h  DECIMAL(6,2) NOT NULL CHECK (precipitation_mm_h >= 0),
    rain_mm_h           DECIMAL(6,2) CHECK (rain_mm_h >= 0),
    soil_moisture_m3m3  DECIMAL(5,3) CHECK (soil_moisture_m3m3 >= 0),
    is_raining          BOOLEAN NOT NULL
);

COMMENT ON TABLE weather_observations IS 'Open-Meteo current conditions at the city centre, one row per poll.';

CREATE INDEX IF NOT EXISTS weather_observations_observed_at_idx
    ON weather_observations (observed_at DESC);

COMMIT;
