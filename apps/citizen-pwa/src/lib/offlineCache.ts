import type { HazardResponse, RoadSegments, SegmentHazard } from './api'

/**
 * Last-known data kept in localStorage so geofence warnings keep working when the
 * network drops mid-storm. (The service worker separately caches tiles and the app shell.)
 */

const HAZARDS_KEY = 'fg.hazards.v1'
const BASINS_KEY = 'fg.basins.v1'

/** Basin scores above this are the chronic basins the backend flags while raining. */
export const CHRONIC_BASIN_ABOVE = 75

export interface Cached<T> {
  savedAt: number
  data: T
}

function save<T>(key: string, data: T): void {
  try {
    localStorage.setItem(key, JSON.stringify({ savedAt: Date.now(), data } satisfies Cached<T>))
  } catch {
    // storage full or disabled: offline fallback just won't be available
  }
}

function load<T>(key: string): Cached<T> | null {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as Cached<T>) : null
  } catch {
    return null
  }
}

export const saveHazards = (h: HazardResponse) => save(HAZARDS_KEY, h)
export const loadHazards = () => load<HazardResponse>(HAZARDS_KEY)

/**
 * Keep only the chronic basins and known flood spots (roads an operator confirmed flooded)
 * from the road network, already shaped as hazards.
 */
export function toChronicBasins(segments: RoadSegments): SegmentHazard[] {
  return segments.features
    .filter((f) => f.properties.basin_risk_score > CHRONIC_BASIN_ABOVE || (f.properties.known_flood_count ?? 0) > 0)
    .map((f) => ({
      type: 'Feature',
      geometry: f.geometry,
      properties: {
        hazard_type: 'segment_risk',
        segment_id: f.properties.segment_id,
        road_name: f.properties.road_name,
        basin_risk_score: f.properties.basin_risk_score,
        ai_flood_probability: f.properties.ai_flood_probability,
        risk_reason: f.properties.basin_risk_score > CHRONIC_BASIN_ABOVE ? 'basin' : 'known_flood',
        known_flood_count: f.properties.known_flood_count ?? 0,
      },
    }))
}

export const saveBasins = (b: SegmentHazard[]) => save(BASINS_KEY, b)
export const loadBasins = () => load<SegmentHazard[]>(BASINS_KEY)

/**
 * Offline view: the last hazard response, plus chronic basins when it was last known to
 * be raining (online, the backend only adds them while it rains; offline we stay cautious
 * in a storm).
 */
export function offlineHazards(
  last: Cached<HazardResponse> | null,
  basins: Cached<SegmentHazard[]> | null,
): HazardResponse | null {
  if (!last && !basins) return null
  const raining = last?.data.is_raining ?? true
  const features = [...(last?.data.features ?? [])]
  if (raining && basins) {
    const present = new Set(
      features.filter((f) => f.properties.hazard_type === 'segment_risk').map((f) => f.properties.segment_id),
    )
    features.push(...basins.data.filter((b) => !present.has(b.properties.segment_id)))
  }
  return { type: 'FeatureCollection', features, is_raining: raining }
}
