import { describe, expect, it } from 'vitest'
import type { HazardResponse, ReportHazard, SegmentHazard } from '../api'
import { bearingDeg, haversineM, nearestPointOnLine } from '../geo'
import { colorOf, isAhead, isUnsafe, nextWarning, spokenDistance, warningText } from '../hazards'
import { offlineHazards, toChronicBasins } from '../offlineCache'

const ME: [number, number] = [15.0925, 32.3754]
// ~0.0036 deg latitude ≈ 400 m north
const north = (m: number): [number, number] => [ME[0], ME[1] + m / 111_195]
const south = (m: number): [number, number] => [ME[0], ME[1] - m / 111_195]

function report(id: string, at: [number, number], severity: 1 | 2 | 3, clearance = severity): ReportHazard {
  return {
    type: 'Feature',
    geometry: { type: 'Point', coordinates: at },
    properties: {
      hazard_type: 'report',
      report_id: id,
      segment_id: 1,
      severity_level: severity,
      vehicle_clearance_min: clearance as 1 | 2 | 3,
      confidence_score: 75,
      source_type: 'crowd_report',
      confirmations_count: 1,
      denials_count: 0,
      last_confirmed_at: new Date().toISOString(),
    },
  }
}

const basin: SegmentHazard = {
  type: 'Feature',
  geometry: { type: 'LineString', coordinates: [[15.0915, 32.3784], [15.0935, 32.3784]] },
  properties: {
    hazard_type: 'segment_risk',
    segment_id: 9,
    road_name: 'Coastal Highway underpass',
    basin_risk_score: 94,
    ai_flood_probability: 0.8,
    risk_reason: 'basin',
  },
}

describe('sedan safety', () => {
  it('treats every driver as a sedan: deep and impassable water and risky roads are unsafe', () => {
    expect(isUnsafe(report('a', ME, 1))).toBe(false)
    expect(isUnsafe(report('b', ME, 2))).toBe(true)
    expect(isUnsafe(report('c', ME, 3))).toBe(true)
    expect(isUnsafe(basin)).toBe(true)
  })
})

describe('color filter', () => {
  const ai = (forecast_risk: number, now_risk = 0) => ({
    hazard_type: 'ai_risk' as const,
    segment_id: 1,
    road_name: null,
    forecast_risk,
    forecast_peak_at: null,
    now_risk,
    confirmed: false,
  })

  it('colors reports by severity and unconfirmed machine signals purple', () => {
    expect(colorOf(report('a', ME, 1).properties)).toBe('yellow')
    expect(colorOf(report('c', ME, 3).properties)).toBe('red')
    const anomaly = report('t', ME, 2)
    anomaly.properties = { ...anomaly.properties, source_type: 'traffic_anomaly', confirmations_count: 0 }
    expect(colorOf(anomaly.properties)).toBe('purple')
  })

  it('colors AI risk roads by their higher risk, forecast or now', () => {
    expect(colorOf(ai(0.2))).toBe('yellow')
    expect(colorOf(ai(0.1, 0.5))).toBe('orange')
    expect(colorOf(ai(0.75))).toBe('red')
  })
})

describe('geometry', () => {
  it('measures distance and bearing', () => {
    expect(haversineM(ME, north(400))).toBeCloseTo(400, 0)
    expect(bearingDeg(ME, north(400))).toBeCloseTo(0, 3)
    expect(bearingDeg(ME, south(400))).toBeCloseTo(180, 3)
  })

  it('finds the nearest point on a line', () => {
    const q = nearestPointOnLine(ME, basin.geometry.coordinates as [number, number][])
    expect(q[0]).toBeCloseTo(ME[0], 6)
    expect(q[1]).toBeCloseTo(32.3784, 6)
  })

  it('treats hazards behind the driver as not ahead', () => {
    expect(isAhead(ME, north(300), 0, 300)).toBe(true)
    expect(isAhead(ME, south(300), 0, 300)).toBe(false)
    expect(isAhead(ME, south(300), null, 300)).toBe(true) // no heading: be cautious
    expect(isAhead(ME, south(30), 0, 30)).toBe(true) // too close to trust bearing
  })
})

describe('geofence warnings', () => {
  const deep = report('deep', north(380), 2)
  const shallow = report('shallow', north(100), 1)
  const behind = report('behind', south(200), 3)
  const far = report('far', north(900), 3)

  it('warns about the nearest unsafe hazard ahead within 400 m', () => {
    const w = nextWarning([deep, shallow, behind, far], ME, 0, new Set())
    expect(w?.id).toBe('deep')
    expect(warningText(w!)).toBe('Warning: Deep flood hazard reported 400 meters ahead. Use caution or reroute.')
  })

  it('skips hazards already warned about and shallow water a sedan can pass', () => {
    expect(nextWarning([deep, shallow], ME, 0, new Set(['deep']))).toBeNull()
  })

  it('warns about chronic basin segments', () => {
    const w = nextWarning([basin], ME, 0, new Set())
    expect(w?.id).toBe('segment-9')
    expect(warningText(w!)).toContain('Coastal Highway underpass')
  })

  it('words AI forecast segments as possible flooding', () => {
    const forecast: SegmentHazard = {
      ...basin,
      properties: { ...basin.properties, segment_id: 10, risk_reason: 'forecast', forecast_flood_probability: 0.8 },
    }
    const w = nextWarning([forecast], ME, 0, new Set())
    expect(w?.id).toBe('segment-10')
    expect(warningText(w!)).toBe('Caution: possible flooding forecast on Coastal Highway underpass 350 meters ahead.')
  })

  it('rounds spoken distances to 50 m', () => {
    expect(spokenDistance(12)).toBe(50)
    expect(spokenDistance(376)).toBe(400)
  })
})

describe('offline fallback', () => {
  const basins = {
    savedAt: 1,
    data: toChronicBasins({
      type: 'FeatureCollection',
      features: [
        { ...basin, properties: { segment_id: 9, road_name: 'Main', basin_risk_score: 94, ai_flood_probability: 0.8 } },
        { ...basin, properties: { segment_id: 4, road_name: 'Flat', basin_risk_score: 12, ai_flood_probability: 0 } },
      ],
    }),
  }
  const last = (raining: boolean): { savedAt: number; data: HazardResponse } => ({
    savedAt: 2,
    data: { type: 'FeatureCollection', features: [report('r', ME, 2)], is_raining: raining },
  })

  it('keeps only chronic basins (score > 75)', () => {
    expect(basins.data.map((b) => b.properties.segment_id)).toEqual([9])
  })

  it('adds chronic basins to the cached hazards when it was raining', () => {
    expect(offlineHazards(last(true), basins)?.features).toHaveLength(2)
    expect(offlineHazards(last(false), basins)?.features).toHaveLength(1)
  })

  it('does not duplicate a basin already in the cached response', () => {
    const withBasin = last(true)
    withBasin.data.features.push(basin)
    expect(offlineHazards(withBasin, basins)?.features).toHaveLength(2)
  })

  it('falls back to basins alone when nothing else was cached', () => {
    expect(offlineHazards(null, basins)?.features).toHaveLength(1)
    expect(offlineHazards(null, null)).toBeNull()
  })
})
