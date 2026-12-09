-- =============================================================================
-- FloodGuard :: 011_terrain_coastal_known_spots.sql
-- -----------------------------------------------------------------------------
-- Free terrain, drainage and coastal features for the flood model, wind in the weather
-- log, and a permanent record of every flood spot a person logged.
--
--  1. road_segments enrichment (filled by backend/scripts/enrich_terrain.py from
--     OpenStreetMap/Overpass and cached Open-Meteo elevations):
--       highway_type, surface_type, is_underpass_or_ford, upstream_catchment_score,
--       distance_to_coast_km, near_lowland_or_sabkha.
--     highway_type supersedes migration 005's highway column (VARCHAR(32)); it is
--     backfilled from it and the importer keeps both filled.
--  2. coastal_features: coastline, sabkha (salt flats), wetlands and lowland basins
--     around Misrata, with a GIST index.
--  3. known_flood_spots: one row per place a person reported or an operator confirmed
--     flooded. Clearing a report only retires the report (is_active = FALSE); its spot
--     stays here for good, for the map's reference layer and for ML training.
--     record_known_flood_spot() upserts a spot (same road segment, or within 50 m).
--     A trigger records every human report when it is stored (driver reports, Mawasim
--     reports of water on a road); the field-verify endpoint records confirmed floods.
--     Existing reports and confirmed field checks are backfilled once.
--  4. weather_observations: wind speed and direction at 10 m.
-- Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. road_segments enrichment
-- -----------------------------------------------------------------------------
ALTER TABLE road_segments
    ADD COLUMN IF NOT EXISTS highway_type             VARCHAR(64),
    ADD COLUMN IF NOT EXISTS surface_type             VARCHAR(64),
    ADD COLUMN IF NOT EXISTS is_underpass_or_ford     BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS upstream_catchment_score DECIMAL(6,2) NOT NULL DEFAULT 0.0,
    ADD COLUMN IF NOT EXISTS distance_to_coast_km     DECIMAL(8,3),
    ADD COLUMN IF NOT EXISTS near_lowland_or_sabkha   BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS terrain_enriched_at      TIMESTAMPTZ;

ALTER TABLE road_segments DROP CONSTRAINT IF EXISTS road_segments_catchment_range;
ALTER TABLE road_segments ADD CONSTRAINT road_segments_catchment_range
    CHECK (upstream_catchment_score BETWEEN 0 AND 100);
ALTER TABLE road_segments DROP CONSTRAINT IF EXISTS road_segments_coast_distance_nonneg;
ALTER TABLE road_segments ADD CONSTRAINT road_segments_coast_distance_nonneg
    CHECK (distance_to_coast_km IS NULL OR distance_to_coast_km >= 0);

COMMENT ON COLUMN road_segments.highway_type IS
    'OSM highway class (primary, secondary, tertiary, residential, unclassified, service...).';
COMMENT ON COLUMN road_segments.surface_type IS
    'OSM surface, normalised (asphalt, concrete, paved, unpaved, gravel, sand...). NULL if untagged.';
COMMENT ON COLUMN road_segments.is_underpass_or_ford IS
    'Road dips under something (tunnel, culvert, layer < 0) or crosses a wadi at a ford.';
COMMENT ON COLUMN road_segments.upstream_catchment_score IS
    'How much higher ground within 250 m slopes toward the segment''s low point, 0 to 100.';
COMMENT ON COLUMN road_segments.distance_to_coast_km IS
    'Distance to the nearest OSM coastline, km. NULL until coastline data is loaded.';
COMMENT ON COLUMN road_segments.near_lowland_or_sabkha IS
    'Within 500 m of a sabkha, wetland, salt pan or lowland basin polygon.';

UPDATE road_segments SET highway_type = highway
WHERE highway_type IS NULL AND highway IS NOT NULL;

