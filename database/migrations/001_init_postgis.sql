-- =============================================================================
-- FloodGuard :: 001_init_postgis.sql
-- -----------------------------------------------------------------------------
-- Core spatial schema shared by the citizen PWA, the admin dashboard, the
-- FastAPI backend and the ML pipeline.
--
-- Idempotent: safe to run any number of times (IF NOT EXISTS on the
-- extension, every table and every index). Supabase-compatible: uses only core
-- PostgreSQL 13+ (gen_random_uuid() is built in) and the postgis extension.
-- All geometries are WGS 84 (SRID 4326).
-- =============================================================================

BEGIN;

CREATE EXTENSION IF NOT EXISTS postgis;

-- -----------------------------------------------------------------------------
-- 1. road_segments: the road network, with terrain and risk attributes
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS road_segments (
    segment_id            BIGSERIAL PRIMARY KEY,
    road_name             VARCHAR(255),
    geom                  GEOMETRY(LineString, 4326) NOT NULL,
    -- JSON array of {"dist_m": number, "elevation_m": number}, ordered by dist_m
    elevation_profile     JSONB,
    min_elevation         DECIMAL(6,2),
    max_elevation         DECIMAL(6,2),
    baseline_speed_kmh    DECIMAL(5,2) DEFAULT 50.0,
    basin_risk_score      DECIMAL(5,2) DEFAULT 0.0,     -- 0 to 100
    ai_flood_probability  DECIMAL(4,3) DEFAULT 0.000,   -- 0 to 1, refreshed during rain
    CONSTRAINT road_segments_elevation_profile_is_array
        CHECK (elevation_profile IS NULL OR jsonb_typeof(elevation_profile) = 'array'),
    CONSTRAINT road_segments_elevation_range
        CHECK (min_elevation IS NULL OR max_elevation IS NULL OR min_elevation <= max_elevation),
    CONSTRAINT road_segments_baseline_speed_positive
        CHECK (baseline_speed_kmh IS NULL OR baseline_speed_kmh > 0),
    CONSTRAINT road_segments_basin_risk_range
        CHECK (basin_risk_score BETWEEN 0 AND 100),
    CONSTRAINT road_segments_ai_probability_range
        CHECK (ai_flood_probability BETWEEN 0 AND 1)
);

COMMENT ON TABLE  road_segments IS 'Road network segments with terrain profile and flood-risk attributes.';
COMMENT ON COLUMN road_segments.elevation_profile    IS 'Array of {dist_m, elevation_m} samples along the segment (Open-Meteo elevation).';
COMMENT ON COLUMN road_segments.basin_risk_score     IS 'Static topographic basin risk, 0 (none) to 100 (severe sink / underpass).';
COMMENT ON COLUMN road_segments.ai_flood_probability IS 'Latest XGBoost flood probability, 0 to 1, updated by the scheduler during rain.';

CREATE INDEX IF NOT EXISTS road_segments_geom_gist
    ON road_segments USING GIST (geom);
-- Fast "which segments are currently risky" lookups for map overlays.
CREATE INDEX IF NOT EXISTS road_segments_ai_probability_idx
    ON road_segments (ai_flood_probability DESC);

-- -----------------------------------------------------------------------------
-- 2. flood_reports: crowd reports, traffic anomalies, basin flags, AI predictions
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS flood_reports (
    report_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    segment_id             BIGINT REFERENCES road_segments(segment_id) ON DELETE SET NULL,
    geom                   GEOMETRY(Point, 4326) NOT NULL,
    -- 1: Shallow/Splashing, 2: Curb-High/Sedan Risk, 3: Impassable/Stalled
    severity_level         SMALLINT NOT NULL CHECK (severity_level BETWEEN 1 AND 3),
    -- 1: Low Sedan, 2: Crossover/SUV, 3: Truck/4x4
    vehicle_clearance_min  SMALLINT DEFAULT 1 CHECK (vehicle_clearance_min BETWEEN 1 AND 3),
    confidence_score       DECIMAL(5,2) DEFAULT 60.0 CHECK (confidence_score BETWEEN 0 AND 100),
    source_type            VARCHAR(32) NOT NULL CHECK (source_type IN (
                               'crowd_report', 'traffic_anomaly', 'historical_basin', 'ai_prediction')),
    confirmations_count    INT DEFAULT 1 CHECK (confirmations_count >= 0),
    denials_count          INT DEFAULT 0 CHECK (denials_count >= 0),
    created_at             TIMESTAMPTZ DEFAULT NOW(),
    last_confirmed_at      TIMESTAMPTZ DEFAULT NOW(),
    is_active              BOOLEAN DEFAULT TRUE
);

