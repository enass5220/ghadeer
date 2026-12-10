import { type CSSProperties, type ReactNode, useCallback, useEffect, useState } from 'react'
import { type FieldCheckProps, type Overview, type RecheckProps, type ReportProps, type SegmentProps, type Segments, type Verification, api } from '../lib/api'
import { SEVERITY, SOURCE_LABEL, ago, clock, forecastLine, isUnconfirmedMachine, pct, untilLabel } from '../lib/format'
import { stillThere, stillThereColor, stillThereNote } from '../lib/stillThere'

export type Tab = 'checks' | 'queue' | 'reports' | 'history'

export interface VerifyTarget {
  segment: SegmentProps
  reportId?: string
  context: string
}

interface Props {
  tab: Tab
  onTab: (t: Tab) => void
  overview: Overview | null
  segments: Segments | null
  highlightReportId: string | null
  historyVersion: number
  onVerify: (t: VerifyTarget) => void
  onLocateSegment: (segmentId: number) => void
  onLocateReport: (r: ReportProps, coords: [number, number]) => void
  onForceClose: (reportId: string) => Promise<void>
  onQuickVerify: (segment: SegmentProps, flooded: boolean) => Promise<void>
  onRefreshForecast: () => Promise<void>
  refreshingForecast: boolean
}

function TabButton({ active, onClick, label, count }: { active: boolean; onClick: () => void; label: string; count?: number }) {
  return (
    <button
      role="tab"
      aria-selected={active}
      onClick={onClick}
      className={`flex-1 border-b-2 px-2 py-3 text-sm font-medium ${active ? 'border-blue-500 text-white' : 'border-transparent text-slate-400 hover:text-slate-200'}`}
    >
      {label}
      {count !== undefined && (
        <span className={`ml-1.5 rounded-full px-1.5 py-0.5 text-[11px] ${active ? 'bg-blue-600' : 'bg-slate-700'}`}>{count}</span>
      )}
    </button>
  )
}

