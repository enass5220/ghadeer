import { useEffect, useRef, useState } from 'react'
import type { Hazard } from '../lib/api'
import { type Warning, nextWarning, warningText } from '../lib/hazards'
import { speak } from '../lib/speech'
import type { GeoState } from './useGeolocation'

export const WARNING_RADIUS_M = 400

/**
 * Announces each hazard unsafe for a sedan ahead once, when the driver comes within 400 m.
 * Returns the latest warning so it can also be shown on screen (e.g. when muted).
 */
export function useGeofenceWarnings(
  hazards: Hazard[],
  geo: GeoState,
  muted: boolean,
): Warning | null {
  const warned = useRef<Set<string>>(new Set())
  const [current, setCurrent] = useState<Warning | null>(null)

  useEffect(() => {
    if (!geo.position) return
    const w = nextWarning(hazards, geo.position, geo.heading, warned.current, WARNING_RADIUS_M)
    if (!w) return
    warned.current.add(w.id)
    setCurrent(w)
    if (!muted) speak(warningText(w))
  }, [hazards, geo.position, geo.heading, muted])

  // Hide the on-screen warning after a while.
  useEffect(() => {
    if (!current) return
    const id = setTimeout(() => setCurrent(null), 12_000)
    return () => clearTimeout(id)
  }, [current])

  return current
}
