-- =============================================================================
-- FloodGuard :: 013_glo30_static_road_facts.sql
-- -----------------------------------------------------------------------------
--  1. elevation_cells moves to the Copernicus GLO-30 grid (1 arc-second, ~30 m,
--     decimal heights): lat_idx = round(lat * 3600), lon_idx = round(lon * 3600).
--     The old rows are 3-arc-second Open-Meteo (GLO-90) cells whose indexes mean other
--     places on the new grid, so the cache is emptied. It is only a cache: the next
--     scripts/import_osm_roads.py + scripts/enrich_terrain.py run refills it (GLO-30 has
--     no request limits) and rescores every road. Until then stored scores are kept.
--  2. road_segments.length_m: segment length in metres, stored once when the geometry is
--     written, so the flood model reads it instead of measuring every road on every run.
-- Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

-- Only empty the cache while it still holds 3-arc-second cells (a re-run keeps GLO-30 rows).
DELETE FROM elevation_cells
WHERE COALESCE(obj_description('elevation_cells'::regclass, 'pg_class'), '')
      NOT LIKE 'Copernicus GLO-30%';

COMMENT ON TABLE elevation_cells IS
    'Copernicus GLO-30 elevations (m) cached per 1-arc-second grid node for the road importer.';

ALTER TABLE road_segments
    ADD COLUMN IF NOT EXISTS length_m DOUBLE PRECISION
        GENERATED ALWAYS AS (ST_Length(geom::geography)) STORED;

COMMENT ON COLUMN road_segments.length_m IS
    'Segment length in metres (geodesic), kept up to date by PostgreSQL from geom.';

COMMIT;
