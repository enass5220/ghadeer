import { type AiRiskProps, type Hazard, type Severity, type SourceType, isReport } from './api'
import { type LngLat, angleDiff, bearingDeg, haversineM, nearestPointOnLine } from './geo'
import { type StringKey, t } from './i18n'

export const SEVERITY: Record<Severity, { label: StringKey; advice: StringKey; spoken: StringKey; color: string }> = {
  1: { label: 'sev1', advice: 'sev1Advice', spoken: 'sev1Spoken', color: '#eab308' },
  2: { label: 'sev2', advice: 'sev2Advice', spoken: 'sev2Spoken', color: '#f97316' },
  3: { label: 'sev3', advice: 'sev3Advice', spoken: 'sev3Spoken', color: '#dc2626' },
}

export const UNCONFIRMED_COLOR = '#a855f7'

export const SOURCE_LABEL: Record<SourceType, StringKey> = {
  crowd_report: 'srcCrowd',
  traffic_anomaly: 'srcTraffic',
  ai_prediction: 'srcAi',
  historical_basin: 'srcBasin',
  external_feed: 'srcMawasim',
}

/** The map's color filter: drivers choose which of these show. */
export type ColorKey = 'yellow' | 'orange' | 'red' | 'purple'
export const COLORS: { key: ColorKey; color: string; label: StringKey }[] = [
  { key: 'yellow', color: SEVERITY[1].color, label: 'colorYellow' },
  { key: 'orange', color: SEVERITY[2].color, label: 'colorOrange' },
  { key: 'red', color: SEVERITY[3].color, label: 'colorRed' },
  { key: 'purple', color: UNCONFIRMED_COLOR, label: 'colorPurple' },
]
const BY_SEVERITY: Record<Severity, ColorKey> = { 1: 'yellow', 2: 'orange', 3: 'red' }

/** AI risk at or above this is high (red); the drivers' warning feed starts here too. */
export const AI_HIGH = 0.7
export const AI_MEDIUM = 0.4

export const aiRiskOf = (p: AiRiskProps) => Math.max(p.forecast_risk, p.now_risk)

/** The color a hazard or AI risk road is drawn in, and filtered by. */
export function colorOf(p: Hazard['properties'] | AiRiskProps): ColorKey {
  if (p.hazard_type === 'report') return isUnconfirmed(p) ? 'purple' : BY_SEVERITY[p.severity_level]
  if (p.hazard_type === 'ai_risk') {
    const r = aiRiskOf(p)
    return r >= AI_HIGH ? 'red' : r >= AI_MEDIUM ? 'orange' : 'yellow'
  }
  return p.risk_reason === 'forecast' ? 'purple' : 'red'
}

/**
 * Machine-generated signals no driver or operator has confirmed yet: drawn as pulsing purple
 * pins. An AI-flagged road confirmed on site carries a confirmation and shows as a normal pin.
 */
export const isUnconfirmed = (p: { source_type: SourceType; confirmations_count: number }) =>
  (p.source_type === 'traffic_anomaly' || p.source_type === 'ai_prediction') && p.confirmations_count === 0

/** An AI forecast of possible flooding: no water seen yet. */
export const isForecast = (h: Hazard) => !isReport(h) && h.properties.risk_reason === 'forecast'

/** Every driver is treated as a sedan, the lowest vehicle tier. */
export const SEDAN = 1

/**
 * True when the hazard is more than a sedan can safely drive through.
 * vehicle_clearance_min is the lowest tier that can pass; severity 3 stops everyone.
 * Risky segments have no measured depth, so they always count as unsafe.
 */
export function isUnsafe(h: Hazard): boolean {
  if (!isReport(h)) return true
  const p = h.properties
  return p.severity_level === 3 || p.vehicle_clearance_min > SEDAN
}

export function hazardId(h: Hazard): string {
  return isReport(h) ? h.properties.report_id : `segment-${h.properties.segment_id}`
}

/** The point of the hazard closest to the driver. */
export function hazardPoint(h: Hazard, from: LngLat): LngLat {
  return isReport(h)
    ? (h.geometry.coordinates as LngLat)
    : nearestPointOnLine(from, h.geometry.coordinates as LngLat[])
}

export const AHEAD_HALF_ANGLE_DEG = 70

/**
 * Is a hazard at `target` ahead of a driver at `from` heading `headingDeg`?
 * With no known heading (stopped, or no fix history yet), everything nearby counts.
 * Hazards within 50 m count regardless, since the bearing is unreliable that close.
 */
export function isAhead(from: LngLat, target: LngLat, headingDeg: number | null, distanceM: number): boolean {
  if (headingDeg === null || distanceM < 50) return true
  return angleDiff(headingDeg, bearingDeg(from, target)) <= AHEAD_HALF_ANGLE_DEG
}

export interface Warning {
  id: string
  hazard: Hazard
  distanceM: number
}

/**
 * The nearest unsafe hazard ahead within radiusM that has not been warned about yet.
 */
export function nextWarning(
  hazards: Hazard[],
  from: LngLat,
  headingDeg: number | null,
  warned: ReadonlySet<string>,
  radiusM = 400,
): Warning | null {
  let best: Warning | null = null
  for (const h of hazards) {
    const id = hazardId(h)
    if (warned.has(id) || !isUnsafe(h)) continue
    const target = hazardPoint(h, from)
    const d = haversineM(from, target)
    if (d > radiusM || !isAhead(from, target, headingDeg, d)) continue
    if (!best || d < best.distanceM) best = { id, hazard: h, distanceM: d }
  }
  return best
}

/** Distance as spoken: rounded to 50 m, never below 50. */
export const spokenDistance = (m: number) => Math.max(50, Math.round(m / 50) * 50)

export function warningText(w: Warning): string {
  const d = spokenDistance(w.distanceM)
  if (isReport(w.hazard)) {
    return t('warnReport', { kind: t(SEVERITY[w.hazard.properties.severity_level].spoken), d })
  }
  const road = onRoad(w.hazard.properties.road_name)
  return t(isForecast(w.hazard) ? 'warnForecast' : 'warnRoad', { road, d })
}

export const onRoad = (name: string | null) => (name ? t('onRoad', { road: name }) : '')

export const aiRiskId = (segmentId: number) => `ai-${segmentId}`

/** Short "x min ago" text. */
export function ago(iso: string): string {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  if (m < 60) return t('minAgo', { n: m })
  return m < 48 * 60 ? t('hAgo', { n: Math.round(m / 60) }) : t('dAgo', { n: Math.round(m / 1440) })
}