export default function Sidebar(p: Props) {
  const queueSegments = p.overview?.needs_verification_segments.features ?? []
  const anomalies = p.overview?.traffic_anomalies.features ?? []
  const reports = (p.overview?.active_reports.features ?? []).filter((f) => !isUnconfirmedMachine(f.properties))
  const segById = new Map((p.segments?.features ?? []).map((f) => [f.properties.segment_id, f.properties]))
  const checks = p.overview?.field_check_segments.features ?? []
  const rechecks = p.overview?.recheck_segments?.features ?? []

  return (
    <aside className="flex h-full min-h-0 flex-col bg-slate-900 text-slate-100">
      <div role="tablist" className="flex border-b border-slate-800">
        <TabButton active={p.tab === 'checks'} onClick={() => p.onTab('checks')} label="Field Check" count={checks.length + rechecks.length} />
        <TabButton active={p.tab === 'queue'} onClick={() => p.onTab('queue')} label="Alerts" count={queueSegments.length + anomalies.length} />
        <TabButton active={p.tab === 'reports'} onClick={() => p.onTab('reports')} label="Active Reports" count={reports.length} />
        <TabButton active={p.tab === 'history'} onClick={() => p.onTab('history')} label="History" />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {p.tab === 'checks' && (
          <div className="space-y-2">
            <div className={`rounded-lg p-3 text-xs ${p.overview?.forecast?.wet_hours ? 'bg-sky-950/70 text-sky-100' : 'bg-slate-800/60 text-slate-300'}`}>
              <p>{forecastLine(p.overview?.forecast ?? null)}</p>
              <div className="mt-2 flex items-center justify-between gap-2 text-[11px] text-slate-400">
                <span>
                  {p.overview?.forecast
                    ? `Updated ${ago(p.overview.forecast.fetched_at)}${p.overview.forecast.is_stale ? ' (stale)' : ''}`
                    : ''}
                </span>
                <button
                  disabled={p.refreshingForecast}
                  onClick={() => void p.onRefreshForecast()}
                  className="rounded-md bg-slate-700 px-2 py-1 font-medium text-slate-100 hover:bg-slate-600 disabled:opacity-50"
                >
                  {p.refreshingForecast ? 'Refreshing…' : 'Refresh forecast'}
                </button>
              </div>
            </div>
            {rechecks.length > 0 && (
              <>
                <h3 className="px-1 pt-1 text-xs font-semibold uppercase tracking-wide text-cyan-300">Still flooded?</h3>
                <p className="px-1 text-[11px] text-slate-500">
                  Flood spots nobody has confirmed for 12 hours or more. Water here rarely drains, so they stay on the drivers' map until
                  someone marks them dry. A dry spot is remembered as a known flood spot for future storms.
                </p>
                {rechecks.map((f) => (
                  <RecheckCard
                    key={f.properties.segment_id}
                    c={f.properties}
                    onLocate={() => p.onLocateSegment(f.properties.segment_id)}
                    onQuick={(flooded) => p.onQuickVerify(f.properties, flooded)}
                  />
                ))}
                <h3 className="px-1 pt-2 text-xs font-semibold uppercase tracking-wide text-slate-400">Likely to flood</h3>
              </>
            )}
            <p className="px-1 text-[11px] text-slate-500">Seeing water somewhere else? Tap any road on the map to mark it flooded.</p>
            {checks.length === 0 && (
              <Empty text={p.overview?.is_raining ? 'No road scores high enough to check right now.' : 'No road is at risk in the forecast. Nothing to check.'} />
            )}
            {checks.length > 0 && (
              <p className="px-1 text-[11px] text-slate-500">
                Roads most likely to flood, worst first. Tap Flooded or Clear when you see the road: every check trains the model.
              </p>
            )}
            {checks.map((f, i) => (
              <FieldCheckCard
                key={f.properties.segment_id}
                rank={i + 1}
                c={f.properties}
                onLocate={() => p.onLocateSegment(f.properties.segment_id)}
                onDetails={() => p.onVerify({ segment: f.properties, context: 'AI forecast' })}
                onQuick={(flooded) => p.onQuickVerify(f.properties, flooded)}
              />
            ))}
          </div>
        )}

        {p.tab === 'queue' && (
          <div className="space-y-2">
            {queueSegments.length + anomalies.length === 0 && <Empty text="Nothing awaiting field confirmation." />}
            {anomalies.map((a) => {
              const seg = a.properties.segment_id !== null ? segById.get(a.properties.segment_id) : undefined
              return (
                <Card key={a.properties.report_id} accent="border-amber-400">
                  <Row
                    title={seg?.road_name ?? a.properties.road_name ?? 'Unmatched location'}
                    badge={<Badge cls="bg-amber-500/20 text-amber-300">Traffic anomaly</Badge>}
                  />
                  <p className="text-xs text-slate-400">
                    Severe slowdown detected {ago(a.properties.created_at)} · confidence {Math.round(a.properties.confidence_score)}%
                  </p>
                  <Actions>
                    {seg && <Primary onClick={() => p.onVerify({ segment: seg, reportId: a.properties.report_id, context: 'Traffic anomaly' })}>Verify in Field</Primary>}
                    <Secondary onClick={() => (seg ? p.onLocateSegment(seg.segment_id) : p.onLocateReport(a.properties, a.geometry.coordinates as [number, number]))}>Locate</Secondary>
                  </Actions>
                </Card>
              )
            })}
            {queueSegments.map((f) => (
              <Card key={f.properties.segment_id} accent="border-red-500">
                <Row title={f.properties.road_name ?? `Segment ${f.properties.segment_id}`} badge={<Badge cls="bg-red-500/20 text-red-300">AI {pct(f.properties.ai_flood_probability)}</Badge>} />
                <p className="text-xs text-slate-400">
                  Basin score {Math.round(f.properties.basin_risk_score)} · last field check {ago(f.properties.last_verified_at)}
                </p>
                <Actions>
                  <Primary onClick={() => p.onVerify({ segment: f.properties, context: 'AI prediction' })}>Verify in Field</Primary>
                  <Secondary onClick={() => p.onLocateSegment(f.properties.segment_id)}>Locate</Secondary>
                </Actions>
              </Card>
            ))}
          </div>
        )}

        {p.tab === 'reports' && (
          <div className="space-y-2">
            {reports.length === 0 && <Empty text="No active citizen reports." />}
            {reports.map((f) => (
              <ReportCard
                key={f.properties.report_id}
                r={f.properties}
                road={
                  (f.properties.segment_id !== null ? segById.get(f.properties.segment_id)?.road_name : null) ??
                  f.properties.road_name ??
                  null
                }
                highlighted={p.highlightReportId === f.properties.report_id}
                onLocate={() => p.onLocateReport(f.properties, f.geometry.coordinates as [number, number])}
                onVerify={() => {
                  const seg = f.properties.segment_id !== null ? segById.get(f.properties.segment_id) : undefined
                  if (seg) p.onVerify({ segment: seg, reportId: f.properties.report_id, context: SOURCE_LABEL[f.properties.source_type] })
                }}
                canVerify={f.properties.segment_id !== null}
                onClose={() => p.onForceClose(f.properties.report_id)}
              />
            ))}
          </div>
        )}

        {p.tab === 'history' && <History version={p.historyVersion} segById={segById} />}
      </div>
    </aside>
  )
}

