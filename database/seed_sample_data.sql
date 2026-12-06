-- =============================================================================
-- FloodGuard :: seed_sample_data.sql
-- -----------------------------------------------------------------------------
-- Sample data for local development and demos. Run AFTER all migrations
-- (001, 002, ...). Safe to re-run: fixed ids with
-- ON CONFLICT DO NOTHING, and telemetry only inserted when absent.
--
-- Setting: a few roads around central Houston, TX (a city with frequent
-- flash-flooded underpasses). Coordinates and elevations are illustrative,
-- not surveyed values.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- Road segments
-- -----------------------------------------------------------------------------
INSERT INTO road_segments (
    segment_id, road_name, geom, elevation_profile,
    min_elevation, max_elevation, baseline_speed_kmh, basin_risk_score, ai_flood_probability
) VALUES
-- 1. Steep underpass basin: drops ~5.7 m into a sag under the freeway, then climbs back out.
(1, 'Main St Underpass (US-59 crossing)',
    ST_GeomFromText('LINESTRING(-95.37520 29.74560, -95.37455 29.74490, -95.37390 29.74420)', 4326),
    '[{"dist_m":0,"elevation_m":14.90},{"dist_m":40,"elevation_m":13.20},{"dist_m":70,"elevation_m":11.10},
      {"dist_m":100,"elevation_m":9.20},{"dist_m":130,"elevation_m":10.80},{"dist_m":160,"elevation_m":12.90},
      {"dist_m":200,"elevation_m":14.70}]'::jsonb,
    9.20, 14.90, 40.0, 94.50, 0.810),
-- 2. Bayou-side parkway that floods when the channel overtops.
(2, 'Allen Pkwy (Buffalo Bayou frontage)',
    ST_GeomFromText('LINESTRING(-95.38900 29.76050, -95.38500 29.76080, -95.38100 29.76120, -95.37700 29.76140)', 4326),
    '[{"dist_m":0,"elevation_m":12.40},{"dist_m":390,"elevation_m":11.60},{"dist_m":780,"elevation_m":11.30},
      {"dist_m":1165,"elevation_m":11.90}]'::jsonb,
    11.30, 12.40, 55.0, 68.00, 0.420),
-- 3. Shallow dip at an intersection.
(3, 'Kirby Dr at Bissonnet St',
    ST_GeomFromText('LINESTRING(-95.41870 29.72480, -95.41860 29.72250, -95.41850 29.72020)', 4326),
    '[{"dist_m":0,"elevation_m":15.10},{"dist_m":255,"elevation_m":13.60},{"dist_m":510,"elevation_m":14.80}]'::jsonb,
    13.60, 15.10, 50.0, 52.00, 0.270),
-- 4. Ordinary arterial, mild risk.
(4, 'Westheimer Rd',
    ST_GeomFromText('LINESTRING(-95.40500 29.74230, -95.40000 29.74230, -95.39500 29.74240)', 4326),
    '[{"dist_m":0,"elevation_m":16.20},{"dist_m":485,"elevation_m":15.90},{"dist_m":967,"elevation_m":16.00}]'::jsonb,
    15.90, 16.20, 50.0, 12.00, 0.040),
-- 5. Elevated, well-drained section: a safe detour candidate.
(5, 'Memorial Dr (elevated section)',
    ST_GeomFromText('LINESTRING(-95.39800 29.76350, -95.39300 29.76330, -95.38800 29.76300)', 4326),
    '[{"dist_m":0,"elevation_m":19.80},{"dist_m":485,"elevation_m":20.40},{"dist_m":969,"elevation_m":20.10}]'::jsonb,
    19.80, 20.40, 60.0, 4.00, 0.010),
