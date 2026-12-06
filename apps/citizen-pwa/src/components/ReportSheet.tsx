import type { Severity } from '../lib/api'
import BottomSheet from './BottomSheet'

interface Props {
  usingGps: boolean
  submitting: boolean
  onSubmit: (s: Severity) => void
  onClose: () => void
}

const OPTIONS: { level: Severity; label: string; hint: string; cls: string }[] = [
  { level: 1, label: 'Shallow', hint: 'Splashing · pass slowly', cls: 'bg-yellow-500 active:bg-yellow-600' },
  { level: 2, label: 'Deep / Sedan Risk', hint: 'Curb-high water', cls: 'bg-orange-500 active:bg-orange-600' },
  { level: 3, label: 'Impassable', hint: 'Stalled cars · turn around', cls: 'bg-red-600 active:bg-red-700' },
]

export default function ReportSheet({ usingGps, submitting, onSubmit, onClose }: Props) {
  return (
    <BottomSheet title="Report flood here" onClose={onClose} modeless>
      <p className="mb-3 text-sm text-slate-600">
        {usingGps ? 'Using your GPS location.' : 'No GPS fix: placed at the map centre.'} Drag the red pin to adjust.
      </p>
      <div className="grid gap-3">
        {OPTIONS.map((o) => (
          <button
            key={o.level}
            disabled={submitting}
            onClick={() => onSubmit(o.level)}
            className={`${o.cls} min-h-16 rounded-2xl px-5 py-3 text-left text-white shadow disabled:opacity-50`}
          >
            <span className="block text-lg font-bold">{o.label}</span>
            <span className="block text-sm opacity-90">{o.hint}</span>
          </button>
        ))}
      </div>
    </BottomSheet>
  )
}