function RecheckCard({ c, onLocate, onQuick }: {
  c: RecheckProps
  onLocate: () => void
  onQuick: (flooded: boolean) => Promise<void>
}) {
  const [saving, setSaving] = useState<boolean | null>(null)
  const quick = async (flooded: boolean) => {
    setSaving(flooded)
    try {
      await onQuick(flooded)
    } finally {
      setSaving(null)
    }
  }
  const sev = SEVERITY[c.severity_level]
  return (
    <Card accent="border-cyan-400">
      <Row title={c.road_name ?? `Segment ${c.segment_id}`} badge={<Badge cls="bg-cyan-500/20 text-cyan-200">{sev.label}</Badge>} />
      <p className="text-xs text-slate-400">
        Last seen {ago(c.last_seen_at)}
        {c.field_verified_at ? ` · you confirmed it ${ago(c.field_verified_at)}` : ''} ·{' '}
        <span style={{ color: stillThereColor(c.still_there) }}>{stillThere(c.still_there)}% still there</span>
      </p>
      <div className="mt-2 grid grid-cols-2 gap-2">
        <button
          disabled={saving !== null}
          onClick={() => void quick(true)}
          className="rounded-md bg-red-600 py-2 text-sm font-bold text-white hover:bg-red-500 disabled:opacity-50"
        >
          {saving === true ? 'Saving…' : 'Still flooded'}
        </button>
        <button
          disabled={saving !== null}
          onClick={() => void quick(false)}
          className="rounded-md bg-emerald-600 py-2 text-sm font-bold text-white hover:bg-emerald-500 disabled:opacity-50"
        >
          {saving === false ? 'Saving…' : 'Dry now'}
        </button>
      </div>
      <Actions>
        <Secondary onClick={onLocate}>Locate</Secondary>
      </Actions>
    </Card>
  )
}

