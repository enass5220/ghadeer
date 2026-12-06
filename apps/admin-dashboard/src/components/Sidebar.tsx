import { type CSSProperties, type ReactNode, useCallback, useEffect, useState } from 'react'
import { type Overview, type ReportProps, type SegmentProps, type Segments, type Verification, api } from '../lib/api'
import { SEVERITY, SOURCE_LABEL, ago, isUnconfirmedMachine, pct } from '../lib/format'

export type Tab = 'queue' | 'reports' | 'history'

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

  return (
    <aside className="flex h-full min-h-0 flex-col bg-slate-900 text-slate-100">
      <div role="tablist" className="flex border-b border-slate-800">
        <TabButton active={p.tab === 'queue'} onClick={() => p.onTab('queue')} label="Needs Verification" count={queueSegments.length + anomalies.length} />
        <TabButton active={p.tab === 'reports'} onClick={() => p.onTab('reports')} label="Active Reports" count={reports.length} />
        <TabButton active={p.tab === 'history'} onClick={() => p.onTab('history')} label="History" />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {p.tab === 'queue' && (
          <div className="space-y-2">
            {queueSegments.length + anomalies.length === 0 && <Empty text="Nothing awaiting field confirmation." />}
            {anomalies.map((a) => {
              const seg = a.properties.segment_id !== null ? segById.get(a.properties.segment_id) : undefined
              return (
                <Card key={a.properties.report_id} accent="border-amber-400">
                  <Row
                    title={seg?.road_name ?? 'Unmatched location'}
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
                road={f.properties.segment_id !== null ? segById.get(f.properties.segment_id)?.road_name ?? null : null}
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
        <span className="text-slate-400">confirmed {ago(r.last_confirmed_at)}</span>
      </div>
      <div className="mb-1 h-1.5 w-full overflow-hidden rounded bg-slate-700" title={`Confidence ${Math.round(r.confidence_score)}%`}>
        <div className="h-full bg-blue-500" style={{ width: `${r.confidence_score}%` }} />
      </div>
      <p className="text-xs text-slate-400">
        Confidence {Math.round(r.confidence_score)}% · {r.confirmations_count} confirmed · {r.denials_count} denied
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
              {closing ? 'Closing…' : 'Yes, archive it'}
            </button>
            <Secondary onClick={() => setConfirming(false)}>Cancel</Secondary>
          </>
        ) : (
          <>
            <button onClick={() => setConfirming(true)} className="rounded-md bg-slate-700 px-3 py-1.5 text-xs font-semibold text-red-300 hover:bg-slate-600">
              Force Close / Archive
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
