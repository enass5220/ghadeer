import type { ModelInfo, SourceType } from './api'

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

/** Machine-generated reports nobody has confirmed: these go to the verification queue. */
export const isUnconfirmedMachine = (p: { source_type: SourceType; confirmations_count: number }) =>
  (p.source_type === 'traffic_anomaly' || p.source_type === 'ai_prediction') && p.confirmations_count === 0