-- 6. Low-water crossing east of downtown.
(6, 'Harrisburg Blvd low-water crossing',
    ST_GeomFromText('LINESTRING(-95.34200 29.74100, -95.33950 29.73980, -95.33700 29.73860)', 4326),
    '[{"dist_m":0,"elevation_m":10.60},{"dist_m":276,"elevation_m":8.40},{"dist_m":552,"elevation_m":10.20}]'::jsonb,
    8.40, 10.60, 45.0, 81.00, 0.740)
ON CONFLICT (segment_id) DO NOTHING;

-- Keep the BIGSERIAL in step with the explicit ids above.
SELECT setval(pg_get_serial_sequence('road_segments', 'segment_id'),
              GREATEST((SELECT MAX(segment_id) FROM road_segments), 1));

-- -----------------------------------------------------------------------------
-- Flood reports (points placed on their segments with ST_LineInterpolatePoint)
-- -----------------------------------------------------------------------------
INSERT INTO flood_reports (
    report_id, segment_id, geom, severity_level, vehicle_clearance_min, confidence_score,
    source_type, confirmations_count, denials_count, created_at, last_confirmed_at, is_active,
    confidence_updated_at
)
SELECT r.report_id, r.segment_id, ST_LineInterpolatePoint(s.geom, r.frac),
       r.severity_level, r.vehicle_clearance_min, r.confidence_score, r.source_type,
       r.confirmations_count, r.denials_count,
       NOW() - r.created_ago, NOW() - r.confirmed_ago, r.is_active, NOW() - r.confirmed_ago
FROM (VALUES
    -- Underpass: stalled cars reported by drivers, confirmed by many, plus the AI flag and a
    -- traffic anomaly that nobody has confirmed yet (confirmations_count = 0).
    ('a1f0c3e2-0001-4c1a-9b11-000000000001'::uuid, 1::bigint, 0.50, 3::smallint, 3::smallint, 92.00,
        'crowd_report', 14, 1, interval '48 minutes', interval '4 minutes', TRUE),
    ('a1f0c3e2-0002-4c1a-9b11-000000000002'::uuid, 1::bigint, 0.48, 3::smallint, 3::smallint, 81.00,
        'ai_prediction', 0, 0, interval '70 minutes', interval '10 minutes', TRUE),
    ('a1f0c3e2-0003-4c1a-9b11-000000000003'::uuid, 1::bigint, 0.52, 2::smallint, 2::smallint, 74.00,
        'traffic_anomaly', 0, 0, interval '35 minutes', interval '6 minutes', TRUE),
    -- Bayou parkway: curb-high water, sedans at risk.
    ('a1f0c3e2-0004-4c1a-9b11-000000000004'::uuid, 2::bigint, 0.62, 2::smallint, 2::smallint, 70.00,
        'crowd_report', 5, 1, interval '30 minutes', interval '9 minutes', TRUE),
    -- Kirby dip: splashing only.
    ('a1f0c3e2-0005-4c1a-9b11-000000000005'::uuid, 3::bigint, 0.49, 1::smallint, 1::smallint, 58.00,
        'crowd_report', 2, 0, interval '20 minutes', interval '15 minutes', TRUE),
    -- Low-water crossing: known historical basin.
    ('a1f0c3e2-0006-4c1a-9b11-000000000006'::uuid, 6::bigint, 0.50, 2::smallint, 2::smallint, 66.00,
        'historical_basin', 1, 0, interval '2 hours', interval '2 hours', TRUE),
    -- Stale, debunked report on Westheimer (kept for history, no longer active).
    ('a1f0c3e2-0007-4c1a-9b11-000000000007'::uuid, 4::bigint, 0.30, 1::smallint, 1::smallint, 22.00,
        'crowd_report', 1, 6, interval '1 day 3 hours', interval '1 day 3 hours', FALSE)
) AS r(report_id, segment_id, frac, severity_level, vehicle_clearance_min, confidence_score,
       source_type, confirmations_count, denials_count, created_ago, confirmed_ago, is_active)
JOIN road_segments s ON s.segment_id = r.segment_id
ON CONFLICT (report_id) DO NOTHING;

