import { type Hazard, type Tier, isReport } from '../lib/api'
import { SEVERITY, SOURCE_LABEL, UNCONFIRMED_COLOR, isUnconfirmed, isUnsafeFor } from '../lib/hazards'
import { stillThere, stillThereColor, stillThereNote } from '../lib/stillThere'
import BottomSheet from './BottomSheet'

interface Props {
  hazard: Hazard
  tier: Tier
  busy: boolean
  onVerify: (action: 'confirm' | 'deny') => void
  onClose: () => void
}

const ago = (iso: string) => {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  if (m < 60) return `${m} min ago`
  return m < 48 * 60 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`
}

export default function HazardDrawer({ hazard, tier, busy, onVerify, onClose }: Props) {
  const unsafe = isUnsafeFor(hazard, tier)

  if (!isReport(hazard)) {
    const p = hazard.properties
    if (p.risk_reason === 'forecast') {
      const at = p.forecast_peak_at
        ? new Date(p.forecast_peak_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
        : null
      return (
        <BottomSheet title={p.road_name ?? 'Possible flooding'} onClose={onClose}>
          <p className="mb-2 text-sm text-slate-700">
            Possible flooding{at ? ` around ${at}` : ''}: the AI expects this road to flood in the coming rain. Nobody
            has confirmed water here yet.
          </p>
          <div className="flex gap-4 text-sm text-slate-500">
            <span>AI forecast {Math.round((p.forecast_flood_probability ?? 0) * 100)}%</span>
            <span>Basin score {Math.round(p.basin_risk_score)}</span>
          </div>
          <p className="mt-3 rounded-xl bg-purple-50 p-3 text-sm font-medium text-purple-800">
            Plan another route if you can. If you pass it and see water, report it.
          </p>
        </BottomSheet>
      )
    }
    return (
      <BottomSheet title={p.road_name ?? 'Flood-prone road'} onClose={onClose}>
        <p className="mb-2 text-sm text-slate-700">
          {p.risk_reason === 'basin'
            ? 'Chronic Basin: this road dips and floods in heavy rain.'
            : p.risk_reason === 'known_flood'
              ? 'Known flood spot: this road has flooded before, and water here is slow to drain.'
              : 'AI Forecast: high flood risk during this rain.'}
        </p>
        <div className="flex gap-4 text-sm text-slate-500">
          <span>Basin score {Math.round(p.basin_risk_score)}</span>
          <span>AI risk {Math.round(p.ai_flood_probability * 100)}%</span>
        </div>
        <p className="mt-3 rounded-xl bg-red-50 p-3 text-sm font-medium text-red-700">Avoid if you can, or drive through only if you can see the road.</p>
      </BottomSheet>
    )
  }

  const p = hazard.properties
  const sev = SEVERITY[p.severity_level]
  const unconfirmed = isUnconfirmed(p)
  return (
    <BottomSheet title="Is it still flooded here?" onClose={onClose}>
      <div className="mb-3 flex items-center gap-3">
        <span
          className="inline-block h-4 w-4 shrink-0 rounded-full ring-2 ring-white"
          style={{ background: unconfirmed ? UNCONFIRMED_COLOR : sev.color }}
        />
        <div>
          <p className="font-semibold text-slate-900">
            {unconfirmed ? 'Unconfirmed: possible flooding' : sev.label}
          </p>
          <p className="text-sm text-slate-600">{unconfirmed ? 'Tap below to confirm' : sev.advice}</p>
        </div>
      </div>
      <dl className="mb-3 grid grid-cols-3 gap-2 text-center text-xs">
        <div className="rounded-xl bg-slate-100 p-2">
          <dt className="text-slate-500">Source</dt>
          <dd className="font-semibold text-slate-800">{SOURCE_LABEL[p.source_type]}</dd>
        </div>
        <div className="rounded-xl bg-slate-100 p-2">
          <dt className="text-slate-500">{unconfirmed ? 'Confidence' : 'Still there'}</dt>
          <dd className="font-semibold" style={{ color: unconfirmed ? undefined : stillThereColor(p.confidence_score) }}>
            {stillThere(p.confidence_score)}%
          </dd>
        </div>
        <div className="rounded-xl bg-slate-100 p-2">
          <dt className="text-slate-500">Last seen</dt>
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
        {unsafe ? 'Not safe for your vehicle.' : 'Your vehicle should be able to pass with care.'}
      </p>
      <div className="flex gap-3">
        <button
          disabled={busy}
          onClick={() => onVerify('confirm')}
          className="min-h-16 flex-1 rounded-2xl bg-red-600 text-base font-bold text-white shadow active:bg-red-700 disabled:opacity-50"
        >
          Still Flooded (Yes)
        </button>
        <button
          disabled={busy}
          onClick={() => onVerify('deny')}
          className="min-h-16 flex-1 rounded-2xl bg-emerald-600 text-base font-bold text-white shadow active:bg-emerald-700 disabled:opacity-50"
        >
          Water Gone (No)
        </button>
      </div>
    </BottomSheet>
  )
}
