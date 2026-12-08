import { useEffect, useState } from 'react'
import { type WeatherStatus, api } from '../lib/api'
import { SEVERITY, pct, validForecast } from '../lib/format'
import type { VerifyTarget } from './Sidebar'

interface Props {
  target: VerifyTarget
  weather: WeatherStatus | null
  onClose: () => void
  onDone: (flooded: boolean) => void
}

const OPERATOR_KEY = 'fg.operator'

export default function VerifyModal({ target, weather, onClose, onDone }: Props) {
  const [notes, setNotes] = useState('')
  const [operator, setOperator] = useState(() => localStorage.getItem(OPERATOR_KEY) ?? '')
  const [severity, setSeverity] = useState<1 | 2 | 3>(2)
  const [saving, setSaving] = useState<boolean | null>(null)
  const [error, setError] = useState<string | null>(null)
  const s = target.segment

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const submit = async (flooded: boolean) => {
    setSaving(flooded)
    setError(null)
    localStorage.setItem(OPERATOR_KEY, operator)
    try {
      await api.fieldVerify({
        segment_id: s.segment_id,
        report_id: target.reportId ?? null,
        actual_verified_state: flooded,
        severity_level: severity,
        admin_notes: notes.trim() || null,
        verified_by: operator.trim() || null,
      })
      onDone(flooded)
    } catch (e) {
      setError((e as Error).message)
      setSaving(null)
    }
  }

  const rain = weather && !weather.is_stale ? `${weather.precipitation_mm_h.toFixed(1)} mm/h` : 'unknown'
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 sm:items-center" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Field verification"
        onClick={(e) => e.stopPropagation()}
        className="max-h-full w-full overflow-y-auto rounded-t-2xl bg-slate-900 p-5 text-slate-100 shadow-2xl sm:max-w-md sm:rounded-2xl"
        style={{ paddingBottom: 'max(1.25rem, env(safe-area-inset-bottom))' }}
      >
        <div className="mb-4 flex items-start justify-between gap-3">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">Field verification · {target.context}</p>
            <h2 className="text-lg font-bold">{s.road_name ?? `Segment ${s.segment_id}`}</h2>
          </div>
          <button onClick={onClose} className="-mr-1 p-1 text-2xl leading-none text-slate-400" aria-label="Close">
            ×
          </button>
        </div>

        <dl className="mb-4 grid grid-cols-3 gap-2 text-center">
          <div className="rounded-lg bg-slate-800 p-2">
            <dt className="text-[11px] text-slate-400">AI risk (now / 24 h)</dt>
            <dd className="text-lg font-bold">
              {pct(s.ai_flood_probability)} / {pct(validForecast(s))}
            </dd>
          </div>
          <div className="rounded-lg bg-slate-800 p-2">
            <dt className="text-[11px] text-slate-400">Basin score</dt>
            <dd className="text-lg font-bold">{Math.round(s.basin_risk_score)}</dd>
          </div>
          <div className="rounded-lg bg-slate-800 p-2">
            <dt className="text-[11px] text-slate-400">Rainfall now</dt>
            <dd className="text-lg font-bold">{rain}</dd>
          </div>
        </dl>

        <fieldset className="mb-3">
          <legend className="mb-1 text-sm text-slate-300">If flooded, how deep?</legend>
          <div className="grid grid-cols-3 gap-2">
            {([1, 2, 3] as const).map((lvl) => (
              <button
                key={lvl}
                type="button"
                aria-pressed={severity === lvl}
                onClick={() => setSeverity(lvl)}
                className={`rounded-lg px-2 py-2 text-xs font-semibold ${severity === lvl ? 'bg-slate-700 text-white' : 'bg-slate-800 text-slate-400'}`}
                style={severity === lvl ? { boxShadow: `0 0 0 2px ${SEVERITY[lvl].color}` } : undefined}
              >
                {SEVERITY[lvl].label}
              </button>
            ))}
          </div>
        </fieldset>

        <label className="mb-1 block text-sm text-slate-300" htmlFor="notes">
          Field notes (optional)
        </label>
        <textarea
          id="notes"
          rows={3}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="e.g. Drainage grate blocked, ~30cm water"
          className="mb-3 w-full rounded-lg bg-slate-800 px-3 py-2 text-sm outline-none ring-1 ring-slate-700 focus:ring-2 focus:ring-blue-500"
        />
        <input
          value={operator}
          onChange={(e) => setOperator(e.target.value)}
          maxLength={100}
          placeholder="Your name or unit (optional)"
          className="mb-4 w-full rounded-lg bg-slate-800 px-3 py-2 text-sm outline-none ring-1 ring-slate-700 focus:ring-2 focus:ring-blue-500"
        />
        {error && <p className="mb-3 rounded-lg bg-red-950 px-3 py-2 text-sm text-red-300">{error}</p>}

        <div className="grid gap-3 sm:grid-cols-2">
          <button
            disabled={saving !== null}
            onClick={() => submit(true)}
            className="min-h-16 rounded-xl bg-red-600 px-3 py-3 font-bold text-white hover:bg-red-500 disabled:opacity-50"
          >
            {saving === true ? 'Saving…' : 'Confirm Flooded'}
            <span className="block text-xs font-normal opacity-90">True Positive</span>
          </button>
          <button
            disabled={saving !== null}
            onClick={() => submit(false)}
            className="min-h-16 rounded-xl bg-emerald-600 px-3 py-3 font-bold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            {saving === false ? 'Saving…' : 'Confirm Dry / Clear'}
            <span className="block text-xs font-normal opacity-90">False Alarm</span>
          </button>
        </div>
        <p className="mt-3 text-xs text-slate-500">
          {target.reportId ? 'The linked report' : 'Active reports on this road'} will be confirmed or closed (a
          flooded road with no report gets one, so drivers are warned), and this check is saved as a training label.
        </p>
      </div>
    </div>
  )
}
