import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from './api'
import type { GatewayKeyRow, GatewayStatus, GatewayUsage } from './api'
import { EmptyLine, Panel, Split } from './layout'

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))
const usd = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `$${v.toFixed(v < 1 ? 4 : 2)}`)
const PERIODS = [['', '초기화 없음'], ['1d', '매일'], ['7d', '7일마다'], ['30d', '30일마다'], ['1mo', '매월']]

/** 팀 AI 키·예산·사용량(#508, #519). 지출은 게이트웨이를 지난 호출만이다. */
export function GatewayScreen({ slug, role }: { slug: string; role: string }) {
  const admin = role === 'admin'
  const [status, setStatus] = useState<GatewayStatus | null>(null)
  const [keys, setKeys] = useState<GatewayKeyRow[]>([])
  const [usage, setUsage] = useState<GatewayUsage | null>(null)
  const [msg, setMsg] = useState('')

  const load = useCallback(async () => {
    try {
      const s = await api.gatewayStatus(slug)
      setStatus(s)
      if (!s.enabled) return
      if (admin) setKeys(await api.gatewayKeys(slug))
      setUsage(await api.gatewayUsage(slug).catch(() => null))
    } catch (e) { setMsg(errText(e)) }
  }, [slug, admin])
  useEffect(() => { void load() }, [load])

  if (!status) return msg ? <p role="alert" className="error">{msg}</p> : <p className="muted" role="status">불러오는 중…</p>
  if (!status.enabled) {
    return (
      <Panel title="AI 게이트웨이가 꺼져 있습니다" id="gw-off">
        <EmptyLine>서버에서 <code>ENABLE_GATEWAY=1 scripts/install_server.sh</code> 로 켜면 팀 키, 예산, 사용량을 쓸 수 있습니다. 안내: <code>docs/model-gateway.md</code></EmptyLine>
      </Panel>
    )
  }
  const left = status.max_budget_usd !== null && status.spend_usd !== null ? status.max_budget_usd - status.spend_usd : null
  const unknown = status.reachable === false
  return (
    <div className="stack">
      {unknown && <p role="alert" className="error">게이트웨이가 응답하지 않아 지출을 확인할 수 없습니다.</p>}
      <div className="kpi-grid">
        <Kpi label="프로젝트 예산" value={status.max_budget_usd === null ? '없음' : usd(status.max_budget_usd)} />
        <Kpi label="지출" value={unknown ? '확인 불가' : usd(status.spend_usd)} />
        <Kpi label="남은 금액" value={unknown ? '확인 불가' : usd(left)} tone={left !== null && left <= 0 ? 'bad' : undefined} />
        <Kpi label="초기화" value={status.budget_reset_at ? status.budget_reset_at.slice(0, 10) : '—'} />
      </div>
      <p className="note">예산은 절대 상한이 아닙니다. 동시에 처리 중인 호출만큼 넘을 수 있습니다(<code>docs/measurements</code>).</p>
      {msg && <p role="alert" className="error">{msg}</p>}
      {admin && (
        <Split ratio="2-3">
          <div className="stack">
            <Panel title="프로젝트 예산" id="gw-budget">
              <BudgetForm slug={slug} status={status} onSaved={load} />
            </Panel>
            <Panel title="키 발급" id="gw-new">
              <NewKey slug={slug} status={status} onDone={load} />
            </Panel>
          </div>
          <Panel title="키" id="gw-keys" flush={keys.length > 0}>
            {keys.length === 0 ? <EmptyLine>발급한 키가 없습니다.</EmptyLine> : (
              <table className="ds-table">
                <thead><tr><th>이름</th><th>모델</th><th>키 예산</th><th>상태</th></tr></thead>
                <tbody>{keys.map((k) => (
                  <tr key={k.id}>
                    <td>{k.alias}</td><td>{k.models.join(', ')}</td><td>{k.max_budget_usd === null ? '없음' : usd(k.max_budget_usd)}</td>
                    <td>{k.revoked_at ? '폐기' : (
                      <button type="button" className="btn-ghost" onClick={() => {
                        if (window.confirm(`${k.alias} 키를 폐기할까요? 이 키를 쓰는 도구는 호출에 실패합니다.`)) {
                          api.revokeGatewayKey(slug, k.id).then(load).catch((e) => setMsg(errText(e)))
                        }
                      }}>폐기</button>
                    )}</td>
                  </tr>
                ))}</tbody>
              </table>
            )}
          </Panel>
        </Split>
      )}
      <Panel title="최근 30일 사용량" id="gw-usage" flush={Boolean(usage?.models.length)}>
        {!usage ? <EmptyLine>사용량을 확인할 수 없습니다.</EmptyLine> : usage.models.length === 0 ? <EmptyLine>게이트웨이를 지난 호출이 없습니다.</EmptyLine> : (
          <Split ratio="1-1">
            <UsageTable head="모델" rows={usage.models} />
            <UsageTable head="키" rows={usage.keys} />
          </Split>
        )}
      </Panel>
    </div>
  )
}

