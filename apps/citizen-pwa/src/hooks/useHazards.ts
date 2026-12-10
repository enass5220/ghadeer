import { useCallback, useEffect, useState } from 'react'
import { type AiRisk, type HazardResponse, fetchAiRisk, fetchHazards, fetchSegments } from '../lib/api'
import {
  loadBasins,
  loadHazards,
  offlineHazards,
  saveBasins,
  saveHazards,
  toChronicBasins,
} from '../lib/offlineCache'

const REFRESH_MS = 60_000
const BASINS_MAX_AGE_MS = 24 * 3600_000

export interface HazardState {
  data: HazardResponse | null
  /** When set, data is the cached copy saved at this time (ms epoch). */
  offlineSince: number | null
  /** The AI's risk per road (forecast and now); the last copy is kept while offline. */
  aiRisk: AiRisk[]
  refresh: () => Promise<void>
}

/** Live hazards with a localStorage fallback, refreshed every minute and on reconnect. */
export function useHazards(): HazardState {
  const [data, setData] = useState<HazardResponse | null>(() =>
    offlineHazards(loadHazards(), loadBasins()),
  )
  const [offlineSince, setOfflineSince] = useState<number | null>(null)
  const [aiRisk, setAiRisk] = useState<AiRisk[]>([])

  const refresh = useCallback(async () => {
    fetchAiRisk()
      .then((r) => setAiRisk(r.features))
      .catch(() => undefined)
    try {
      const fresh = await fetchHazards()
      saveHazards(fresh)
      setData(fresh)
      setOfflineSince(null)
    } catch {
      const last = loadHazards()
      setData(offlineHazards(last, loadBasins()))
      setOfflineSince(last?.savedAt ?? Date.now())
    }
  }, [])

  // Chronic basins for offline warnings: refreshed at most daily.
  useEffect(() => {
    const cached = loadBasins()
    if (cached && Date.now() - cached.savedAt < BASINS_MAX_AGE_MS) return
    fetchSegments()
      .then((s) => saveBasins(toChronicBasins(s)))
      .catch(() => undefined)
  }, [])

  useEffect(() => {
    void refresh()
    const id = setInterval(refresh, REFRESH_MS)
    window.addEventListener('online', refresh)
    return () => {
      clearInterval(id)
      window.removeEventListener('online', refresh)
    }
  }, [refresh])

  return { data, offlineSince, aiRisk, refresh }
}
