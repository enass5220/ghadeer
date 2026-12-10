-- =============================================================================
-- FloodGuard :: 012_driver_ai_feedback.sql
-- -----------------------------------------------------------------------------
-- Drivers' "dry now" / "wrong alert" answers on roads the AI flags (forecast or live
-- risk) that have no flood report to vote on. Anonymous: no device or user ids.
-- The ML pipeline uses them as "not flooded" labels when two drivers agree within
-- 6 hours and nobody reported water there (ml-pipeline/floodml/data.py).
-- A driver's "flooded" answer is a normal crowd report (POST /reports).
-- Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS driver_ai_feedback (
    feedback_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    segment_id           BIGINT NOT NULL REFERENCES road_segments(segment_id) ON DELETE CASCADE,
    action               VARCHAR(8) NOT NULL CHECK (action IN ('dry', 'deny')),
    predicted_risk       DECIMAL(4,3),
    precipitation_1h_mm  DECIMAL(6,2),
    precipitation_24h_mm DECIMAL(6,2),
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_driver_ai_feedback_segment_time
    ON driver_ai_feedback (segment_id, created_at);

COMMENT ON TABLE driver_ai_feedback IS
    'Drivers saying an AI-flagged road is dry (dry) or the alert was wrong (deny).';

COMMIT;
