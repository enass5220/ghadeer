import type { Feature, FeatureCollection, LineString, Point } from 'geojson'

// e.g. https://floodguard-api.onrender.com/api in production; same-origin /api in dev.
const BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '')

export type Severity = 1 | 2 | 3
export type SourceType = 'crowd_report' | 'traffic_anomaly' | 'historical_basin' | 'ai_prediction' | 'external_feed'

export interface ReportHazardProps {
  hazard_type: 'report'
  report_id: string
  segment_id: number | null
  severity_level: Severity
  /** Lowest vehicle tier that can pass (1 sedan); the app treats every driver as a sedan. */
  vehicle_clearance_min: number
  /** "Still there" percentage: fades slowly to 20% while nobody confirms it, never to 0. */
  confidence_score: number
  source_type: SourceType
  confirmations_count: number
  denials_count: number
  last_confirmed_at: string
  /** Latest sighting by a driver, Mawasim or an operator. */
  last_seen_at?: string | null
  /** OpenStreetMap street name at the pin (Arabic first), when one is known. */
  road_name?: string | null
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

/**
 * The AI's flood risk on a road (GET /hazards/ai-risk): next-24 h forecast, live risk while
 * it rains, and confirmed when people report water there now.
 */
export interface AiRiskProps {
  hazard_type: 'ai_risk'
  segment_id: number
  road_name: string | null
  forecast_risk: number
  forecast_peak_at: string | null
  now_risk: number
  confirmed: boolean
}
export type AiRisk = Feature<LineString, AiRiskProps>
export interface AiRiskResponse {
  type: 'FeatureCollection'
  features: AiRisk[]
  is_raining: boolean
}

export const isAiRisk = (f: Hazard | AiRisk): f is AiRisk => f.properties.hazard_type === 'ai_risk'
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

/** Every active hazard, passable ones included (drawn smaller). */
export function fetchHazards(): Promise<HazardResponse> {
  return fetch(`${BASE}/hazards/active`).then((r) => json<HazardResponse>(r))
}

export function fetchAiRisk(): Promise<AiRiskResponse> {
  return fetch(`${BASE}/hazards/ai-risk`).then((r) => json<AiRiskResponse>(r))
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

/** segmentId: the AI-flagged road being confirmed; linked when the pin is on it. */
export function submitReport([lng, lat]: [number, number], severity: Severity, segmentId?: number) {
  return post('/reports', { lat, lng, severity_level: severity, segment_id: segmentId }).then((r) =>
    json<ReportHazardProps>(r),
  )
}

export interface StreetName {
  road_name: string | null
  /** osm_road: the imported road network; nominatim: OpenStreetMap's reverse geocoder. */
  source: 'osm_road' | 'nominatim' | null
}

/** The OpenStreetMap street name at a point (free; never Google). */
export function fetchStreetName([lng, lat]: [number, number], signal?: AbortSignal): Promise<StreetName> {
  const q = new URLSearchParams({ lat: lat.toFixed(6), lng: lng.toFixed(6) })
  return fetch(`${BASE}/reports/street-name?${q}`, { signal }).then((r) => json<StreetName>(r))
}

/** confirm: still flooded · dry: the water is gone · deny: it was never flooded. */
export type Verdict = 'confirm' | 'dry' | 'deny'

export function verifyReport(reportId: string, action: Verdict) {
  return post(`/reports/${reportId}/verify`, { action }).then((r) => json<ReportHazardProps & { is_active: boolean }>(r))
}

/** A driver's answer on an AI-flagged road with no report. Feeds the model's training. */
export function sendAiFeedback(segmentId: number, action: 'dry' | 'deny') {
  return post(`/segments/${segmentId}/feedback`, { action }).then((r) => json<{ feedback_id: string }>(r))
}

/** Anonymous speed ping: position and speed only, no identifiers. Failures are ignored. */
export function sendTelemetry([lng, lat]: [number, number], speedKmh: number): Promise<void> {
  return post('/telemetry', { lat, lng, speed_kmh: Math.round(speedKmh * 10) / 10 })
    .then(() => undefined)
    .catch(() => undefined)
}