function Kpi({ label, value, tone }: { label: string; value: string; tone?: 'bad' }) {
  return <div className={`kpi${tone ? ` tone-${tone}` : ' tone-muted'}`}><p className="kpi-label">{label}</p><p className="kpi-value">{value}</p></div>
}

function UsageTable({ head, rows }: { head: string; rows: GatewayUsage['models'] }) {
  return (
    <table className="ds-table" aria-label={`${head}별 사용량`}>
      <thead><tr><th>{head}</th><th>호출</th><th>실패</th><th>토큰</th><th>비용</th></tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={r.name}><td>{r.name}</td><td>{r.api_requests}</td><td>{r.failed_requests}</td><td>{r.prompt_tokens + r.completion_tokens}</td><td>{usd(r.spend)}</td></tr>
      ))}</tbody>
    </table>
  )
}

function BudgetForm({ slug, status, onSaved }: { slug: string; status: GatewayStatus; onSaved: () => Promise<void> }) {
  const [amount, setAmount] = useState(status.max_budget_usd === null ? '' : String(status.max_budget_usd))
  const [period, setPeriod] = useState(status.budget_duration ?? '30d')
  const [msg, setMsg] = useState('')
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    try {
      await api.setGatewayBudget(slug, amount === '' ? null : Number(amount), amount === '' ? null : period || null)
      setMsg('저장했습니다'); await onSaved()
    } catch (x) { setMsg(errText(x)) }
  }
  return (
    <form className="run-form" onSubmit={submit} aria-label="프로젝트 예산">
      <label>금액(USD) <input aria-label="예산 금액" type="number" step="any" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="비우면 없음" /></label>
      <label>초기화 <select aria-label="예산 기간" value={period} onChange={(e) => setPeriod(e.target.value)}>{PERIODS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>
      <button type="submit">저장</button>
      {msg && <p role="status" className="muted">{msg}</p>}
    </form>
  )
}

function NewKey({ slug, status, onDone }: { slug: string; status: GatewayStatus; onDone: () => Promise<void> }) {
  const [alias, setAlias] = useState('')
  const [model, setModel] = useState('')
  const [amount, setAmount] = useState('')
  const [issued, setIssued] = useState<{ key: string; model: string } | null>(null)
  const [msg, setMsg] = useState('')
  if (status.models.length === 0) return <EmptyLine>게이트웨이에 모델이 없습니다. 플랫폼 관리자가 '모델 설정'에서 반영합니다.</EmptyLine>
  const budgeted = amount !== '' || status.max_budget_usd !== null
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    try {
      const k = await api.createGatewayKey(slug, {
        alias: alias.trim(), models: [model], max_budget_usd: amount === '' ? null : Number(amount), budget_duration: amount === '' ? null : '30d',
      })
      setIssued({ key: k.key, model }); setAlias(''); setMsg(''); await onDone()
    } catch (x) { setMsg(errText(x)) }
  }
  const base = status.public_url ?? '<게이트웨이 주소>'
  return (
    <>
      <form className="run-form" onSubmit={submit} aria-label="키 발급">
        <label>이름 <input aria-label="키 이름" value={alias} onChange={(e) => setAlias(e.target.value)} maxLength={60} required /></label>
        <label>모델 <select aria-label="키 모델" value={model} onChange={(e) => setModel(e.target.value)} required>
          <option value="">선택</option>
          {status.models.map((m) => <option key={m.model} value={m.model} disabled={budgeted && !m.priced}>{m.model}{m.priced ? '' : ' · 단가 없음'}</option>)}
        </select></label>
        <label>키 예산(USD) <input aria-label="키 예산" type="number" step="any" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="비우면 없음 · 30일마다" /></label>
        <button type="submit" disabled={!alias.trim() || !model}>발급</button>
        {msg && <p role="alert" className="muted">{msg}</p>}
      </form>
      {issued && (
        <div role="status" className="gw-issued">
          <p><strong>이 키는 지금만 보입니다.</strong> 화면을 닫으면 다시 볼 수 없습니다.</p>
          <pre>{issued.key}</pre>
          <p className="note">Claude Code 설정 예시(PowerShell)</p>
          <pre>{`$env:ANTHROPIC_BASE_URL="${base}"\n$env:ANTHROPIC_AUTH_TOKEN="<위의 키>"\n$env:ANTHROPIC_MODEL="${issued.model}"`}</pre>
          <p className="note">OpenAI 호환 도구의 주소: <code>{base}/v1</code></p>
          <button type="button" className="btn-ghost" onClick={() => setIssued(null)}>닫기</button>
        </div>
      )}
    </>
  )
}
