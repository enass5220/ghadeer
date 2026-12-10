import { type AiRisk, type Hazard, type Verdict, isAiRisk, isReport } from '../lib/api'
import { SEVERITY, SOURCE_LABEL, UNCONFIRMED_COLOR, ago, aiRiskOf, colorOf, COLORS, isUnconfirmed, isUnsafe } from '../lib/hazards'
import { type StringKey, locale, t } from '../lib/i18n'
import { stillThere, stillThereColor, stillThereNote } from '../lib/stillThere'
import BottomSheet from './BottomSheet'

interface Props {
  hazard: Hazard | AiRisk
  busy: boolean
  onVerify: (action: Verdict) => void
  onClose: () => void
}

const pct = (p: number) => Math.round(p * 100)
const clock = (iso: string) => new Date(iso).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' })

/** Flooded / dry / never flooded: the same three answers for reports and AI-flagged roads. */
function Answers({ busy, onVerify, labels }: { busy: boolean; onVerify: Props['onVerify']; labels: [StringKey, StringKey, StringKey] }) {
  const buttons: { action: Verdict; label: StringKey; cls: string }[] = [
    { action: 'confirm', label: labels[0], cls: 'bg-red-600 active:bg-red-700' },
    { action: 'dry', label: labels[1], cls: 'bg-emerald-600 active:bg-emerald-700' },
    { action: 'deny', label: labels[2], cls: 'bg-slate-600 active:bg-slate-700' },
  ]
  return (
    <div className="flex gap-2">
      {buttons.map((b) => (
        <button
          key={b.action}
          disabled={busy}
          onClick={() => onVerify(b.action)}
          className={`min-h-16 flex-1 rounded-2xl px-2 text-base font-bold text-white shadow disabled:opacity-50 ${b.cls}`}
        >
          {t(b.label)}
        </button>
      ))}
    </div>
  )
}

