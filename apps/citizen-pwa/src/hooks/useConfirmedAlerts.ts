import { useEffect, useState } from 'react'
import type { AiRisk } from '../lib/api'
import { aiRiskId, aiRiskOf, onRoad } from '../lib/hazards'
import { t } from '../lib/i18n'
import { notify } from '../lib/notify'
import { speak } from '../lib/speech'

const ALERTED_KEY = 'fg.confirmedAlerted'
/** The same road alerts again after this long, if it is still confirmed. */
const REALERT_MS = 12 * 3600_000

function loadAlerted(): Record<string, number> {
  try {
    const all = JSON.parse(localStorage.getItem(ALERTED_KEY) ?? '{}') as Record<string, number>
    return Object.fromEntries(Object.entries(all).filter(([, at]) => Date.now() - at < REALERT_MS))
  } catch {
    return {}
  }
}

/** Don't alert about this road (e.g. the driver just confirmed it themselves). */
export function markAlerted(ids: string[]): void {
  const all = loadAlerted()
  for (const id of ids) all[id] = Date.now()
  localStorage.setItem(ALERTED_KEY, JSON.stringify(all))
}

export const confirmedText = (a: AiRisk) => t('confirmedBody', { road: onRoad(a.properties.road_name) })

/**
 * Confirmed flooding: a road the AI flagged where people now report water. Each new one
 * pops up in the app once (the worst first), is spoken unless muted, and is sent as a
 * browser notification when the driver turned them on.
 */
export function useConfirmedAlerts(aiRisk: AiRisk[], muted: boolean, notifications: boolean) {
  const [alert, setAlert] = useState<AiRisk | null>(null)

  useEffect(() => {
    const alerted = loadAlerted()
    const fresh = aiRisk
      .filter((a) => a.properties.confirmed && !alerted[aiRiskId(a.properties.segment_id)])
      .sort((a, b) => aiRiskOf(b.properties) - aiRiskOf(a.properties))
    if (fresh.length === 0) return
    markAlerted(fresh.map((a) => aiRiskId(a.properties.segment_id)))
    const worst = fresh[0]
    setAlert(worst)
    if (!muted) speak(`${t('confirmedTitle')}. ${confirmedText(worst)}`)
    if (notifications) void notify(t('confirmedTitle'), confirmedText(worst), aiRiskId(worst.properties.segment_id))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [aiRisk])

  return { alert, dismiss: () => setAlert(null) }
}
