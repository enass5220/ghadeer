import type { FeatureCollection, LineString, Point } from 'geojson'

const BASE = import.meta.env.VITE_API_BASE_URL ?? '/api'
const KEY_STORAGE = 'fg.adminKey'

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
  report_id: string | null
  predicted_risk_score: number | null
  precipitation_1h_mm: number | null
  precipitation_24h_mm: number | null
  actual_verified_state: boolean
  admin_notes: string | null
  verified_by: string | null
  verified_at: string
  ready_for_training: boolean
}

export interface WeatherStatus {
  observed_at: string
  precipitation_mm_h: number
  rain_mm_h: number | null
  soil_moisture_m3m3: number | null
  is_raining: boolean
  is_stale: boolean
}

export interface Overview {
  weather: WeatherStatus | null
  is_raining: boolean
  active_reports: FeatureCollection<Point, ReportProps>
  traffic_anomalies: FeatureCollection<Point, ReportProps>
  high_probability_segments: FeatureCollection<LineString, SegmentProps>
  recent_verifications: Verification[]
}

export interface FieldVerify {
  segment_id: number
  report_id?: string | null
  actual_verified_state: boolean
  precipitation_1h_mm?: number | null
  precipitation_24h_mm?: number | null
  admin_notes?: string | null
  verified_by?: string | null
}

export class UnauthorizedError extends Error {}

export const adminKey = {
  get: () => sessionStorage.getItem(KEY_STORAGE) ?? '',
  set: (k: string) => sessionStorage.setItem(KEY_STORAGE, k),
  clear: () => sessionStorage.removeItem(KEY_STORAGE),
}

async function json<T>(res: Response): Promise<T> {
  if (res.status === 401) throw new UnauthorizedError('Admin key rejected')
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`)
  return res.json() as Promise<T>
}

const adminHeaders = () => ({ 'Content-Type': 'application/json', 'X-Admin-Key': adminKey.get() })

export const api = {
  segments: () =>
    fetch(`${BASE}/segments`).then((r) => json<FeatureCollection<LineString, SegmentProps>>(r)),
  overview: () => fetch(`${BASE}/admin/overview`, { headers: adminHeaders() }).then((r) => json<Overview>(r)),
  fieldVerify: (body: FieldVerify) =>
    fetch(`${BASE}/admin/field-verify`, {
      method: 'POST',
      headers: adminHeaders(),
      body: JSON.stringify(body),
    }).then((r) => json<unknown>(r)),
}
