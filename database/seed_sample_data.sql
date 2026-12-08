-- =============================================================================
-- FloodGuard :: seed_sample_data.sql
-- -----------------------------------------------------------------------------
-- Sample data for local development and demos. Run AFTER all migrations
-- (001, 002, ...). Safe to re-run: fixed ids with
-- ON CONFLICT DO NOTHING, and telemetry only inserted when absent.
--
-- Setting: a few roads around Misrata, Libya (Mediterranean coast, ~5-20 m above sea
-- level). Winter cloudbursts overwhelm drainage, so underpasses, wadi crossings and the
-- low seafront pond quickly. Road names, coordinates and elevations are illustrative
-- placements for testing, not surveyed values or a record of real flood events.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- Road segments
-- -----------------------------------------------------------------------------
INSERT INTO road_segments (
    segment_id, road_name, geom, elevation_profile,
    min_elevation, max_elevation, baseline_speed_kmh, basin_risk_score, ai_flood_probability
) VALUES
-- 1. Steep underpass basin: the coastal highway dips ~5.7 m under the Airport Road junction.
(1, 'Coastal Highway underpass (Airport Road junction)',
    ST_GeomFromText('LINESTRING(15.06900 32.35670, 15.07000 32.35600, 15.07100 32.35530)', 4326),
    '[{"dist_m":0,"elevation_m":12.40},{"dist_m":50,"elevation_m":10.70},{"dist_m":90,"elevation_m":8.60},
      {"dist_m":122,"elevation_m":6.70},{"dist_m":155,"elevation_m":8.30},{"dist_m":195,"elevation_m":10.40},
      {"dist_m":244,"elevation_m":12.20}]'::jsonb,
    6.70, 12.40, 40.0, 94.50, 0.810),
-- 2. Low seafront road: runoff ponds where it cannot drain to the sea.
(2, 'Corniche Road (seafront section)',
    ST_GeomFromText('LINESTRING(15.10000 32.38500, 15.10600 32.38300, 15.11200 32.38050, 15.11800 32.37800)', 4326),
    '[{"dist_m":0,"elevation_m":3.20},{"dist_m":606,"elevation_m":2.40},{"dist_m":1234,"elevation_m":2.10},
      {"dist_m":1862,"elevation_m":2.90}]'::jsonb,
    2.10, 3.20, 55.0, 68.00, 0.420),
-- 3. Shallow dip at a roundabout.
(3, 'Benghazi Street dip (roundabout)',
    ST_GeomFromText('LINESTRING(15.09800 32.37000, 15.10000 32.36800, 15.10200 32.36600)', 4326),
    '[{"dist_m":0,"elevation_m":9.80},{"dist_m":291,"elevation_m":8.30},{"dist_m":582,"elevation_m":9.50}]'::jsonb,
    8.30, 9.80, 50.0, 52.00, 0.270),
-- 4. Main city-centre thoroughfare, mild risk.
(4, 'Tripoli Street (city centre)',
    ST_GeomFromText('LINESTRING(15.08500 32.37450, 15.09000 32.37520, 15.09500 32.37580)', 4326),
    '[{"dist_m":0,"elevation_m":11.20},{"dist_m":476,"elevation_m":10.90},{"dist_m":950,"elevation_m":11.00}]'::jsonb,
    10.90, 11.20, 50.0, 12.00, 0.040),
-- 5. Raised ring-road section: a safe detour candidate.
(5, 'Ring Road (raised section)',
    ST_GeomFromText('LINESTRING(15.08000 32.36500, 15.08500 32.36400, 15.09000 32.36300)', 4326),
    '[{"dist_m":0,"elevation_m":17.80},{"dist_m":483,"elevation_m":18.40},{"dist_m":965,"elevation_m":18.10}]'::jsonb,
    17.80, 18.40, 60.0, 4.00, 0.010),