-- -----------------------------------------------------------------------------
-- Telemetry: one sample per segment every 5 minutes for the last hour.
-- The underpass (1) and the low-water crossing (6) show a sharp slowdown,
-- which is what the traffic-anomaly detector looks for.
-- -----------------------------------------------------------------------------
INSERT INTO user_telemetry (segment_id, recorded_speed_kmh, recorded_at)
SELECT s.segment_id,
       ROUND(GREATEST(2,
           CASE s.segment_id
               WHEN 1 THEN s.baseline_speed_kmh * (1.0 - 0.85 * (g.n / 12.0))  -- 40 -> 6 km/h
               WHEN 6 THEN s.baseline_speed_kmh * (1.0 - 0.65 * (g.n / 12.0))  -- 45 -> ~16 km/h
               ELSE        s.baseline_speed_kmh * (0.90 + 0.04 * (g.n % 3))     -- normal flow
           END)::numeric, 2),
       NOW() - make_interval(mins => (12 - g.n) * 5)  -- n = 0 is an hour ago, n = 12 is now
FROM road_segments s
CROSS JOIN generate_series(0, 12) AS g(n)
WHERE s.segment_id BETWEEN 1 AND 6
  AND NOT EXISTS (SELECT 1 FROM user_telemetry t WHERE t.segment_id BETWEEN 1 AND 6);

-- -----------------------------------------------------------------------------
-- Field verifications: operator ground truth (training labels for XGBoost)
-- -----------------------------------------------------------------------------
INSERT INTO ai_field_verifications (
    verification_id, segment_id, predicted_risk_score, precipitation_1h_mm, precipitation_24h_mm,
    actual_verified_state, admin_notes, verified_at, verified_by
) VALUES
    ('b2e1d4f3-0001-4d2b-8c22-000000000001', 1, 88.00, 41.20, 96.50, TRUE,
        'Water over the curbs at the low point, two sedans stalled. Barricades requested.',
        NOW() - interval '25 minutes', 'ops.desk.alpha'),
    ('b2e1d4f3-0002-4d2b-8c22-000000000002', 1, 72.00, 18.40, 52.10, TRUE,
        'Ponding about 25 cm deep in the right lane during the last storm.',
        NOW() - interval '9 days', 'ops.desk.bravo'),
    ('b2e1d4f3-0003-4d2b-8c22-000000000003', 2, 61.00, 22.70, 80.30, TRUE,
        'Bayou overtopped the frontage near the trailhead. Westbound closed.',
        NOW() - interval '9 days', 'ops.desk.alpha'),
    ('b2e1d4f3-0004-4d2b-8c22-000000000004', 3, 47.00, 9.80, 31.00, FALSE,
        'Wet pavement only, drains keeping up. False alarm.',
        NOW() - interval '9 days', 'field.unit.07'),
    ('b2e1d4f3-0005-4d2b-8c22-000000000005', 4, 35.00, 12.10, 28.40, FALSE,
        'Crowd report was a broken water main, not stormwater. Cleared.',
        NOW() - interval '1 day 2 hours', 'ops.desk.bravo'),
    ('b2e1d4f3-0006-4d2b-8c22-000000000006', 6, 77.00, 33.60, 88.90, TRUE,
        'Crossing gauge at 0.4 m, impassable for sedans.',
        NOW() - interval '2 days', 'field.unit.03'),
    ('b2e1d4f3-0007-4d2b-8c22-000000000007', 5, 8.00, 30.20, 85.00, FALSE,
        'Elevated section dry, confirmed as detour route.',
        NOW() - interval '35 minutes', 'field.unit.07'),
    ('b2e1d4f3-0008-4d2b-8c22-000000000008', 6, 54.00, 6.30, 19.70, FALSE,
        'Light rain, crossing clear. Model over-predicted after a dry week.',
        NOW() - interval '21 days', 'ops.desk.alpha')
ON CONFLICT (verification_id) DO NOTHING;

COMMIT;
