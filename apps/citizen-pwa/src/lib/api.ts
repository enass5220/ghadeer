import type { Feature, FeatureCollection, LineString, Point } from 'geojson'

const BASE = import.meta.env.VITE_API_BASE_URL ?? '/api'

export type Severity = 1 | 2 | 3
export type Clearance = 1 | 2 | 3

export interface ReportHazardProps {
  hazard_type: 'report'
  report_id: string
  segment_id: number | null
  severity_level: Severity
  vehicle_clearance_min: Clearance
  confidence_score: number
  source_type: 'crowd_report' | 'traffic_anomaly' | 'historical_basin' | 'ai_prediction'
  confirmations_count: number
  denials_count: number
  last_confirmed_at: string
}

/** A road segment flagged as risky while it rains (deep basin or high AI probability). */
export interface SegmentHazardProps {
  hazard_type: 'segment_risk'
  segment_id: number
  road_name: string | null
  basin_risk_score: number
  ai_flood_probability: number
  risk_reason: 'basin' | 'ai'
}

export type ReportHazard = Feature<Point, ReportHazardProps>
export type SegmentHazard = Feature<LineString, SegmentHazardProps>
export type Hazards = FeatureCollection<Point | LineString, ReportHazardProps | SegmentHazardProps> & {
  is_raining?: boolean
}

export const isReport = (f: Hazards['features'][number]): f is ReportHazard =>
  f.properties.hazard_type === 'report'

export const isSegment = (f: Hazards['features'][number]): f is SegmentHazard =>
  f.properties.hazard_type === 'segment_risk'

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

export function fetchHazards(tier: Clearance): Promise<Hazards> {
  return fetch(`${BASE}/hazards/active?vehicle_tier=${tier}`).then((r) => json<Hazards>(r))
}

export function submitReport([lng, lat]: [number, number], severity: Severity) {
  return post('/reports', { lat, lng, severity_level: severity }).then((r) => json<ReportHazardProps>(r))
}

export function verifyReport(reportId: string, action: 'confirm' | 'deny') {
  return post(`/reports/${reportId}/verify`, { action }).then((r) => json<ReportHazardProps>(r))
}

/** Anonymous speed ping: position and speed only, no identifiers. */
export function sendTelemetry([lng, lat]: [number, number], speedKmh: number) {
  return post('/telemetry', { lat, lng, speed_kmh: speedKmh }).catch(() => undefined)
}
