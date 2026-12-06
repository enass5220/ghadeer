import type { FeatureCollection, Point } from 'geojson'

const BASE = import.meta.env.VITE_API_BASE_URL ?? '/api'

export type Severity = 1 | 2 | 3
export type Clearance = 1 | 2 | 3

export interface HazardProps {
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

export type Hazards = FeatureCollection<Point, HazardProps>

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`)
  return res.json() as Promise<T>
}

export function fetchHazards(clearance: Clearance, near?: [number, number]): Promise<Hazards> {
  const q = new URLSearchParams({ vehicle_clearance: String(clearance) })
  if (near) {
    q.set('lon', String(near[0]))
    q.set('lat', String(near[1]))
    q.set('radius_m', '15000')
  }
  return fetch(`${BASE}/reports/active?${q}`).then((r) => json<Hazards>(r))
}

export function submitReport(lonLat: [number, number], severity: Severity, clearance: Clearance) {
  return fetch(`${BASE}/reports`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      lon: lonLat[0],
      lat: lonLat[1],
      severity_level: severity,
      vehicle_clearance_min: clearance,
    }),
  }).then((r) => json<HazardProps>(r))
}

export function voteReport(reportId: string, confirm: boolean) {
  return fetch(`${BASE}/reports/${reportId}/vote`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ confirm }),
  }).then((r) => json<HazardProps>(r))
}