export default function HazardDrawer({ hazard, busy, onVerify, onClose }: Props) {
  if (isAiRisk(hazard)) {
    const p0 = hazard.properties
    const color = COLORS.find((c) => c.key === colorOf(p0))!.color
    const at = p0.forecast_peak_at && p0.forecast_risk > 0 ? t('aroundTime', { time: clock(p0.forecast_peak_at) }) : ''
    return (
      <BottomSheet title={p0.road_name ?? t('aiRiskTitle')} onClose={onClose}>
        <p className={`mb-3 text-sm ${p0.confirmed ? 'font-semibold text-red-700' : 'text-slate-700'}`}>
          {p0.confirmed ? t('aiConfirmedText') : t('aiPredictedText', { at })}
        </p>
        <dl className="mb-3 grid grid-cols-2 gap-2 text-center text-xs">
          <div className="rounded-xl bg-slate-100 p-2">
            <dt className="text-slate-500">{t('forecast24')}</dt>
            <dd className="text-base font-semibold text-slate-800">{pct(p0.forecast_risk)}%</dd>
          </div>
          <div className="rounded-xl bg-slate-100 p-2">
            <dt className="text-slate-500">{t('riskNow')}</dt>
            <dd className="text-base font-semibold text-slate-800">{pct(p0.now_risk)}%</dd>
          </div>
        </dl>
        <div className="mb-4 h-2 w-full overflow-hidden rounded-full bg-slate-200">
          <div className="h-full rounded-full" style={{ width: `${pct(aiRiskOf(p0))}%`, background: color }} />
        </div>
        <p className="mb-2 text-sm font-medium text-slate-700">{t('passedHere')}</p>
        <Answers busy={busy} onVerify={onVerify} labels={['btnFlooded', 'btnDryNow', 'btnWrongAlert']} />
      </BottomSheet>
    )
  }

  if (!isReport(hazard)) {
    const p = hazard.properties
    if (p.risk_reason === 'forecast') {
      const at = p.forecast_peak_at ? t('aroundTime', { time: clock(p.forecast_peak_at) }) : ''
      return (
        <BottomSheet title={p.road_name ?? t('possibleFlooding')} onClose={onClose}>
          <p className="mb-2 text-sm text-slate-700">{t('forecastText', { at })}</p>
          <div className="flex gap-4 text-sm text-slate-500">
            <span>{t('aiForecastPct', { n: pct(p.forecast_flood_probability ?? 0) })}</span>
            <span>{t('basinScore', { n: Math.round(p.basin_risk_score) })}</span>
          </div>
          <p className="mt-3 rounded-xl bg-purple-50 p-3 text-sm font-medium text-purple-800">{t('planRoute')}</p>
        </BottomSheet>
      )
    }
    return (
      <BottomSheet title={p.road_name ?? t('floodProneRoad')} onClose={onClose}>
        <p className="mb-2 text-sm text-slate-700">
          {t(p.risk_reason === 'basin' ? 'basinText' : p.risk_reason === 'known_flood' ? 'knownText' : 'aiText')}
        </p>
        <div className="flex gap-4 text-sm text-slate-500">
          <span>{t('basinScore', { n: Math.round(p.basin_risk_score) })}</span>
          <span>{t('aiRiskPct', { n: pct(p.ai_flood_probability) })}</span>
        </div>
        <p className="mt-3 rounded-xl bg-red-50 p-3 text-sm font-medium text-red-700">{t('avoid')}</p>
      </BottomSheet>
    )
  }

  const p = hazard.properties
  const sev = SEVERITY[p.severity_level]
  const unconfirmed = isUnconfirmed(p)
  const unsafe = isUnsafe(hazard)
  return (
    <BottomSheet title={t('stillFloodedQ')} onClose={onClose}>
      {p.road_name && (
        <p className="mb-2 text-sm font-semibold text-slate-700" dir="auto">
          {p.road_name}
        </p>
      )}
      <div className="mb-3 flex items-center gap-3">
        <span
          className="inline-block h-4 w-4 shrink-0 rounded-full ring-2 ring-white"
          style={{ background: unconfirmed ? UNCONFIRMED_COLOR : sev.color }}
        />
        <div>
          <p className="font-semibold text-slate-900">{unconfirmed ? t('unconfirmedTitle') : t(sev.label)}</p>
          <p className="text-sm text-slate-600">{unconfirmed ? t('unconfirmedHint') : t(sev.advice)}</p>
        </div>
      </div>
      <dl className="mb-3 grid grid-cols-3 gap-2 text-center text-xs">
        <div className="rounded-xl bg-slate-100 p-2">
          <dt className="text-slate-500">{t('source')}</dt>
          <dd className="font-semibold text-slate-800">{t(SOURCE_LABEL[p.source_type])}</dd>
        </div>
        <div className="rounded-xl bg-slate-100 p-2">
          <dt className="text-slate-500">{t(unconfirmed ? 'confidence' : 'stillThere')}</dt>
          <dd className="font-semibold" style={{ color: unconfirmed ? undefined : stillThereColor(p.confidence_score) }}>
            {stillThere(p.confidence_score)}%
          </dd>
        </div>
        <div className="rounded-xl bg-slate-100 p-2">
          <dt className="text-slate-500">{t('lastSeen')}</dt>
          <dd className="font-semibold text-slate-800">{ago(p.last_seen_at ?? p.last_confirmed_at)}</dd>
        </div>
      </dl>
      {!unconfirmed && (
        <div className="mb-3">
          <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
            <div
              className="h-full rounded-full"
              style={{ width: `${stillThere(p.confidence_score)}%`, background: stillThereColor(p.confidence_score) }}
            />
          </div>
          <p className="mt-1 text-xs text-slate-500">{stillThereNote(p.confidence_score)}</p>
        </div>
      )}
      <p className={`mb-4 text-sm font-medium ${unsafe ? 'text-red-700' : 'text-emerald-700'}`}>
        {t(unsafe ? 'unsafe' : 'safe')}
      </p>
      <Answers busy={busy} onVerify={onVerify} labels={['btnStillFlooded', 'btnWaterGone', 'btnNeverFlooded']} />
    </BottomSheet>
  )
}
