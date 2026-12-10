import type { FeatureCollection, LineString, Point } from 'geojson'

// e.g. https://floodguard-api.onrender.com/api in production; same-origin /api in dev.
const BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '')
const KEY_STORAGE = 'fg.adminKey'

export type SourceType = 'crowd_report' | 'traffic_anomaly' | 'historical_basin' | 'ai_prediction' | 'external_feed'

export interface SegmentProps {
  segment_id: number
  road_name: string | null
  min_elevation: number | null
  max_elevation: number | null
  baseline_speed_kmh?: number
  basin_risk_score: number
  ai_flood_probability: number
  forecast_flood_probability?: number
  forecast_peak_at?: string | null
  /** Times this road flooded (operator checks and retired flood spots): a known flood spot when > 0. */
  known_flood_count?: number
  last_verified_at?: string | null
}

/** A road with a flood spot nobody has confirmed for 12+ hours: is it still flooded? */
export interface RecheckProps extends SegmentProps {
  /** Last time an operator saw water here; null if only drivers or Mawasim reported it. */
  field_verified_at: string | null
  /** Latest sighting by anyone. */
  last_seen_at: string
  /** Highest "still there" percentage among the road's spots. */
  still_there: number
  severity_level: 1 | 2 | 3
  active_reports: number
}

/** A road on the field-check list: its risk now or in the next 24 h, worst first. */
export interface FieldCheckProps extends SegmentProps {
  risk: number
  forecast_flood_probability: number
  forecast_peak_at: string | null
  last_verified_flooded: boolean | null
}

export interface ForecastStatus {
  fetched_at: string
  horizon_hours: number
  total_mm: number
  peak_1h_mm: number
  peak_rain_at: string | null
  first_rain_at: string | null
  wet_hours: number
  segments_scored: number
  is_stale: boolean
}

export interface ReportProps {
  report_id: string
  segment_id: number | null
  severity_level: 1 | 2 | 3
  vehicle_clearance_min: 1 | 2 | 3
  /** "Still there" percentage: fades slowly to 20% while nobody confirms it, never to 0. */
  confidence_score: number
  source_type: SourceType
  confirmations_count: number
  denials_count: number
  created_at: string
  last_confirmed_at: string
  /** Latest sighting by a driver, Mawasim or an operator. */
  last_seen_at?: string | null
  /** Place name and map link of a report pulled from Mawasim. */
  external_place?: string | null
  external_url?: string | null
  /** OpenStreetMap street name at the pin (also for pins off the imported road network). */
  road_name?: string | null
}

/** A place people reported or operators confirmed flooded, kept after its reports are cleared. */
export interface KnownSpotProps {
  spot_id: string
  segment_id: number | null
  road_name: string | null
  max_severity: 1 | 2 | 3
  times_reported: number
  times_confirmed_flooded: number
  last_reported_at: string
  last_confirmed_flooded_at: string | null
  last_flooded_at: string
  created_at: string
  notes?: string | null
  distance_to_coast_km: number | null
  near_lowland_or_sabkha: boolean | null
  is_underpass_or_ford: boolean | null
  /** Water on the live map here right now. */
  active_now: boolean
}

export interface Verification {
  verification_id: string
  segment_id: number | null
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
  precipitation_24h_mm: number | null
  rain_mm_h: number | null
  soil_moisture_m3m3: number | null
  wind_speed_10m_kmh?: number | null
  wind_direction_10m_deg?: number | null
  is_raining: boolean
  is_stale: boolean
}

export interface ModelInfo {
  loaded: boolean
  trained_at: string | null
  training_samples_count: number | null
  real_samples_count: number | null
  real_positive_count?: number | null
  crowd_report_samples_count?: number | null
  hard_negative_samples_count?: number | null
  terrain_prototype_count?: number | null
  f1_score: number | null
  precision: number | null
  recall: number | null
  error: string | null
}

export interface Stats {
  rainfall_mm_h: number | null
  active_hazards: number
  unverified_ai_alerts: number
  ground_truth_samples: number
  samples_ready_for_training: number
}

export type Segments = FeatureCollection<LineString, SegmentProps>
export type Reports = FeatureCollection<Point, ReportProps>
export type FieldChecks = FeatureCollection<LineString, FieldCheckProps>
export type Rechecks = FeatureCollection<LineString, RecheckProps>
export type KnownSpots = FeatureCollection<Point, KnownSpotProps>

export interface Overview {
  weather: WeatherStatus | null
  is_raining: boolean
  stats: Stats
  active_reports: Reports
  traffic_anomalies: Reports
  high_probability_segments: Segments
  needs_verification_segments: Segments
  forecast: ForecastStatus | null
  field_check_segments: FieldChecks
  recheck_segments: Rechecks
  /** Every known flood spot, cleared or not (reference layer). Absent from older backends. */
  known_spots?: KnownSpots
  recent_verifications: Verification[]
  model: ModelInfo
}

export interface FieldVerify {
  segment_id: number
  report_id?: string | null
  actual_verified_state: boolean
  severity_level?: 1 | 2 | 3
  admin_notes?: string | null
  verified_by?: string | null
}

export interface RetrainResult {
  model: ModelInfo
  segments_rescored: number
  log_tail: string
}

export class UnauthorizedError extends Error {}

export const adminKey = {
  get: () => sessionStorage.getItem(KEY_STORAGE) ?? '',
  set: (k: string) => sessionStorage.setItem(KEY_STORAGE, k),
  clear: () => sessionStorage.removeItem(KEY_STORAGE),
}

async function json<T>(res: Response): Promise<T> {
  if (res.status === 401) throw new UnauthorizedError('Access key rejected')
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail ?? detail
    } catch {
      /* not JSON */
    }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return res.json() as Promise<T>
}

function admin<T>(path: string, init: RequestInit = {}): Promise<T> {
  return fetch(`${BASE}/admin${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', 'X-Admin-Key': adminKey.get(), ...init.headers },
  }).then((r) => json<T>(r))
}

export const api = {
  segments: () => fetch(`${BASE}/segments`).then((r) => json<Segments>(r)),
  overview: () => admin<Overview>('/overview'),
  model: () => admin<ModelInfo>('/model'),
  verifications: (offset = 0, limit = 25) =>
    admin<{ items: Verification[]; total: number }>(`/verifications?limit=${limit}&offset=${offset}`),
  fieldVerify: (body: FieldVerify) => admin<unknown>('/field-verify', { method: 'POST', body: JSON.stringify(body) }),
  closeReport: (id: string) => admin<ReportProps>(`/reports/${id}/close`, { method: 'POST' }),
  retrain: () => admin<RetrainResult>('/retrain-model', { method: 'POST' }),
  refreshForecast: () => admin<ForecastStatus>('/forecast/refresh', { method: 'POST' }),
}
