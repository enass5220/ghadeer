import type { SourceType } from './api'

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
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return 'never'
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  if (m < 60) return `${m} min ago`
  if (m < 48 * 60) return `${Math.round(m / 60)} h ago`
  return `${Math.round(m / 1440)} d ago`
}

export const pct = (p: number) => `${Math.round(p * 100)}%`

/** Machine-generated reports nobody has confirmed: these go to the verification queue. */
export const isUnconfirmedMachine = (p: { source_type: SourceType; confirmations_count: number }) =>
  (p.source_type === 'traffic_anomaly' || p.source_type === 'ai_prediction') && p.confirmations_count === 0
