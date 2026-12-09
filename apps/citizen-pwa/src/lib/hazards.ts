import { type Hazard, type Severity, type SourceType, type Tier, isReport } from './api'
import { type LngLat, angleDiff, bearingDeg, haversineM, nearestPointOnLine } from './geo'

export const TIERS: { tier: Tier; label: string; short: string }[] = [
  { tier: 1, label: 'Low Sedan', short: 'Sedan' },
  { tier: 2, label: 'Crossover/SUV', short: 'SUV' },
  { tier: 3, label: 'Truck/4x4', short: 'Truck' },
]

export const SEVERITY: Record<Severity, { label: string; advice: string; spoken: string; color: string }> = {
  1: { label: 'Shallow / Splashing', advice: 'Pass slowly', spoken: 'Shallow', color: '#eab308' },
  2: { label: 'Curb-High / Deep', advice: 'Sedans at risk', spoken: 'Deep', color: '#f97316' },
  3: { label: 'Impassable / Stalled Cars', advice: 'Turn around', spoken: 'Impassable', color: '#dc2626' },
}

export const UNCONFIRMED_COLOR = '#a855f7'

export const SOURCE_LABEL: Record<SourceType, string> = {
  crowd_report: 'Crowd',
  traffic_anomaly: 'Traffic Anomaly',
  ai_prediction: 'AI Forecast',
  historical_basin: 'Chronic Basin',
  external_feed: 'Mawasim',
}

/**
 * Machine-generated signals no driver or operator has confirmed yet: drawn as pulsing purple
 * pins. An AI-flagged road confirmed on site carries a confirmation and shows as a normal pin.
 */
export const isUnconfirmed = (p: { source_type: SourceType; confirmations_count: number }) =>
  (p.source_type === 'traffic_anomaly' || p.source_type === 'ai_prediction') && p.confirmations_count === 0

/** An AI forecast of possible flooding: no water seen yet. */
export const isForecast = (h: Hazard) => !isReport(h) && h.properties.risk_reason === 'forecast'

/**
 * True when the hazard exceeds what this vehicle can safely drive through.
 * vehicle_clearance_min is the lowest tier that can pass; severity 3 stops everyone.
 * Risky segments have no measured depth, so they count as unsafe for every tier.
 */
export function isUnsafeFor(h: Hazard, tier: Tier): boolean {
  if (!isReport(h)) return true
  const p = h.properties
  return p.severity_level === 3 || p.vehicle_clearance_min > tier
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
  tier: Tier,
  warned: ReadonlySet<string>,
  radiusM = 400,
): Warning | null {
  let best: Warning | null = null
  for (const h of hazards) {
    const id = hazardId(h)
    if (warned.has(id) || !isUnsafeFor(h, tier)) continue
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
    const kind = SEVERITY[w.hazard.properties.severity_level].spoken
    return `Warning: ${kind} flood hazard reported ${d} meters ahead. Use caution or reroute.`
  }
  const road = w.hazard.properties.road_name ? ` on ${w.hazard.properties.road_name}` : ''
  if (isForecast(w.hazard)) return `Caution: possible flooding forecast${road} ${d} meters ahead.`
  return `Warning: flood-prone road${road} ${d} meters ahead. Use caution or reroute.`
}
