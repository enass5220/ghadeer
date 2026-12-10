-- =============================================================================
-- FloodGuard :: 012_storm_snapshots.sql
-- -----------------------------------------------------------------------------
-- A reproducible log of what the flood model said before and during every storm, for
-- the research evaluation (docs/research/RESEARCH_PLAN.md, ml-pipeline/evaluate_storms.py).
--
--  storm_snapshot_runs:   one row per snapshot: when, which phase, which model, and the
--                         rain the model was given.
--                           phase 'forecast': the 24 h forecast scoring (forecast_job),
--                                             taken while rain is forecast.
--                           phase 'observed': the live scoring while it rains (poll_weather).
--  storm_snapshot_scores: every road segment's probability in that run.
-- Written by backend/services/storm_log.py, at most once an hour per phase.
-- Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS storm_snapshot_runs (
    run_id           BIGSERIAL PRIMARY KEY,
    taken_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    phase            VARCHAR(16) NOT NULL CHECK (phase IN ('forecast', 'observed')),
    -- the loaded model's trained_at and training counts, from its meta file
    model_trained_at TEXT,
    model_meta       JSONB,
    -- rain inputs the model scored on (observed), or the forecast summary (forecast)
    rain             JSONB NOT NULL DEFAULT '{}'::jsonb,
    segments_count   INT NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS storm_snapshot_runs_taken_idx
    ON storm_snapshot_runs (phase, taken_at DESC);

CREATE TABLE IF NOT EXISTS storm_snapshot_scores (
    run_id      BIGINT NOT NULL REFERENCES storm_snapshot_runs(run_id) ON DELETE CASCADE,
    segment_id  BIGINT NOT NULL,
    probability DECIMAL(4,3) NOT NULL,
    -- forecast runs only: the forecast hour of the segment's highest probability
    peak_at     TIMESTAMPTZ,
    PRIMARY KEY (run_id, segment_id)
);

COMMENT ON TABLE storm_snapshot_runs IS
    'Research log: one flood-model snapshot before (forecast) or during (observed) a storm.';
COMMENT ON TABLE storm_snapshot_scores IS
    'Every road segment''s flood probability in a storm snapshot run.';

COMMIT;