function FieldCheckCard({ rank, c, onLocate, onDetails, onQuick }: {
  rank: number
  c: FieldCheckProps
  onLocate: () => void
  onDetails: () => void
  onQuick: (flooded: boolean) => Promise<void>
}) {
  const [saving, setSaving] = useState<boolean | null>(null)
  const tone = c.risk >= 0.7 ? 'bg-red-500/20 text-red-300' : c.risk >= 0.4 ? 'bg-orange-500/20 text-orange-300' : 'bg-yellow-500/20 text-yellow-200'
  const accent = c.risk >= 0.7 ? 'border-red-500' : c.risk >= 0.4 ? 'border-orange-500' : 'border-yellow-500'
  const when =
    c.forecast_peak_at && c.forecast_flood_probability >= c.risk
      ? `worst ${untilLabel(c.forecast_peak_at)} (${clock(c.forecast_peak_at)})`
      : 'raining now'
  const quick = async (flooded: boolean) => {
    setSaving(flooded)
    try {
      await onQuick(flooded)
    } finally {
      setSaving(null)
    }
  }
  return (
    <Card accent={accent}>
      <Row
        title={`${rank}. ${c.road_name ?? `Segment ${c.segment_id}`}`}
        badge={<Badge cls={tone}>AI {pct(c.risk)}</Badge>}
      />
      <p className="text-xs text-slate-400">
        {when} · basin {Math.round(c.basin_risk_score)} · last check{' '}
        {c.last_verified_at ? `${ago(c.last_verified_at)} (${c.last_verified_flooded ? 'flooded' : 'clear'})` : 'never'}
      </p>
      <div className="mt-2 grid grid-cols-2 gap-2">
        <button
          disabled={saving !== null}
          onClick={() => void quick(true)}
          className="rounded-md bg-red-600 py-2 text-sm font-bold text-white hover:bg-red-500 disabled:opacity-50"
        >
          {saving === true ? 'Saving…' : 'Flooded'}
        </button>
        <button
          disabled={saving !== null}
          onClick={() => void quick(false)}
          className="rounded-md bg-emerald-600 py-2 text-sm font-bold text-white hover:bg-emerald-500 disabled:opacity-50"
        >
          {saving === false ? 'Saving…' : 'Clear'}
        </button>
      </div>
      <Actions>
        <Secondary onClick={onLocate}>Locate</Secondary>
        <Secondary onClick={onDetails}>Add notes / depth…</Secondary>
      </Actions>
    </Card>
  )
}

function ReportCard({ r, road, highlighted, onLocate, onVerify, canVerify, onClose }: {
  r: ReportProps
  road: string | null
  highlighted: boolean
  onLocate: () => void
  onVerify: () => void
  canVerify: boolean
  onClose: () => Promise<void>
}) {
  const [confirming, setConfirming] = useState(false)
  const [closing, setClosing] = useState(false)
  const sev = SEVERITY[r.severity_level]
  return (
    <Card accent="" style={{ borderLeftColor: sev.color }} highlighted={highlighted}>
      <Row title={road ?? 'Unmatched location'} badge={<Badge cls="bg-slate-700 text-slate-200">{SOURCE_LABEL[r.source_type]}</Badge>} />
      <div className="mb-1 flex items-center gap-2 text-xs">
        <span className="font-semibold" style={{ color: sev.color }}>{sev.label}</span>
        <span className="text-slate-500">·</span>
        <span className="text-slate-400">last seen {ago(r.last_seen_at ?? r.last_confirmed_at)}</span>
      </div>
      <div className="mb-1 flex items-center gap-2" title={stillThereNote(r.confidence_score)}>
        <div className="h-1.5 flex-1 overflow-hidden rounded bg-slate-700">
          <div className="h-full" style={{ width: `${stillThere(r.confidence_score)}%`, background: stillThereColor(r.confidence_score) }} />
        </div>
        <span className="text-xs font-semibold" style={{ color: stillThereColor(r.confidence_score) }}>
          {stillThere(r.confidence_score)}% still there
        </span>
      </div>
      {r.external_place && (
        <p className="mb-1 text-xs text-slate-300" dir="auto">
          {r.external_place}
          {r.external_url && (
            <> · <a className="text-blue-400 underline" href={r.external_url} target="_blank" rel="noreferrer">map link</a></>
          )}
        </p>
      )}
      <p className="text-xs text-slate-400">
        {r.confirmations_count} confirmed · {r.denials_count} said gone · {stillThereNote(r.confidence_score)}
      </p>
      <Actions>
        {confirming ? (
          <>
            <button
              disabled={closing}
              onClick={async () => {
                setClosing(true)
                try {
                  await onClose()
                } finally {
                  setClosing(false)
                  setConfirming(false)
                }
              }}
              className="rounded-md bg-red-600 px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
            >
              {closing ? 'Saving…' : 'Yes, the water is gone'}
            </button>
            <Secondary onClick={() => setConfirming(false)}>Cancel</Secondary>
          </>
        ) : (
          <>
            <button onClick={() => setConfirming(true)} className="rounded-md bg-slate-700 px-3 py-1.5 text-xs font-semibold text-red-300 hover:bg-slate-600">
              Mark Dry / Remove
            </button>
            {canVerify && <Secondary onClick={onVerify}>Verify in Field</Secondary>}
            <Secondary onClick={onLocate}>Locate</Secondary>
          </>
        )}
      </Actions>
    </Card>
  )
}

