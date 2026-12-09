-- =============================================================================
-- FloodGuard :: 010_persistent_flood_spots.sql
-- -----------------------------------------------------------------------------
-- Floodwater in Misrata rarely drains or dries, so a flood spot stays on the map until
-- someone confirms it is gone (the backend's decay only dims it, to a 20% floor). When a
-- spot does retire, the place is remembered for future storms:
--  * flood_reports.retired_at: when the report last left the map (NULL while active).
--  * flood_reports.known_spot_counted: the report has been counted into its road's
--    known_flood_count, so a report that comes back and retires again is not counted twice.
--  * A trigger counts a report into road_segments.known_flood_count / known_flood_at when it
--    retires (or is stored already retired, e.g. Mawasim's backfill), whatever retired it: a
--    driver's "cleared" votes, an operator's "dry" check or archive, or Mawasim's "road
--    reopened". Known flood spots are flagged to drivers in rain like chronic basins.
--    Not counted: unconfirmed machine signals (nobody saw water), reports an operator
--    already confirmed on site (field_verified_at: the field check counted them), and a
--    report retired within an hour of being filed with nobody else confirming it, or one an
--    operator found dry within 6 hours of the report (false alarms, not floods that drained).
-- Idempotent and Supabase-compatible.
-- =============================================================================

BEGIN;

ALTER TABLE flood_reports
    ADD COLUMN IF NOT EXISTS retired_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS known_spot_counted BOOLEAN NOT NULL DEFAULT FALSE;
COMMENT ON COLUMN flood_reports.retired_at IS
    'When the report last left the map: someone confirmed the water gone. NULL while active.';
COMMENT ON COLUMN flood_reports.known_spot_counted IS
    'Counted into road_segments.known_flood_count when it retired (once per report).';

-- Does this retired report record a real flood at its place?
CREATE OR REPLACE FUNCTION flood_report_is_known_spot(
    r flood_reports, retired TIMESTAMPTZ
) RETURNS BOOLEAN LANGUAGE sql STABLE AS $$
    SELECT r.segment_id IS NOT NULL
       AND NOT r.known_spot_counted
       AND r.field_verified_at IS NULL
       AND NOT (r.source_type IN ('traffic_anomaly', 'ai_prediction')
                AND COALESCE(r.confirmations_count, 0) = 0)
       AND NOT (COALESCE(r.confirmations_count, 0) <= 1
                AND r.created_at > retired - interval '1 hour')
       -- an operator found it dry within 6 hours of the report: a false alarm
       AND NOT EXISTS (
           SELECT 1 FROM ai_field_verifications v
           WHERE v.report_id = r.report_id AND NOT v.actual_verified_state
             AND v.verified_at < r.created_at + interval '6 hours')
$$;

-- Existing retired reports: stamp retired_at, then count them into their roads.
UPDATE flood_reports
SET retired_at = COALESCE(confidence_updated_at, last_confirmed_at, created_at)
WHERE NOT is_active AND retired_at IS NULL;

WITH spots AS (
    UPDATE flood_reports r SET known_spot_counted = TRUE
    WHERE NOT r.is_active AND flood_report_is_known_spot(r, r.retired_at)
    RETURNING r.segment_id, COALESCE(r.last_confirmed_at, r.created_at) AS seen_at
)
UPDATE road_segments s
SET known_flood_count = s.known_flood_count + k.n,
    known_flood_at = GREATEST(s.known_flood_at, k.last_at)
FROM (SELECT segment_id, COUNT(*) AS n, MAX(seen_at) AS last_at
      FROM spots GROUP BY segment_id) k
WHERE s.segment_id = k.segment_id;

CREATE OR REPLACE FUNCTION flood_reports_on_retire() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF COALESCE(NEW.is_active, TRUE) THEN
        NEW.retired_at := NULL;  -- back on the map
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' AND NOT COALESCE(OLD.is_active, TRUE) THEN
        RETURN NEW;  -- already retired
    END IF;
    NEW.retired_at := COALESCE(NEW.retired_at, NOW());
    IF flood_report_is_known_spot(NEW, NEW.retired_at) THEN
        UPDATE road_segments
        SET known_flood_count = known_flood_count + 1,
            known_flood_at = GREATEST(known_flood_at,
                                      COALESCE(NEW.last_confirmed_at, NEW.created_at, NOW()))
        WHERE segment_id = NEW.segment_id;
        NEW.known_spot_counted := TRUE;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS flood_reports_retire ON flood_reports;
CREATE TRIGGER flood_reports_retire
    BEFORE INSERT OR UPDATE OF is_active ON flood_reports
    FOR EACH ROW EXECUTE FUNCTION flood_reports_on_retire();

COMMIT;
