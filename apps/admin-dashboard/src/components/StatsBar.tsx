import type { ModelInfo, Overview } from '../lib/api'
import { ago, trainingMix } from '../lib/format'

interface Props {
  overview: Overview | null
  retraining: boolean
  onRetrain: () => void
  onLogout: () => void
}

function Stat({ label, value, sub, tone = 'text-white' }: { label: string; value: string; sub?: string; tone?: string }) {
  return (
    <div className="min-w-0 rounded-lg bg-slate-800/70 px-3 py-2">
      <div className="truncate text-[11px] font-medium uppercase tracking-wide text-slate-400">{label}</div>
      <div className={`text-xl font-bold tabular-nums ${tone}`}>{value}</div>
      {sub && <div className="truncate text-[11px] text-slate-500">{sub}</div>}
    </div>
  )
}

function modelLine(m: ModelInfo | undefined): string {
  if (!m) return ''
  if (!m.loaded) return 'No model loaded'
  const f1 = m.f1_score !== null ? `F1 ${m.f1_score.toFixed(2)}` : 'F1 n/a'
  return `${f1} · ${m.training_samples_count ?? '?'} samples · trained ${ago(m.trained_at)}`
}

export default function StatsBar({ overview, retraining, onRetrain, onLogout }: Props) {
  const s = overview?.stats
  const w = overview?.weather
  return (
    <header className="flex flex-wrap items-center gap-3 border-b border-slate-800 bg-slate-900 px-4 py-2">
      <div className="mr-2 flex items-center gap-2">
        <img src="/icon.svg" alt="" className="h-7 w-7" />
        <span className="font-bold text-white">Command Center</span>
      </div>
      <div className="grid flex-1 grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat
          label="Current rainfall"
          value={s?.rainfall_mm_h != null ? `${s.rainfall_mm_h.toFixed(1)} mm/h` : '–'}
          sub={w ? `${w.is_stale ? 'stale · ' : ''}${ago(w.observed_at)}` : 'no weather data'}
          tone={overview?.is_raining ? 'text-sky-300' : 'text-white'}
        />
        <Stat label="Active hazards" value={String(s?.active_hazards ?? '–')} />
        <Stat
          label="Unverified AI alerts"
          value={String(s?.unverified_ai_alerts ?? '–')}
          tone={s && s.unverified_ai_alerts > 0 ? 'text-amber-300' : 'text-white'}
        />
        <Stat
          label="Ground-truth samples"
          value={String(s?.ground_truth_samples ?? '–')}
          sub={s ? `${s.samples_ready_for_training} new since last training` : undefined}
        />
      </div>
      <div className="flex items-center gap-2">
        <div className="max-w-[18rem] text-right text-[11px] leading-tight text-slate-400" title={overview?.model?.error ?? undefined}>
          <div>{modelLine(overview?.model)}</div>
          {overview?.model?.loaded && <div className="text-slate-500">{trainingMix(overview.model)}</div>}
        </div>
        <button
          onClick={onRetrain}
          disabled={retraining}
          className="rounded-lg bg-violet-600 px-3 py-2 text-sm font-semibold text-white hover:bg-violet-500 disabled:opacity-60"
        >
          {retraining ? 'Retraining…' : 'Retrain AI Model'}
        </button>
        <button onClick={onLogout} className="rounded-lg px-2 py-2 text-sm text-slate-400 hover:text-white" title="Lock">
          Lock
        </button>
      </div>
    </header>
  )
}
