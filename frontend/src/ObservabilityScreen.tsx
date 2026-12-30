import { useCallback, useEffect, useState } from 'react'
import { api } from './api'
import type { DashboardRow, ObsCatalog, PanelSpec, QueryData } from './api'
import { AlertRulesPanel } from './AlertRulesPanel'
import { EmptyLine, PageHeader, Panel } from './layout'
import { Sparklines } from './ObsChart'
import { PanelFields } from './ObsFields'
import { LABEL_NAME, newPanel } from './obsFormat'

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))
const MAX_PANELS = 24

/** 관측(#96, #565): 대시보드를 고르고, 플랫폼 관리자는 패널을 편집한다. 알림 규칙은 같은 지표 목록을 쓴다. */
export function ObservabilityScreen({ admin }: { admin: boolean }) {
  const [cat, setCat] = useState<ObsCatalog | null>(null)
  const [dashes, setDashes] = useState<DashboardRow[]>([])
  const [sel, setSel] = useState('default')
  const [view, setView] = useState<'dash' | 'alerts'>('dash')
  const [range, setRange] = useState('1h')
  const [editing, setEditing] = useState<{ id: string | null; name: string; panels: PanelSpec[] } | null>(null)
  const [msg, setMsg] = useState('')

  const load = useCallback(async () => {
    try {
      const [c, d] = await Promise.all([api.obsMetrics(), api.dashboards()])
      setCat(c); setDashes(d); setRange((r) => (c.ranges.includes(r) ? r : c.default_range))
    } catch (e) { setMsg(errText(e)) }
  }, [])
  useEffect(() => { void load() }, [load])

  const current = dashes.find((d) => d.id === sel) ?? dashes[0]
  const save = async () => {
    if (!editing) return
    try {
      const body = { name: editing.name.trim(), panels: editing.panels }
      const saved = editing.id ? await api.updateDashboard(editing.id, body) : await api.createDashboard(body)
      setEditing(null); setMsg(''); await load(); setSel(saved.id)
    } catch (e) { setMsg(errText(e)) }
  }
  const remove = async () => {
    if (!current || current.builtin || !window.confirm(`대시보드 '${current.name}' 을(를) 지울까요?`)) return
    try { await api.deleteDashboard(current.id); setSel('default'); await load() } catch (e) { setMsg(errText(e)) }
  }

  const actions = cat?.configured && (
    <div className="row-actions">
      <div role="group" aria-label="관측 보기">
        <button type="button" className={view === 'dash' ? '' : 'btn-ghost'} aria-pressed={view === 'dash'} onClick={() => setView('dash')}>대시보드</button>
        <button type="button" className={view === 'alerts' ? '' : 'btn-ghost'} aria-pressed={view === 'alerts'} onClick={() => setView('alerts')}>알림 규칙</button>
      </div>
      {view === 'dash' && (
        <label>기간 <select aria-label="기간" value={range} onChange={(e) => setRange(e.target.value)}>
          {cat.ranges.map((r) => <option key={r} value={r}>{r}</option>)}
        </select></label>
      )}
    </div>
  )
  return (
    <div className="stack">
      <PageHeader eyebrow="OBSERVABILITY" title="관측" desc="ARG API·게이트 지표(Prometheus). 대시보드를 고르고, 지표가 나빠지면 알림 규칙이 알림 채널로 보냅니다." actions={actions} />
      {msg && <p role="alert" className="error">{msg}</p>}
      {cat && !cat.configured && (
        <Panel><EmptyLine>관측이 구성되지 않았습니다(배포에서 <code>observability.prometheus.enabled=true</code>로 켜세요).</EmptyLine></Panel>
      )}
      {cat?.configured && view === 'alerts' && <AlertRulesPanel catalog={cat} admin={admin} />}
      {cat?.configured && view === 'dash' && current && !editing && (
        <>
          <div className="row-actions">
            <label>대시보드 <select aria-label="대시보드" value={current.id} onChange={(e) => setSel(e.target.value)}>
              {dashes.map((d) => <option key={d.id} value={d.id}>{d.name}{d.builtin ? ' (기본)' : ''}</option>)}
            </select></label>
            {admin && !current.builtin && <button type="button" onClick={() => setEditing({ id: current.id, name: current.name, panels: current.panels })}>편집</button>}
            {admin && <button type="button" className="btn-ghost" onClick={() => setEditing({ id: null, name: `${current.name} 복사`, panels: current.panels })}>복사해서 새로 만들기</button>}
            {admin && !current.builtin && <button type="button" className="btn-ghost" onClick={() => void remove()}>삭제</button>}
          </div>
          <PanelGrid panels={current.panels} range={range} catalog={cat} />
        </>
      )}
      {cat?.configured && view === 'dash' && editing && (
        <DashboardEditor catalog={cat} value={editing} range={range} onChange={setEditing} onSave={() => void save()} onCancel={() => setEditing(null)} />
      )}
    </div>
  )
}

