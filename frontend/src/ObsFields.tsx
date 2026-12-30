import { useState } from 'react'
import type { ObsCatalog, PanelSpec } from './api'
import { LABEL_NAME } from './obsFormat'

/** 지표·묶음·필터·기간을 고르는 칸. 대시보드 패널과 알림 규칙이 같이 쓴다. */
export function PanelFields({ catalog, spec, index, onChange, withTitle = true }: {
  catalog: ObsCatalog; spec: Omit<PanelSpec, 'title'> & { title?: string }; index: number
  onChange: (p: Partial<PanelSpec>) => void; withTitle?: boolean
}) {
  const m = catalog.metrics.find((x) => x.id === spec.metric)
  const n = index + 1
  const [saved, savedValue] = Object.entries(spec.filters)[0] ?? ['', '']
  const [fLabel, setFLabel] = useState(saved)          // kept locally so the value box stays open while it is still empty
  const fValue = fLabel === saved ? savedValue : ''
  const setFilter = (label: string, v: string) => { setFLabel(label); onChange({ filters: label && v ? { [label]: v } : {} }) }
  return (
    <div className="panel-fields">
      {withTitle && <label>제목 <input aria-label={`${n}번 패널 제목`} value={spec.title ?? ''} maxLength={80} required onChange={(e) => onChange({ title: e.target.value })} /></label>}
      <label>지표 <select aria-label={`${n}번 지표`} value={spec.metric} onChange={(e) => {
        const next = catalog.metrics.find((x) => x.id === e.target.value)
        if (next) onChange({ metric: next.id, group_by: next.group_by.includes(spec.group_by ?? '') ? spec.group_by : null, filters: {}, window: next.windowed ? spec.window ?? '1h' : null })
      }}>{catalog.metrics.map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}</select></label>
      {m && m.group_by.length > 0 && (
        <label>묶음 <select aria-label={`${n}번 묶음`} value={spec.group_by ?? ''} onChange={(e) => onChange({ group_by: e.target.value || null })}>
          <option value="">전체 합계</option>
          {m.group_by.map((g) => <option key={g} value={g}>{LABEL_NAME[g] ?? g}별</option>)}
        </select></label>
      )}
      {m && m.filters.length > 0 && (
        <>
          <label>필터 <select aria-label={`${n}번 필터 항목`} value={fLabel} onChange={(e) => setFilter(e.target.value, fValue)}>
            <option value="">없음</option>
            {m.filters.map((f) => <option key={f} value={f}>{LABEL_NAME[f] ?? f}</option>)}
          </select></label>
          {fLabel && <label>값 <input aria-label={`${n}번 필터 값`} value={fValue} maxLength={200} placeholder="예: /v1/projects 또는 500" onChange={(e) => setFilter(fLabel, e.target.value)} /></label>}
        </>
      )}
      {m?.windowed && (
        <label>집계 기간 <select aria-label={`${n}번 집계 기간`} value={spec.window ?? '1h'} onChange={(e) => onChange({ window: e.target.value })}>
          {catalog.windows.map((w) => <option key={w} value={w}>{w}</option>)}
        </select></label>
      )}
    </div>
  )
}
