-- =============================================================================
-- FloodGuard :: 005_osm_road_import.sql
-- -----------------------------------------------------------------------------
-- Support for backend/scripts/import_osm_roads.py, which loads the real road
-- network from OpenStreetMap. Run after 004. Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- road_segments: where each row came from in OSM
-- (osm_way_id, osm_part) is the importer's upsert key: a way split at junctions and
-- cut into pieces of at most ~250 m, numbered from 0 along the way. Hand-made rows
-- (the sample seed) have NULL osm_way_id; NULLs never collide in a unique index.
-- -----------------------------------------------------------------------------
ALTER TABLE road_segments
    ADD COLUMN IF NOT EXISTS osm_way_id      BIGINT,
    ADD COLUMN IF NOT EXISTS osm_part        INT,
    ADD COLUMN IF NOT EXISTS highway         VARCHAR(32),
    ADD COLUMN IF NOT EXISTS osm_imported_at TIMESTAMPTZ;

COMMENT ON COLUMN road_segments.osm_way_id IS 'OpenStreetMap way id this segment was cut from (NULL for hand-made rows).';
COMMENT ON COLUMN road_segments.osm_part   IS 'Piece number along the OSM way, from 0.';
COMMENT ON COLUMN road_segments.highway    IS 'OSM highway class, e.g. primary, residential.';

CREATE UNIQUE INDEX IF NOT EXISTS road_segments_osm_key
    ON road_segments (osm_way_id, osm_part);

-- -----------------------------------------------------------------------------
-- elevation_cells: cache of Open-Meteo elevations on the DEM's 3-arc-second grid
-- The free API allows roughly 10,000 calls a day, so the importer keeps every
-- value it has fetched here and an interrupted import resumes where it stopped.
-- lat_idx = round(lat * 1200), lon_idx = round(lon * 1200).
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS elevation_cells (
    lat_idx     INT NOT NULL,
    lon_idx     INT NOT NULL,
    elevation_m REAL NOT NULL,
    fetched_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (lat_idx, lon_idx)
);

COMMENT ON TABLE elevation_cells IS
    'Open-Meteo (Copernicus GLO-90) elevations cached per 3-arc-second grid node for the road importer.';

COMMIT;
