import { useEffect, useRef, useState } from 'react'
import { type LngLat, bearingDeg, haversineM } from '../lib/geo'
import type { StringKey } from '../lib/i18n'

export interface GeoState {
  position: LngLat | null
  /** km/h, null when the device does not report speed */
  speedKmh: number | null
  /** degrees from north; null when stopped or unknown */
  heading: number | null
  accuracyM: number | null
  /** Why there is no fix, as a string key (shown in the driver's language). */
  error: StringKey | null
}

const MOVING_MS = 1 // m/s, ~3.6 km/h
const HEADING_MIN_MOVE_M = 15

/** Continuous GPS via watchPosition, with a heading derived from movement when the device gives none. */
export function useGeolocation(): GeoState {
  const [state, setState] = useState<GeoState>({
    position: null,
    speedKmh: null,
    heading: null,
    accuracyM: null,
    error: null,
  })
  const anchor = useRef<LngLat | null>(null)
  const lastHeading = useRef<number | null>(null)

  useEffect(() => {
    if (!('geolocation' in navigator)) {
      setState((s) => ({ ...s, error: 'gpsNone' }))
      return
    }
    const id = navigator.geolocation.watchPosition(
      ({ coords }) => {
        const here: LngLat = [coords.longitude, coords.latitude]
        const speed = coords.speed // m/s or null
        const stopped = speed !== null && speed < MOVING_MS

        if (coords.heading !== null && !Number.isNaN(coords.heading) && !stopped) {
          lastHeading.current = coords.heading
        } else if (anchor.current && haversineM(anchor.current, here) >= HEADING_MIN_MOVE_M) {
          lastHeading.current = bearingDeg(anchor.current, here)
        }
        if (!anchor.current || haversineM(anchor.current, here) >= HEADING_MIN_MOVE_M) {
          anchor.current = here
        }

        setState({
          position: here,
          speedKmh: speed === null ? null : speed * 3.6,
          heading: stopped ? null : lastHeading.current,
          accuracyM: coords.accuracy,
          error: null,
        })
      },
      (err) =>
        setState((s) => ({
          ...s,
          error:
            err.code === err.PERMISSION_DENIED ? 'gpsOff' : 'gpsWaiting',
        })),
      { enableHighAccuracy: true, maximumAge: 3000, timeout: 20000 },
    )
    return () => navigator.geolocation.clearWatch(id)
  }, [])

  return state
}
