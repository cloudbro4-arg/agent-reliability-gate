import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from './api'
import type { AlertEventRow, AlertOp, AlertRuleIn, AlertRuleRow, AlertSeverity, ObsCatalog } from './api'
import { EmptyLine, Panel } from './layout'
import { PanelFields } from './ObsFields'
import { fmtValue, LABEL_NAME } from './obsFormat'

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))
const STATE: Record<AlertRuleRow['state'], [string, string]> = {
  ok: ['정상', 'tone-good'], pending: ['대기', 'tone-warn'], firing: ['발생', 'tone-bad'], nodata: ['데이터 없음', ''],
  error: ['평가 오류', 'tone-warn'], disabled: ['꺼짐', ''],
}
const SEVERITY: Record<AlertSeverity, string> = { critical: '심각', warning: '주의', info: '정보' }
const OPS: AlertOp[] = ['>', '>=', '<', '<=']
const when = (x: string | null) => (x ? new Date(x).toLocaleString('ko-KR') : '없음')

function blank(cat: ObsCatalog): AlertRuleIn {
  const m = cat.metrics.find((x) => x.id === 'error_ratio') ?? cat.metrics[0]
  return { name: '', metric: m.id, group_by: null, filters: {}, window: m.windowed ? '1h' : null, op: '>', threshold: 0.05,
    for_minutes: 5, severity: 'warning', no_data: 'ok' }
}

