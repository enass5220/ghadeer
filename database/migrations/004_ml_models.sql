-- =============================================================================
-- FloodGuard :: 004_ml_models.sql
-- -----------------------------------------------------------------------------
-- Stores retrained flood models in the database so they survive restarts on hosts
-- with an ephemeral filesystem (e.g. free web services). Idempotent.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS ml_models (
    model_id    BIGSERIAL PRIMARY KEY,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    model_json  TEXT NOT NULL,   -- XGBoost native JSON
    meta        JSONB NOT NULL   -- training metadata (trained_at, f1_score, ...)
);

COMMENT ON TABLE ml_models IS 'Retrained flood models; the newest row is restored at backend startup.';

CREATE INDEX IF NOT EXISTS ml_models_created_at_idx ON ml_models (created_at DESC);

COMMIT;