-- -----------------------------------------------------------------------------
-- 2. coastal_features: Misrata coastline, sabkha, wetlands, lowland basins
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS coastal_features (
    feature_id   BIGSERIAL PRIMARY KEY,
    feature_type VARCHAR(32) NOT NULL CHECK (feature_type IN (
                     'coastline', 'sabkha', 'wetland', 'lowland_basin')),
    name         VARCHAR(255),
    -- 'way/123' or 'relation/456' for OSM features, so a re-import updates in place
    osm_ref      VARCHAR(32),
    geom         GEOMETRY(Geometry, 4326) NOT NULL,
    imported_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE coastal_features IS
    'Coastline and low wet ground (sabkha, wetlands, lowland basins) from OpenStreetMap.';

CREATE INDEX IF NOT EXISTS coastal_features_geom_gist
    ON coastal_features USING GIST (geom);
CREATE INDEX IF NOT EXISTS coastal_features_geog_gist
    ON coastal_features USING GIST ((geom::geography));
CREATE INDEX IF NOT EXISTS coastal_features_type_idx
    ON coastal_features (feature_type);
CREATE UNIQUE INDEX IF NOT EXISTS coastal_features_osm_ref_uniq
    ON coastal_features (osm_ref);

-- -----------------------------------------------------------------------------
-- 3. known_flood_spots: permanent memory of every human-logged flood place
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS known_flood_spots (
    spot_id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    segment_id                BIGINT REFERENCES road_segments(segment_id) ON DELETE SET NULL,
    geom                      GEOMETRY(Point, 4326) NOT NULL,
    max_severity              SMALLINT NOT NULL DEFAULT 1 CHECK (max_severity BETWEEN 1 AND 3),
    times_reported            INT NOT NULL DEFAULT 1 CHECK (times_reported >= 0),
    times_confirmed_flooded   INT NOT NULL DEFAULT 0 CHECK (times_confirmed_flooded >= 0),
    last_reported_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_confirmed_flooded_at TIMESTAMPTZ,
    -- the latest time anyone saw water here (report or operator check)
    last_flooded_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- the most recent report recorded into this spot; the history survives its deletion
    last_report_id            UUID REFERENCES flood_reports(report_id) ON DELETE SET NULL,
    notes                     TEXT,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE known_flood_spots IS
    'Every place a person reported or an operator confirmed flooded. Never cleared: a cleared '
    'report only leaves the live map; its spot stays as reference and ML training history.';

CREATE INDEX IF NOT EXISTS known_flood_spots_geom_gist
    ON known_flood_spots USING GIST (geom);
CREATE INDEX IF NOT EXISTS known_flood_spots_geog_gist
    ON known_flood_spots USING GIST ((geom::geography));
CREATE INDEX IF NOT EXISTS known_flood_spots_segment_idx
    ON known_flood_spots (segment_id);

-- Which spot each report / field check was recorded into (also makes the backfill run once).
ALTER TABLE flood_reports
    ADD COLUMN IF NOT EXISTS known_spot_id UUID REFERENCES known_flood_spots(spot_id)
        ON DELETE SET NULL;
ALTER TABLE ai_field_verifications
    ADD COLUMN IF NOT EXISTS known_spot_id UUID REFERENCES known_flood_spots(spot_id)
        ON DELETE SET NULL;

-- Upsert the spot for one observation of water: the spot on the same road segment, else
-- the nearest within 50 m, else a new spot. confirmed = an operator saw it on site.
CREATE OR REPLACE FUNCTION record_known_flood_spot(
    p_segment_id BIGINT,
    p_geom       GEOMETRY,
    p_severity   INT,
    p_confirmed  BOOLEAN,
    p_report_id  UUID DEFAULT NULL,
    p_note       TEXT DEFAULT NULL,
    p_at         TIMESTAMPTZ DEFAULT NOW()
) RETURNS UUID LANGUAGE plpgsql AS $$
DECLARE
    v_spot UUID;
    v_at   TIMESTAMPTZ := COALESCE(p_at, NOW());
    v_sev  SMALLINT := LEAST(3, GREATEST(1, COALESCE(p_severity, 1)));
BEGIN
    SELECT k.spot_id INTO v_spot
    FROM known_flood_spots k
    WHERE (p_segment_id IS NOT NULL AND k.segment_id = p_segment_id)
       OR ST_DWithin(k.geom::geography, p_geom::geography, 50)
    ORDER BY (p_segment_id IS NOT NULL AND k.segment_id = p_segment_id) DESC,
             k.geom::geography <-> p_geom::geography
    LIMIT 1
    FOR UPDATE;

    IF v_spot IS NULL THEN
        INSERT INTO known_flood_spots (segment_id, geom, max_severity, times_reported,
            times_confirmed_flooded, last_reported_at, last_confirmed_flooded_at,
            last_flooded_at, last_report_id, notes, created_at, updated_at)
        VALUES (p_segment_id, ST_SetSRID(ST_PointOnSurface(p_geom), 4326), v_sev,
            CASE WHEN p_confirmed THEN 0 ELSE 1 END,
            CASE WHEN p_confirmed THEN 1 ELSE 0 END,
            v_at, CASE WHEN p_confirmed THEN v_at END, v_at, p_report_id,
            NULLIF(btrim(p_note), ''), LEAST(v_at, NOW()), NOW())
        RETURNING spot_id INTO v_spot;
    ELSE
        UPDATE known_flood_spots SET
            segment_id = COALESCE(segment_id, p_segment_id),
            max_severity = GREATEST(max_severity, v_sev),
            times_reported = times_reported + CASE WHEN p_confirmed THEN 0 ELSE 1 END,
            times_confirmed_flooded = times_confirmed_flooded
                                      + CASE WHEN p_confirmed THEN 1 ELSE 0 END,
            last_reported_at = CASE WHEN p_confirmed THEN last_reported_at
                                    ELSE GREATEST(last_reported_at, v_at) END,
            last_confirmed_flooded_at = CASE WHEN p_confirmed
                THEN GREATEST(last_confirmed_flooded_at, v_at)
                ELSE last_confirmed_flooded_at END,
            last_flooded_at = GREATEST(last_flooded_at, v_at),
            last_report_id = COALESCE(p_report_id, last_report_id),
            notes = CASE
                WHEN NULLIF(btrim(p_note), '') IS NULL THEN notes
                WHEN notes IS NULL THEN btrim(p_note)
                WHEN position(btrim(p_note) IN notes) > 0 THEN notes
                ELSE left(notes || E'\n' || btrim(p_note), 4000) END,
            updated_at = NOW()
        WHERE spot_id = v_spot;
    END IF;
    RETURN v_spot;
END;
$$;

-- Human reports of water on a road: drivers' reports and Mawasim's (not drain complaints).
CREATE OR REPLACE FUNCTION flood_report_is_human_flood(r flood_reports)
RETURNS BOOLEAN LANGUAGE sql IMMUTABLE AS $$
    SELECT r.source_type = 'crowd_report'
        OR (r.source_type = 'external_feed' AND r.external_kind IS DISTINCT FROM 'drain')
$$;

CREATE OR REPLACE FUNCTION flood_reports_record_known_spot() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.known_spot_id IS NULL AND flood_report_is_human_flood(NEW) THEN
        UPDATE flood_reports
        SET known_spot_id = record_known_flood_spot(
                NEW.segment_id, NEW.geom, NEW.severity_level, FALSE, NEW.report_id,
                COALESCE(NEW.external_place, NEW.external_note),
                COALESCE(NEW.created_at, NOW()))
        WHERE report_id = NEW.report_id;
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS flood_reports_known_spot ON flood_reports;
CREATE TRIGGER flood_reports_known_spot
    AFTER INSERT ON flood_reports
    FOR EACH ROW EXECUTE FUNCTION flood_reports_record_known_spot();

-- Backfill, oldest first: human reports, then confirmed field checks. Rows already linked
-- to a spot are skipped, so re-running this file records nothing twice.
DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN
        SELECT f.report_id, f.segment_id, f.geom, f.severity_level, f.created_at,
               COALESCE(f.external_place, f.external_note) AS note
        FROM flood_reports f
        WHERE f.known_spot_id IS NULL AND flood_report_is_human_flood(f)
        ORDER BY f.created_at
    LOOP
        UPDATE flood_reports
        SET known_spot_id = record_known_flood_spot(
                r.segment_id, r.geom, r.severity_level, FALSE, r.report_id, r.note,
                r.created_at)
        WHERE report_id = r.report_id;
    END LOOP;

    FOR r IN
        SELECT v.verification_id, v.segment_id, v.report_id, v.verified_at, v.admin_notes,
               COALESCE(f.geom, ST_LineInterpolatePoint(s.geom, 0.5)) AS geom,
               COALESCE(f.severity_level, 2) AS severity
        FROM ai_field_verifications v
        LEFT JOIN flood_reports f ON f.report_id = v.report_id
        LEFT JOIN road_segments s ON s.segment_id = v.segment_id
        WHERE v.actual_verified_state AND v.known_spot_id IS NULL
          AND COALESCE(f.geom, s.geom) IS NOT NULL
        ORDER BY v.verified_at
    LOOP
        UPDATE ai_field_verifications
        SET known_spot_id = record_known_flood_spot(
                r.segment_id, r.geom, r.severity, TRUE, r.report_id, r.admin_notes,
                r.verified_at)
        WHERE verification_id = r.verification_id;
    END LOOP;
END;
$$;

-- -----------------------------------------------------------------------------
-- 4. weather_observations: wind at 10 m (onshore wind piles sea water against the coast
--    road and slows drainage at outfalls)
-- -----------------------------------------------------------------------------
ALTER TABLE weather_observations
    ADD COLUMN IF NOT EXISTS wind_speed_10m_kmh DECIMAL(5,1)
        CHECK (wind_speed_10m_kmh IS NULL OR wind_speed_10m_kmh >= 0),
    ADD COLUMN IF NOT EXISTS wind_direction_10m_deg SMALLINT
        CHECK (wind_direction_10m_deg IS NULL OR wind_direction_10m_deg BETWEEN 0 AND 360);
COMMENT ON COLUMN weather_observations.wind_speed_10m_kmh IS
    'Open-Meteo wind speed at 10 m, km/h.';
COMMENT ON COLUMN weather_observations.wind_direction_10m_deg IS
    'Open-Meteo wind direction at 10 m, degrees the wind blows FROM (0 = north).';

COMMIT;