/** 알림 규칙(#565). 1분마다 평가하고, 발생·해소는 '알림' 화면에서 alert.firing·alert.resolved 를 구독한 채널로 갑니다. */
export function AlertRulesPanel({ catalog, admin }: { catalog: ObsCatalog; admin: boolean }) {
  const [rules, setRules] = useState<AlertRuleRow[] | null>(null)
  const [msg, setMsg] = useState('')
  const [history, setHistory] = useState<{ rule: AlertRuleRow; rows: AlertEventRow[] } | null>(null)
  const load = useCallback(async () => {
    try { setRules(await api.alertRules()); setMsg('') } catch (e) { setMsg(errText(e)) }
  }, [])
  useEffect(() => { void load() }, [load])
  const act = async (fn: () => Promise<unknown>) => { try { await fn(); await load() } catch (e) { setMsg(errText(e)) } }
  const [note, setNote] = useState('')
  const restore = async () => {
    try { const r = await api.restoreDefaultAlerts(); await load(); setNote(r.added ? `기본 규칙 ${r.added}개를 추가했습니다.` : '빠진 기본 규칙이 없습니다.') }
    catch (e) { setMsg(errText(e)) }
  }
  const unit = (r: { metric: string }) => catalog.metrics.find((m) => m.id === r.metric)?.unit ?? ''
  const title = (r: { metric: string }) => catalog.metrics.find((m) => m.id === r.metric)?.title ?? r.metric
  const showHistory = async (r: AlertRuleRow) => {
    try { setHistory({ rule: r, rows: await api.alertEvents(r.id) }) } catch (e) { setMsg(errText(e)) }
  }
  return (
    <>
      {msg && <p role="alert" className="error">{msg}</p>}
      <Panel title="알림 규칙">
        {rules === null ? <p className="muted" role="status">불러오는 중…</p> : rules.length === 0 ? <EmptyLine>규칙이 없습니다.</EmptyLine> : (
          <table className="cases">
            <thead><tr><th>이름</th><th>조건</th><th>상태</th><th>현재 값</th><th>마지막 발생</th><th /></tr></thead>
            <tbody>
              {rules.map((r) => {
                const [label, tone] = STATE[r.state]
                const by = r.group_by ? ` · ${LABEL_NAME[r.group_by] ?? r.group_by}별 하나라도` : ''
                return (
                  <tr key={r.id}>
                    <td>{r.name} <span className="muted">({SEVERITY[r.severity]})</span></td>
                    <td>{title(r)}{r.window ? `(${r.window})` : ''} {r.op} {fmtValue(r.threshold, unit(r))}{by}{r.for_minutes ? ` · ${r.for_minutes}분 지속` : ''}</td>
                    <td><span className={`pill ${tone}`}>{label}</span>{r.last_error && <span className="muted" title={r.last_error}> {r.last_error}</span>}</td>
                    <td>{fmtValue(r.last_value, unit(r))}{r.last_labels.length > 0 && <span className="muted"> · {r.last_labels.join(', ')}</span>}</td>
                    <td>{when(r.last_fired_at)}</td>
                    <td className="row-actions">
                      <button type="button" className="btn-ghost" onClick={() => void showHistory(r)}>이력</button>
                      {admin && <button type="button" className="btn-ghost" onClick={() => void act(() => api.updateAlertRule(r.id, { enabled: !r.enabled }))}>{r.enabled ? '끄기' : '켜기'}</button>}
                      {admin && <button type="button" className="btn-ghost" onClick={() => { if (window.confirm(`규칙 '${r.name}' 을(를) 지울까요?`)) void act(() => api.deleteAlertRule(r.id)) }}>삭제</button>}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
        {admin && (
          <div className="row-actions">
            <button type="button" className="btn-ghost" onClick={() => void restore()}>기본 규칙 다시 추가</button>
            {note && <span role="status" className="muted">{note}</span>}
          </div>
        )}
        <p className="note">1분마다 평가합니다. 새 설치에는 기본 규칙 6개(API 수집 끊김, 5xx 에러, 응답 지연, PR 차단 급증, 평가 실패·지연)가 들어 있고 기준값은 바꿀 수 있습니다. 발생·해소 알림은 &apos;알림&apos; 화면에서 <code>관측 알림 발생</code>·<code>관측 알림 해소</code>를 구독한 채널로 갑니다.</p>
      </Panel>
      {history && (
        <Panel title={`이력: ${history.rule.name}`} aside={<button type="button" className="btn-ghost" onClick={() => setHistory(null)}>닫기</button>}>
          {history.rows.length === 0 ? <EmptyLine>아직 발생한 적이 없습니다.</EmptyLine> : (
            <ul className="check-list">
              {history.rows.map((e, i) => (
                <li key={i}>{when(e.at)} · {e.kind === 'firing' ? '발생' : '해소'} · {fmtValue(e.value, unit(history.rule))}{e.labels.length ? ` · ${e.labels.join(', ')}` : ''}</li>
              ))}
            </ul>
          )}
        </Panel>
      )}
      {admin && <Panel title="규칙 추가"><NewRule catalog={catalog} onDone={load} /></Panel>}
    </>
  )
}

function NewRule({ catalog, onDone }: { catalog: ObsCatalog; onDone: () => Promise<void> }) {
  const [rule, setRule] = useState<AlertRuleIn>(() => blank(catalog))
  const [threshold, setThreshold] = useState(String(blank(catalog).threshold))
  const [msg, setMsg] = useState('')
  const [preview, setPreview] = useState('')
  const unit = catalog.metrics.find((m) => m.id === rule.metric)?.unit ?? ''
  const body = (): AlertRuleIn => ({ ...rule, name: rule.name.trim(), threshold: Number(threshold) })
  const valid = rule.name.trim() !== '' && threshold.trim() !== '' && Number.isFinite(Number(threshold))
  const check = async () => {
    try {
      const r = await api.previewAlertRule(body())
      setPreview(r.met === null ? '지금은 데이터가 없습니다.' : `지금 값 ${fmtValue(r.value, unit)} · ${r.met ? `조건을 만족합니다${r.labels.length ? ` (${r.labels.join(', ')})` : ''}` : '조건을 만족하지 않습니다'}`)
    } catch (e) { setPreview(errText(e)) }
  }
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    try { await api.createAlertRule(body()); setRule(blank(catalog)); setThreshold(String(blank(catalog).threshold)); setMsg(''); setPreview(''); await onDone() } catch (x) { setMsg(errText(x)) }
  }
  return (
    <form className="run-form" aria-label="규칙 추가" onSubmit={submit}>
      <label>이름 <input aria-label="규칙 이름" value={rule.name} maxLength={80} required onChange={(e) => setRule({ ...rule, name: e.target.value })} /></label>
      <PanelFields catalog={catalog} spec={rule} index={0} withTitle={false} onChange={(p) => { setRule({ ...rule, ...p }); setPreview('') }} />
      <label>조건 <select aria-label="비교" value={rule.op} onChange={(e) => setRule({ ...rule, op: e.target.value as AlertOp })}>
        {OPS.map((o) => <option key={o} value={o}>{o}</option>)}
      </select></label>
      <label>기준값{unit === 'ratio' ? '(0~1, 0.05=5%)' : unit === 's' ? '(초)' : ''} <input aria-label="기준값" type="number" step="any" value={threshold} onChange={(e) => setThreshold(e.target.value)} required /></label>
      <label>지속(분) <input aria-label="지속 시간" type="number" min={0} max={1440} value={rule.for_minutes} onChange={(e) => setRule({ ...rule, for_minutes: Math.max(0, Math.min(1440, Number(e.target.value) || 0)) })} /></label>
      <label>심각도 <select aria-label="심각도" value={rule.severity} onChange={(e) => setRule({ ...rule, severity: e.target.value as AlertSeverity })}>
        {(Object.keys(SEVERITY) as AlertSeverity[]).map((s) => <option key={s} value={s}>{SEVERITY[s]}</option>)}
      </select></label>
      <label className="check"><input type="checkbox" checked={rule.no_data === 'firing'} onChange={(e) => setRule({ ...rule, no_data: e.target.checked ? 'firing' : 'ok' })} /> 데이터가 없으면 발생으로 보기(API 가 꺼졌을 때 알림)</label>
      <div className="row-actions">
        <button type="button" className="btn-ghost" disabled={!valid} onClick={() => void check()}>지금 값 확인</button>
        <button type="submit" disabled={!valid}>추가</button>
      </div>
      {preview && <p role="status" className="muted">{preview}</p>}
      {msg && <p role="alert" className="muted">{msg}</p>}
    </form>
  )
}
