-- =============================================================================
-- FloodGuard :: 014_report_street_names.sql
-- -----------------------------------------------------------------------------
-- Drivers can drop a flood pin anywhere on the map, not only on an imported road.
-- Each report now keeps the street name at the pin, from OpenStreetMap: the nearest
-- named road_segments row (Arabic name first), else Nominatim's free reverse geocoder.
-- Existing reports linked to a named segment are backfilled from it.
-- Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

ALTER TABLE flood_reports ADD COLUMN IF NOT EXISTS road_name VARCHAR(255);
-- 'osm_road' (imported road network) or 'nominatim' (OSM reverse geocoder).
ALTER TABLE flood_reports ADD COLUMN IF NOT EXISTS road_name_source VARCHAR(16);

UPDATE flood_reports r
SET road_name = s.road_name, road_name_source = 'osm_road'
FROM road_segments s
WHERE r.segment_id = s.segment_id
  AND r.road_name IS NULL
  AND s.road_name IS NOT NULL AND s.road_name <> ''
  AND s.road_name NOT LIKE 'Unnamed %';

COMMIT;
