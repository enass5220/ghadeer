import type { Tier } from '../lib/api'
import { TIERS } from '../lib/hazards'

interface Props {
  tier: Tier
  onTier: (t: Tier) => void
  isRaining: boolean | null
  offlineSince: number | null
  gpsError: string | null
  /** Hazards on the map; 0 says so in the banner, so an empty map does not look broken. */
  hazardCount: number
  /** Roads the AI forecasts may flood in the coming rain. */
  forecastCount?: number
}

const time = (ms: number) => new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

export default function TopBar({ tier, onTier, isRaining, offlineSince, gpsError, hazardCount, forecastCount = 0 }: Props) {
  let banner: { text: string; cls: string }
  if (offlineSince !== null) {
    banner = { text: `Offline · using hazards saved ${time(offlineSince)}`, cls: 'bg-slate-700/90 text-white' }
  } else if (isRaining === null) {
    banner = { text: 'Checking conditions…', cls: 'bg-slate-800/80 text-slate-200' }
  } else if (isRaining) {
    const text = hazardCount === 0 ? '🌧 Raining now · no flooded roads reported yet' : '🌧 Raining now · flood-prone roads shown'
    banner = { text, cls: 'bg-sky-700/90 text-white' }
  } else if (forecastCount > 0) {
    const roads = forecastCount === 1 ? '1 road' : `${forecastCount} roads`
    banner = { text: `Rain on the way · possible flooding on ${roads}`, cls: 'bg-purple-700/90 text-white' }
  } else {
    const text = hazardCount === 0 ? 'No rain · no flooded roads reported right now' : 'No rain right now'
    banner = { text, cls: 'bg-slate-800/70 text-slate-200' }
  }

  return (
    <div className="absolute inset-x-0 top-0 z-10 px-3" style={{ paddingTop: 'max(0.5rem, env(safe-area-inset-top))' }}>
      <div className={`mb-2 rounded-full px-3 py-1 text-center text-xs font-medium shadow ${banner.cls}`} role="status">
        {banner.text}
      </div>
      <div className="flex rounded-full bg-white/95 p-1 shadow-lg" role="radiogroup" aria-label="Your vehicle">
        {TIERS.map((t) => (
          <button
            key={t.tier}
            role="radio"
            aria-checked={tier === t.tier}
            onClick={() => onTier(t.tier)}
            className={`flex-1 rounded-full px-2 py-2 text-xs font-semibold transition ${
              tier === t.tier ? 'bg-blue-700 text-white shadow' : 'text-slate-700'
            }`}
          >
            {t.label}
            <span className={`block text-[10px] font-normal ${tier === t.tier ? 'text-blue-100' : 'text-slate-500'}`}>
              Tier {t.tier}
            </span>
          </button>
        ))}
      </div>
      {gpsError && (
        <div className="mt-2 rounded-lg bg-amber-500/95 px-3 py-1.5 text-center text-xs font-medium text-white shadow">
          {gpsError}
        </div>
      )}
    </div>
  )
}
