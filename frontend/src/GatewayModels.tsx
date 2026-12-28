import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from './api'
import type { GatewayModels as Data, LlmModelRow } from './api'
import { EmptyLine, Panel } from './layout'

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))
const STATUS: Record<string, string> = { synced: '반영됨', pending: '반영 대기', error: '실패' }

/** 제공사 모델 중 고른 것만 게이트웨이에 반영한다(#515). 플랫폼 관리자 전용. */
export function GatewayModels({ available }: { available: LlmModelRow[] }) {
  const [data, setData] = useState<Data | null>(null)
  const [pick, setPick] = useState('')
  const [input, setInput] = useState('')
  const [output, setOutput] = useState('')
  const [msg, setMsg] = useState('')
  const load = useCallback(() => api.gatewayModels().then((d) => setData(Array.isArray(d?.models) ? d : null)).catch((e) => setMsg(errText(e))), [])
  useEffect(() => { void load() }, [load])
  if (!data) return null
  if (!data.configured) {
    return (
      <Panel title="평가 게이트웨이" id="gw-models">
        <EmptyLine>게이트웨이를 켜지 않아 여기의 키는 연결 시험과 모델 조회에만 쓰입니다. 켜는 방법: <code>docs/model-gateway.md</code></EmptyLine>
      </Panel>
    )
  }
  const act = async (fn: () => Promise<unknown>) => { try { await fn(); setMsg('') } catch (e) { setMsg(errText(e)) } await load() }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    const m = available.find((x) => `${x.provider_id}/${x.model_id}` === pick)
    if (!m) return
    void act(() => api.putGatewayModel({ provider_id: m.provider_id, model_id: m.model_id,
      input_per_1m: input === '' ? null : Number(input), output_per_1m: output === '' ? null : Number(output) }))
  }
  return (
    <Panel title="게이트웨이에 반영한 모델" id="gw-models">
      <form className="run-form" onSubmit={submit} aria-label="게이트웨이 모델 반영">
        <label>모델 <select aria-label="반영할 모델" value={pick} onChange={(e) => setPick(e.target.value)} required>
          <option value="">선택</option>
          {available.map((m) => <option key={`${m.provider_id}/${m.model_id}`} value={`${m.provider_id}/${m.model_id}`}>{m.model_id} · {m.provider}</option>)}
        </select></label>
        <label>입력 단가(100만 토큰, USD) <input aria-label="입력 단가" type="number" step="any" min="0" value={input} onChange={(e) => setInput(e.target.value)} /></label>
        <label>출력 단가(100만 토큰, USD) <input aria-label="출력 단가" type="number" step="any" min="0" value={output} onChange={(e) => setOutput(e.target.value)} /></label>
        <button type="submit" disabled={!pick}>반영</button>
      </form>
      {msg && <p role="alert" className="error">{msg}</p>}
      {data.models.length > 0 && (
        <table className="ds-table">
          <thead><tr><th>모델</th><th>제공사</th><th>단가</th><th>상태</th><th></th></tr></thead>
          <tbody>{data.models.map((m) => (
            <tr key={m.id}>
              <td>{m.model}</td><td>{m.provider}</td>
              <td>{m.input_per_1m ?? '—'} / {m.output_per_1m ?? '—'}</td>
              <td>{STATUS[m.status] ?? m.status}{m.error ? ` · ${m.error}` : ''}</td>
              <td>
                {m.status !== 'synced' && <button type="button" className="btn-ghost" onClick={() => void act(() => api.retryGatewayModel(m.id))}>다시 시도</button>}
                <button type="button" className="btn-ghost" onClick={() => void act(() => api.deleteGatewayModel(m.id))}>제거</button>
              </td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </Panel>
  )
}
