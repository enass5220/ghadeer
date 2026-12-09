import { COLORS, type ColorKey } from '../lib/hazards'
import { type StringKey, locale, t } from '../lib/i18n'

interface Props {
  isRaining: boolean | null
  offlineSince: number | null
  gpsError: StringKey | null
  /** Hazards on the map; 0 says so in the banner, so an empty map does not look broken. */
  hazardCount: number
  /** Roads the AI forecasts may flood in the coming rain. */
  forecastCount?: number
  /** Colors shown on the map; the others are hidden. */
  colors: ReadonlySet<ColorKey>
  onToggleColor: (c: ColorKey) => void
  notifications: boolean
  onToggleNotifications: () => void
  onSwitchLanguage: () => void
}

const time = (ms: number) => new Date(ms).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' })

export default function TopBar({
  isRaining,
  offlineSince,
  gpsError,
  hazardCount,
  forecastCount = 0,
  colors,
  onToggleColor,
  notifications,
  onToggleNotifications,
  onSwitchLanguage,
}: Props) {
  let banner: { text: string; cls: string }
  if (offlineSince !== null) {
    banner = { text: t('offline', { time: time(offlineSince) }), cls: 'bg-slate-700/90 text-white' }
  } else if (isRaining === null) {
    banner = { text: t('checking'), cls: 'bg-slate-800/80 text-slate-200' }
  } else if (isRaining) {
    banner = { text: t(hazardCount === 0 ? 'rainNoReports' : 'rainShown'), cls: 'bg-sky-700/90 text-white' }
  } else if (forecastCount > 0) {
    const text = forecastCount === 1 ? t('rainComingOne') : t('rainComing', { n: forecastCount })
    banner = { text, cls: 'bg-purple-700/90 text-white' }
  } else {
    banner = { text: t(hazardCount === 0 ? 'noRainNone' : 'noRain'), cls: 'bg-slate-800/70 text-slate-200' }
  }

  return (
    <div className="absolute inset-x-0 top-0 z-10 px-3" style={{ paddingTop: 'max(0.5rem, env(safe-area-inset-top))' }}>
      <div className={`mb-2 rounded-full px-3 py-1 text-center text-xs font-medium shadow ${banner.cls}`} role="status">
        {banner.text}
      </div>
      <div className="flex items-center gap-2 rounded-full bg-white/95 p-1 shadow-lg">
        <div className="flex flex-1 justify-around" role="group" aria-label={t('colorsLabel')}>
          {COLORS.map((c) => {
            const on = colors.has(c.key)
            return (
              <button
                key={c.key}
                aria-pressed={on}
                aria-label={t(c.label)}
                title={t(c.label)}
                onClick={() => onToggleColor(c.key)}
                className={`h-9 w-9 rounded-full border-4 transition ${on ? 'border-white shadow' : 'border-slate-200 opacity-30'}`}
                style={{ background: c.color }}
              />
            )
          })}
        </div>
        <button
          onClick={onToggleNotifications}
          aria-pressed={notifications}
          aria-label={t('notifyLabel')}
          title={t('notifyLabel')}
          className={`h-9 w-9 rounded-full text-lg ${notifications ? 'bg-blue-700 text-white' : 'text-slate-500'}`}
        >
          {notifications ? '🔔' : '🔕'}
        </button>
        <button
          onClick={onSwitchLanguage}
          aria-label={t('language')}
          className="h-9 min-w-12 rounded-full bg-slate-100 px-3 text-sm font-bold text-blue-800"
        >
          {t('otherLanguage')}
        </button>
      </div>
      {gpsError && (
        <div className="mt-2 rounded-lg bg-amber-500/95 px-3 py-1.5 text-center text-xs font-medium text-white shadow">
          {t(gpsError)}
        </div>
      )}
    </div>
  )
}
