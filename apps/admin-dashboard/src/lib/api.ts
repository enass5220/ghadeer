import type { FeatureCollection, LineString, Point } from 'geojson'

const BASE = import.meta.env.VITE_API_BASE_URL ?? '/api'

export interface SegmentProps {
  segment_id: number
  road_name: string | null
  min_elevation: number | null
  max_elevation: number | null
  baseline_speed_kmh: number
  basin_risk_score: number
  ai_flood_probability: number
}

export interface ReportProps {
  report_id: string
  segment_id: number | null
  severity_level: 1 | 2 | 3
  vehicle_clearance_min: 1 | 2 | 3
  confidence_score: number
  source_type: 'crowd_report' | 'traffic_anomaly' | 'historical_basin' | 'ai_prediction'
  confirmations_count: number
  denials_count: number
  created_at: string
  last_confirmed_at: string
}

export interface Verification {
  verification_id: string
  segment_id: number
  predicted_risk_score: number | null
  precipitation_1h_mm: number | null
  precipitation_24h_mm: number | null
  actual_verified_state: boolean
  admin_notes: string | null
  verified_by: string | null
  verified_at: string
}

export type NewVerification = Omit<Verification, 'verification_id' | 'verified_at'>

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`)
  return res.json() as Promise<T>
}

export const api = {
  segments: () =>
    fetch(`${BASE}/segments`).then((r) => json<FeatureCollection<LineString, SegmentProps>>(r)),
  // No vehicle filter: operators see every active hazard.
  reports: () =>
    fetch(`${BASE}/reports/active`).then((r) =>
      json<FeatureCollection<Point, ReportProps>>(r),
    ),
  verifications: () => fetch(`${BASE}/verifications?limit=25`).then((r) => json<Verification[]>(r)),
  verify: (body: NewVerification) =>
    fetch(`${BASE}/verifications`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }).then((r) => json<Verification>(r)),
}
