import type { ForecastStatus, ModelInfo, SourceType } from './api'

export const SEVERITY = {
  1: { label: 'Shallow', color: '#eab308' },
  2: { label: 'Curb-high / Deep', color: '#f97316' },
  3: { label: 'Impassable', color: '#dc2626' },
} as const

export const SOURCE_LABEL: Record<SourceType, string> = {
  crowd_report: 'Crowd',
  traffic_anomaly: 'Traffic anomaly',
  historical_basin: 'Chronic basin',
  ai_prediction: 'AI forecast',
  external_feed: 'Mawasim',
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return 'never'
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  if (m < 60) return `${m} min ago`
  if (m < 48 * 60) return `${Math.round(m / 60)} h ago`
  return `${Math.round(m / 1440)} d ago`
}

/** What the model learned from, e.g. "18 citizen reports · 72 dry roads · 0 field checks". */
export function trainingMix(m: ModelInfo): string {
  const reports = m.crowd_report_samples_count ?? 0
  const dry = m.hard_negative_samples_count ?? 0
  const checks = Math.max(0, (m.real_samples_count ?? 0) - reports - dry)
  return `${reports} citizen reports · ${dry} dry roads · ${checks} field checks`
}

/** The toast shown after a retrain. */
export function retrainSummary(m: ModelInfo, rescored: number): string {
  const f1 = m.f1_score !== null ? m.f1_score.toFixed(2) : 'n/a'
  const profiles = m.terrain_prototype_count
    ? ` Learned ${m.terrain_prototype_count} flooded road profiles: look-alike roads are flagged in rain.`
    : ' No real floods to learn road profiles from yet.'
  return (
    `Model retrained on ${m.training_samples_count ?? '?'} samples (${trainingMix(m)}). F1 ${f1}.` +
    profiles +
    (rescored ? ` ${rescored} roads rescored.` : '')
  )
}

export const pct = (p: number) => `${Math.round(p * 100)}%`

/** Local clock time, e.g. "14:00". */
export const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

/** When a forecast hour is, relative to now: "now", "in 3 h", "2 h ago". */
export function untilLabel(iso: string): string {
  const h = Math.round((new Date(iso).getTime() - Date.now()) / 3_600_000)
  if (h === 0) return 'now'
  return h > 0 ? `in ${h} h` : `${-h} h ago`
}

/** Hours a forecast score stays valid after its worst hour (backend FORECAST_GRACE_HOURS). */
export const FORECAST_GRACE_HOURS = 2
/** Field-check list floor (backend FIELD_CHECK_FROM). */
export const FIELD_CHECK_FROM = 0.15

/** The road's forecast score if its worst hour is still ahead (or just passed), else 0. */
export function validForecast(p: { forecast_flood_probability?: number; forecast_peak_at?: string | null }): number {
  if (!p.forecast_peak_at || !p.forecast_flood_probability) return 0
  const graceEnd = new Date(p.forecast_peak_at).getTime() + FORECAST_GRACE_HOURS * 3_600_000
  return graceEnd > Date.now() ? p.forecast_flood_probability : 0
}

/** One-line summary of the latest forecast, for the field-check banner. */
export function forecastLine(f: ForecastStatus | null): string {
  if (!f) return 'No rain forecast yet. It is fetched when the server wakes up.'
  if (f.wet_hours === 0 || f.total_mm === 0) return `No rain forecast in the next ${f.horizon_hours} h.`
  const peak = f.peak_rain_at ? `, heaviest ${f.peak_1h_mm.toFixed(1)} mm/h at ${clock(f.peak_rain_at)}` : ''
  const first = f.first_rain_at ? ` Rain from ${clock(f.first_rain_at)} (${untilLabel(f.first_rain_at)}).` : ''
  return `${f.total_mm.toFixed(1)} mm of rain forecast in the next ${f.horizon_hours} h${peak}.${first}`
}

/** Machine-generated reports nobody has confirmed: these go to the verification queue. */
export const isUnconfirmedMachine = (p: { source_type: SourceType; confirmations_count: number }) =>
  (p.source_type === 'traffic_anomaly' || p.source_type === 'ai_prediction') && p.confirmations_count === 0
