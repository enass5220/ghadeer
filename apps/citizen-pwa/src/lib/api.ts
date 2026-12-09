import type { Feature, FeatureCollection, LineString, Point } from 'geojson'

// e.g. https://floodguard-api.onrender.com/api in production; same-origin /api in dev.
const BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '')

export type Severity = 1 | 2 | 3
export type Tier = 1 | 2 | 3
export type SourceType = 'crowd_report' | 'traffic_anomaly' | 'historical_basin' | 'ai_prediction' | 'external_feed'

export interface ReportHazardProps {
  hazard_type: 'report'
  report_id: string
  segment_id: number | null
  severity_level: Severity
  vehicle_clearance_min: Tier
  /** "Still there" percentage: fades slowly to 20% while nobody confirms it, never to 0. */
  confidence_score: number
  source_type: SourceType
  confirmations_count: number
  denials_count: number
  last_confirmed_at: string
  /** Latest sighting by a driver, Mawasim or an operator. */
  last_seen_at?: string | null
}

/**
 * A road segment flagged as risky: while it rains, a chronic basin or a high AI probability;
 * at any time, a high AI forecast for the next 24 hours ("possible flooding").
 */
export interface SegmentHazardProps {
  hazard_type: 'segment_risk'
  segment_id: number
  road_name: string | null
  basin_risk_score: number
  ai_flood_probability: number
  forecast_flood_probability?: number
  /** The forecast hour this road is most at risk (risk_reason 'forecast'). */
  forecast_peak_at?: string | null
  /** known_flood: this road has flooded before (an operator's check, or a past flood spot). */
  risk_reason: 'basin' | 'known_flood' | 'ai' | 'forecast'
  known_flood_count?: number
}

export type ReportHazard = Feature<Point, ReportHazardProps>
export type SegmentHazard = Feature<LineString, SegmentHazardProps>
export type Hazard = ReportHazard | SegmentHazard
export interface HazardResponse {
  type: 'FeatureCollection'
  features: Hazard[]
  is_raining: boolean
}

export interface RoadSegmentProps {
  segment_id: number
  road_name: string | null
  basin_risk_score: number
  ai_flood_probability: number
  known_flood_count?: number
}
export type RoadSegments = FeatureCollection<LineString, RoadSegmentProps>

export const isReport = (f: Hazard): f is ReportHazard => f.properties.hazard_type === 'report'
export const isSegment = (f: Hazard): f is SegmentHazard => f.properties.hazard_type === 'segment_risk'

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`)
  return res.json() as Promise<T>
}

const post = (path: string, body: unknown) =>
  fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

/** Every active hazard. Tier filtering happens client-side so passable ones can still be shown. */
export function fetchHazards(): Promise<HazardResponse> {
  return fetch(`${BASE}/hazards/active`).then((r) => json<HazardResponse>(r))
}

/** The road network; the app keeps the chronic basins from it for offline warnings. */
export function fetchSegments(): Promise<RoadSegments> {
  return fetch(`${BASE}/segments`).then((r) => json<RoadSegments>(r))
}

/** A place drivers reported or operators confirmed flooded, kept after the water is gone. */
export interface KnownSpotProps {
  spot_id: string
  segment_id: number | null
  road_name: string | null
  max_severity: Severity
  times_reported: number
  times_confirmed_flooded: number
  last_flooded_at: string
  /** Water on the live map here right now. */
  active_now: boolean
}
export type KnownSpots = FeatureCollection<Point, KnownSpotProps>

/** Past flood spots, for the optional "past floods" reference layer (not used for warnings). */
export function fetchKnownSpots(): Promise<KnownSpots> {
  return fetch(`${BASE}/hazards/known-spots`).then((r) => json<KnownSpots>(r))
}

export function submitReport([lng, lat]: [number, number], severity: Severity) {
  return post('/reports', { lat, lng, severity_level: severity }).then((r) => json<ReportHazardProps>(r))
}

export function verifyReport(reportId: string, action: 'confirm' | 'deny') {
  return post(`/reports/${reportId}/verify`, { action }).then((r) => json<ReportHazardProps & { is_active: boolean }>(r))
}

/** Anonymous speed ping: position and speed only, no identifiers. Failures are ignored. */
export function sendTelemetry([lng, lat]: [number, number], speedKmh: number): Promise<void> {
  return post('/telemetry', { lat, lng, speed_kmh: Math.round(speedKmh * 10) / 10 })
    .then(() => undefined)
    .catch(() => undefined)
}
