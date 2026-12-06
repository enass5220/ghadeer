import { useEffect, useRef } from 'react'
import { sendTelemetry } from '../lib/api'
import type { GeoState } from './useGeolocation'

export const TELEMETRY_INTERVAL_MS = 30_000
export const MOVING_KMH = 3.6

/** Sends an anonymous speed ping every 30 s while the vehicle is moving. */
export function useTelemetry(geo: GeoState): void {
  const latest = useRef(geo)
  latest.current = geo

  useEffect(() => {
    const id = setInterval(() => {
      const { position, speedKmh } = latest.current
      if (position && speedKmh !== null && speedKmh >= MOVING_KMH && navigator.onLine) {
        void sendTelemetry(position, speedKmh)
      }
    }, TELEMETRY_INTERVAL_MS)
    return () => clearInterval(id)
  }, [])
}