function PanelGrid({ panels, range, catalog }: { panels: PanelSpec[]; range: string; catalog: ObsCatalog }) {
  if (panels.length === 0) return <Panel><EmptyLine>패널이 없습니다.</EmptyLine></Panel>
  return (
    <div className="panel-grid" aria-label="패널">
      {panels.map((p, i) => <PanelView key={i} spec={p} range={range} catalog={catalog} />)}
    </div>
  )
}

function PanelView({ spec, range, catalog }: { spec: PanelSpec; range: string; catalog: ObsCatalog }) {
  const [data, setData] = useState<QueryData | null>(null)
  const [err, setErr] = useState('')
  // only the query fields matter; renaming a panel must not query again. A short delay avoids a query per keystroke
  const q = JSON.stringify([spec.metric, spec.group_by, spec.filters, spec.window])
  useEffect(() => {
    let live = true
    const [metric, group_by, filters, win] = JSON.parse(q) as [string, string | null, Record<string, string>, string | null]
    const t = window.setTimeout(() => {
      api.obsQuery({ title: '', metric, group_by, filters, window: win }, range)
        .then((d) => { if (live) { setData(d); setErr('') } }, (e) => { if (live) setErr(errText(e)) })
    }, 250)
    return () => { live = false; window.clearTimeout(t) }
  }, [q, range])
  const m = catalog.metrics.find((x) => x.id === spec.metric)
  const sub = [spec.group_by && `${LABEL_NAME[spec.group_by] ?? spec.group_by}별`, spec.window,
    ...Object.entries(spec.filters).map(([k, v]) => `${LABEL_NAME[k] ?? k}=${v}`)].filter(Boolean).join(' · ')
  return (
    <div className="card">
      <h3>{spec.title}</h3>
      <p className="note" title={m?.description}>{m?.title ?? spec.metric}{sub ? ` · ${sub}` : ''}</p>
      {err && <p role="alert" className="error">{err}</p>}
      {data && <Sparklines series={data.series} unit={data.unit} />}
    </div>
  )
}

function DashboardEditor({ catalog, value, range, onChange, onSave, onCancel }: {
  catalog: ObsCatalog; value: { id: string | null; name: string; panels: PanelSpec[] }; range: string
  onChange: (v: { id: string | null; name: string; panels: PanelSpec[] }) => void; onSave: () => void; onCancel: () => void
}) {
  const [adding, setAdding] = useState(catalog.metrics[0]?.id ?? '')
  const set = (panels: PanelSpec[]) => onChange({ ...value, panels })
  const patch = (i: number, p: Partial<PanelSpec>) => set(value.panels.map((x, j) => (j === i ? { ...x, ...p } : x)))
  const move = (i: number, d: -1 | 1) => {
    const next = [...value.panels]; const [x] = next.splice(i, 1); next.splice(i + d, 0, x); set(next)
  }
  const add = () => { const m = catalog.metrics.find((x) => x.id === adding); if (m) set([...value.panels, newPanel(m)]) }
  return (
    <Panel title={value.id ? '대시보드 편집' : '새 대시보드'}>
      <form className="dash-editor" aria-label="대시보드 편집" onSubmit={(e) => { e.preventDefault(); onSave() }}>
        <label>이름 <input aria-label="대시보드 이름" value={value.name} maxLength={80} required onChange={(e) => onChange({ ...value, name: e.target.value })} /></label>
        <ol className="panel-edit-list">
          {value.panels.map((p, i) => (
            <li key={i}>
              <PanelFields catalog={catalog} spec={p} index={i} onChange={(x) => patch(i, x)} />
              <div className="row-actions">
                <button type="button" className="btn-ghost" disabled={i === 0} onClick={() => move(i, -1)} aria-label={`${i + 1}번 패널 위로`}>위로</button>
                <button type="button" className="btn-ghost" disabled={i === value.panels.length - 1} onClick={() => move(i, 1)} aria-label={`${i + 1}번 패널 아래로`}>아래로</button>
                <button type="button" className="btn-ghost" onClick={() => set(value.panels.filter((_, j) => j !== i))} aria-label={`${i + 1}번 패널 삭제`}>삭제</button>
              </div>
            </li>
          ))}
        </ol>
        <div className="row-actions">
          <label>지표 <select aria-label="추가할 지표" value={adding} onChange={(e) => setAdding(e.target.value)}>
            {catalog.metrics.map((m) => <option key={m.id} value={m.id}>{m.title}</option>)}
          </select></label>
          <button type="button" className="btn-ghost" onClick={add} disabled={value.panels.length >= MAX_PANELS}>패널 추가</button>
        </div>
        <div className="row-actions">
          <button type="submit" disabled={!value.name.trim()}>저장</button>
          <button type="button" className="btn-ghost" onClick={onCancel}>취소</button>
        </div>
      </form>
      <p className="note">미리 보기({range})</p>
      <PanelGrid panels={value.panels} range={range} catalog={catalog} />
    </Panel>
  )
}
