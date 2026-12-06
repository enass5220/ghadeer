import { useCallback, useEffect, useState } from 'react'
import { type Overview, type Segments, UnauthorizedError, api } from '../lib/api'

const REFRESH_MS = 30_000

export interface CommandData {
  overview: Overview | null
  segments: Segments | null
  error: string | null
  refresh: () => Promise<void>
}

/** Overview + road network, refreshed every 30 s. Calls onUnauthorized when the key stops working. */
export function useCommandData(onUnauthorized: () => void): CommandData {
  const [overview, setOverview] = useState<Overview | null>(null)
  const [segments, setSegments] = useState<Segments | null>(null)
  const [error, setError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      const [o, s] = await Promise.all([api.overview(), api.segments()])
      setOverview(o)
      setSegments(s)
      setError(null)
    } catch (e) {
      if (e instanceof UnauthorizedError) onUnauthorized()
      else setError(`API unreachable: ${(e as Error).message}`)
    }
  }, [onUnauthorized])

  useEffect(() => {
    void refresh()
    const id = setInterval(refresh, REFRESH_MS)
    return () => clearInterval(id)
  }, [refresh])

  return { overview, segments, error, refresh }
}
