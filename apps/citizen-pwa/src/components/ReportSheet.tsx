import type { Severity } from '../lib/api'
import { formatDistance } from '../lib/geo'
import { type StringKey, t } from '../lib/i18n'
import BottomSheet from './BottomSheet'

interface Props {
  usingGps: boolean
  /** The pin was placed on a road the AI flagged (the driver is confirming it). */
  onAiRoad?: boolean
  /** Pin distance from the driver's GPS position; null without a fix. */
  distanceM: number | null
  /** OpenStreetMap street name at the pin. */
  streetName: string | null
  streetLoading: boolean
  submitting: boolean
  onSubmit: (s: Severity) => void
  onClose: () => void
}

const OPTIONS: { level: Severity; label: StringKey; hint: StringKey; cls: string }[] = [
  { level: 1, label: 'optShallow', hint: 'optShallowHint', cls: 'bg-yellow-500 active:bg-yellow-600' },
  { level: 2, label: 'optDeep', hint: 'optDeepHint', cls: 'bg-orange-500 active:bg-orange-600' },
  { level: 3, label: 'optImpassable', hint: 'optImpassableHint', cls: 'bg-red-600 active:bg-red-700' },
]

/** Within this distance of the driver, the pin counts as "your location". */
const HERE_M = 30

export default function ReportSheet({
  usingGps,
  onAiRoad,
  distanceM,
  streetName,
  streetLoading,
  submitting,
  onSubmit,
  onClose,
}: Props) {
  const where = onAiRoad
    ? t('onAiRoad')
    : distanceM !== null
      ? distanceM <= HERE_M
        ? t('atYou')
        : t('fromYou', { d: formatDistance(distanceM, { m: t('unitM'), km: t('unitKm') }) })
      : t(usingGps ? 'usingGps' : 'noGps')
  return (
    <BottomSheet title={t('reportTitle')} onClose={onClose} modeless>
      <p className="mb-1 text-base font-semibold text-slate-900" dir="auto" aria-live="polite">
        {streetLoading ? t('streetLoading') : streetName ?? t('streetUnknown')}
      </p>
      <p className="mb-3 text-sm text-slate-600">
        {where} {t('dragPin')}
      </p>
      <div className="grid gap-3">
        {OPTIONS.map((o) => (
          <button
            key={o.level}
            disabled={submitting}
            onClick={() => onSubmit(o.level)}
            className={`${o.cls} min-h-16 rounded-2xl px-5 py-3 text-start text-white shadow disabled:opacity-50`}
          >
            <span className="block text-lg font-bold">{t(o.label)}</span>
            <span className="block text-sm opacity-90">{t(o.hint)}</span>
          </button>
        ))}
      </div>
    </BottomSheet>
  )
}