function History({ version, segById }: { version: number; segById: Map<number, SegmentProps> }) {
  const [items, setItems] = useState<Verification[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false)

  const load = useCallback(async (offset: number) => {
    setLoading(true)
    try {
      const page = await api.verifications(offset)
      setItems((prev) => (offset === 0 ? page.items : [...prev, ...page.items]))
      setTotal(page.total)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load(0)
  }, [load, version])

  return (
    <div className="space-y-2">
      <p className="text-xs text-slate-500">{total} ground-truth samples logged</p>
      {items.map((v) => (
        <Card key={v.verification_id} accent={v.actual_verified_state ? 'border-red-500' : 'border-emerald-500'}>
          <Row
            title={(v.segment_id !== null && segById.get(v.segment_id)?.road_name) || `Segment ${v.segment_id}`}
            badge={
              <Badge cls={v.actual_verified_state ? 'bg-red-500/20 text-red-300' : 'bg-emerald-500/20 text-emerald-300'}>
                {v.actual_verified_state ? 'Flooded' : 'False alarm'}
              </Badge>
            }
          />
          <p className="text-xs text-slate-400">
            Predicted {v.predicted_risk_score ?? '–'} · rain {v.precipitation_1h_mm ?? '–'} mm/h · {v.verified_by ?? 'unknown'} · {ago(v.verified_at)}
          </p>
          {v.admin_notes && <p className="mt-1 text-xs italic text-slate-300">“{v.admin_notes}”</p>}
          {v.ready_for_training && <p className="mt-1 text-[11px] text-violet-300">Queued for retraining</p>}
        </Card>
      ))}
      {items.length < total && (
        <button disabled={loading} onClick={() => load(items.length)} className="w-full rounded-md bg-slate-800 py-2 text-sm text-slate-300 hover:bg-slate-700">
          {loading ? 'Loading…' : 'Load more'}
        </button>
      )}
    </div>
  )
}

function Card({ children, accent, style, highlighted }: { children: ReactNode; accent: string; style?: CSSProperties; highlighted?: boolean }) {
  return (
    <div className={`rounded-lg border-l-4 ${accent} bg-slate-800/60 p-3 ${highlighted ? 'ring-2 ring-blue-500' : ''}`} style={style}>
      {children}
    </div>
  )
}
const Row = ({ title, badge }: { title: string; badge: ReactNode }) => (
  <div className="mb-1 flex items-start justify-between gap-2">
    <span className="truncate font-medium">{title}</span>
    {badge}
  </div>
)
const Badge = ({ cls, children }: { cls: string; children: ReactNode }) => (
  <span className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium ${cls}`}>{children}</span>
)
const Actions = ({ children }: { children: ReactNode }) => <div className="mt-2 flex flex-wrap gap-2">{children}</div>
const Primary = ({ onClick, children }: { onClick: () => void; children: ReactNode }) => (
  <button onClick={onClick} className="rounded-md bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-500">
    {children}
  </button>
)
const Secondary = ({ onClick, children }: { onClick: () => void; children: ReactNode }) => (
  <button onClick={onClick} className="rounded-md px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-700">
    {children}
  </button>
)
const Empty = ({ text }: { text: string }) => <p className="py-8 text-center text-sm text-slate-500">{text}</p>