COMMENT ON TABLE  flood_reports IS 'Flood hazard observations from crowd, traffic, basin history and AI sources.';
COMMENT ON COLUMN flood_reports.severity_level        IS '1 = Shallow/Splashing, 2 = Curb-High/Sedan Risk, 3 = Impassable/Stalled.';
COMMENT ON COLUMN flood_reports.vehicle_clearance_min IS 'Minimum vehicle class that can pass: 1 = Low Sedan, 2 = Crossover/SUV, 3 = Truck/4x4.';

CREATE INDEX IF NOT EXISTS flood_reports_geom_gist
    ON flood_reports USING GIST (geom);
-- Most map and geofence queries only touch live hazards.
CREATE INDEX IF NOT EXISTS flood_reports_active_geom_gist
    ON flood_reports USING GIST (geom) WHERE is_active;
CREATE INDEX IF NOT EXISTS flood_reports_segment_id_idx
    ON flood_reports (segment_id);
CREATE INDEX IF NOT EXISTS flood_reports_active_last_confirmed_idx
    ON flood_reports (last_confirmed_at DESC) WHERE is_active;

-- -----------------------------------------------------------------------------
-- 3. user_telemetry: anonymous speed samples used for traffic-anomaly detection
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_telemetry (
    telemetry_id        BIGSERIAL PRIMARY KEY,
    segment_id          BIGINT REFERENCES road_segments(segment_id) ON DELETE CASCADE,
    recorded_speed_kmh  DECIMAL(5,2) NOT NULL CHECK (recorded_speed_kmh >= 0),
    recorded_at         TIMESTAMPTZ DEFAULT NOW()
);

COMMENT ON TABLE user_telemetry IS 'Anonymous per-segment speed samples (no user identifiers) for slowdown detection.';

-- Anomaly detection reads "recent samples for segment X".
CREATE INDEX IF NOT EXISTS user_telemetry_segment_recorded_idx
    ON user_telemetry (segment_id, recorded_at DESC);

-- -----------------------------------------------------------------------------
-- 4. ai_field_verifications: ground-truth log for active learning
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ai_field_verifications (
    verification_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    segment_id             BIGINT REFERENCES road_segments(segment_id) ON DELETE CASCADE,
    predicted_risk_score   DECIMAL(5,2) CHECK (predicted_risk_score BETWEEN 0 AND 100),
    precipitation_1h_mm    DECIMAL(6,2) CHECK (precipitation_1h_mm >= 0),
    precipitation_24h_mm   DECIMAL(6,2) CHECK (precipitation_24h_mm >= 0),
    actual_verified_state  BOOLEAN NOT NULL,  -- TRUE = Confirmed Flooded, FALSE = False Alarm/Clear
    admin_notes            TEXT,
    verified_at            TIMESTAMPTZ DEFAULT NOW(),
    verified_by            VARCHAR(100)
);

COMMENT ON TABLE  ai_field_verifications IS 'Operator ground truth for AI predictions; training labels for the XGBoost model.';
COMMENT ON COLUMN ai_field_verifications.actual_verified_state IS 'TRUE = confirmed flooded, FALSE = false alarm / clear.';

CREATE INDEX IF NOT EXISTS ai_field_verifications_segment_id_idx
    ON ai_field_verifications (segment_id);
CREATE INDEX IF NOT EXISTS ai_field_verifications_verified_at_idx
    ON ai_field_verifications (verified_at DESC);

COMMIT;