-- 6. Wadi ford west of the centre: dry most of the year, a torrent after cloudbursts.
(6, 'Wadi crossing (Zawiyat al-Mahjoub road)',
    ST_GeomFromText('LINESTRING(15.03000 32.39500, 15.03250 32.39400, 15.03500 32.39300)', 4326),
    '[{"dist_m":0,"elevation_m":7.60},{"dist_m":260,"elevation_m":5.40},{"dist_m":519,"elevation_m":7.20}]'::jsonb,
    5.40, 7.60, 45.0, 81.00, 0.740)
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
    -- Seafront: curb-high water, sedans at risk.
    ('a1f0c3e2-0004-4c1a-9b11-000000000004'::uuid, 2::bigint, 0.62, 2::smallint, 2::smallint, 70.00,
        'crowd_report', 5, 1, interval '30 minutes', interval '9 minutes', TRUE),
    -- Roundabout dip: splashing only.
    ('a1f0c3e2-0005-4c1a-9b11-000000000005'::uuid, 3::bigint, 0.49, 1::smallint, 1::smallint, 58.00,
        'crowd_report', 2, 0, interval '20 minutes', interval '15 minutes', TRUE),
    -- Wadi ford: known historical basin.
    ('a1f0c3e2-0006-4c1a-9b11-000000000006'::uuid, 6::bigint, 0.50, 2::smallint, 2::smallint, 66.00,
        'historical_basin', 1, 0, interval '2 hours', interval '2 hours', TRUE),
    -- Stale, debunked report on Tripoli Street (kept for history, no longer active).
    ('a1f0c3e2-0007-4c1a-9b11-000000000007'::uuid, 4::bigint, 0.30, 1::smallint, 1::smallint, 22.00,
        'crowd_report', 1, 6, interval '1 day 3 hours', interval '1 day 3 hours', FALSE)
) AS r(report_id, segment_id, frac, severity_level, vehicle_clearance_min, confidence_score,
       source_type, confirmations_count, denials_count, created_ago, confirmed_ago, is_active)
JOIN road_segments s ON s.segment_id = r.segment_id
ON CONFLICT (report_id) DO NOTHING;

-- -----------------------------------------------------------------------------
-- Telemetry: one sample per segment every 5 minutes for the last hour.
-- The underpass (1) and the wadi crossing (6) show a sharp slowdown,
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
        'Runoff ponded across both lanes of the seafront section. Eastbound closed.',
        NOW() - interval '9 days', 'ops.desk.alpha'),
    ('b2e1d4f3-0004-4d2b-8c22-000000000004', 3, 47.00, 9.80, 31.00, FALSE,
        'Wet pavement only, drains keeping up. False alarm.',
        NOW() - interval '9 days', 'field.unit.07'),
    ('b2e1d4f3-0005-4d2b-8c22-000000000005', 4, 35.00, 12.10, 28.40, FALSE,
        'Crowd report was a broken water main, not stormwater. Cleared.',
        NOW() - interval '1 day 2 hours', 'ops.desk.bravo'),
    ('b2e1d4f3-0006-4d2b-8c22-000000000006', 6, 77.00, 33.60, 88.90, TRUE,
        'Wadi running across the ford at about 0.4 m, impassable for sedans.',
        NOW() - interval '2 days', 'field.unit.03'),
    ('b2e1d4f3-0007-4d2b-8c22-000000000007', 5, 8.00, 30.20, 85.00, FALSE,
        'Raised section dry, confirmed as detour route.',
        NOW() - interval '35 minutes', 'field.unit.07'),
    ('b2e1d4f3-0008-4d2b-8c22-000000000008', 6, 54.00, 6.30, 19.70, FALSE,
        'Light rain, wadi dry. Model over-predicted after a dry week.',
        NOW() - interval '21 days', 'ops.desk.alpha')
ON CONFLICT (verification_id) DO NOTHING;

-- Roads confirmed flooded above are known flood spots (migration 008 does the same for
-- checks that existed when it ran).
UPDATE road_segments s
SET known_flood_count = v.n, known_flood_at = v.last_at
FROM (
    SELECT segment_id, COUNT(*) AS n, MAX(verified_at) AS last_at
    FROM ai_field_verifications
    WHERE actual_verified_state AND segment_id IS NOT NULL
    GROUP BY segment_id
) v
WHERE s.segment_id = v.segment_id AND s.known_flood_count < v.n;

COMMIT;
