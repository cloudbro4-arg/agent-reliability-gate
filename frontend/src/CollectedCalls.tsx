import { useEffect, useState } from 'react'
import { api } from './api'
import type { CallGroup, CallSummary } from './api'
import { EmptyLine, Panel, Split } from './layout'

const n = (v: number | null) => (v === null ? '—' : v.toLocaleString('ko-KR'))
const usd = (v: number | null) => (v === null ? '모름' : `$${v.toFixed(v < 1 ? 4 : 2)}`)
const ms = (v: number | null) => (v === null ? '—' : `${Math.round(v)}ms`)
const SOURCE: Record<string, string> = { sdk: 'SDK', claude_code: 'Claude Code' }

/** 평소 AI 호출(#512). 평가 실행 사용량과 합치지 않는다. */
export function CollectedCalls({ slug }: { slug: string }) {
  const [data, setData] = useState<CallSummary | null>(null)
  useEffect(() => {
    let live = true
    api.callSummary(slug).then((d) => { if (live && Array.isArray(d?.models)) setData(d) }).catch(() => { /* 위 사용량 화면은 그대로 보인다 */ })
    return () => { live = false }
  }, [slug])
  if (!data) return null
  return (
    <Panel title="평소 AI 호출(최근 30일)" id="calls" flush={data.models.length > 0}>
      {data.models.length === 0 ? (
        <EmptyLine>수집한 호출이 없습니다. SDK 기록은 <code>arg calls upload</code>, Claude Code 는 지표 내보내기를 설정합니다(<code>docs/usage-collection.md</code>).</EmptyLine>
      ) : (
        <>
          <p className="note">설정한 도구만 보입니다. Claude Code 비용은 API 정가 환산값이며 실제 지불액이 아닙니다. 게이트웨이 지출과 겹칠 수 있어 합치지 않습니다.</p>
          <Table head="모델" rows={data.models} />
          <Split ratio="1-1">
            <Table head="프롬프트" rows={data.prompts} compact />
            <Table head="키" rows={data.keys} compact />
          </Split>
        </>
      )}
    </Panel>
  )
}

function Table({ head, rows, compact }: { head: string; rows: CallGroup[]; compact?: boolean }) {
  if (rows.length === 0) return <EmptyLine>{head}: 기록이 없습니다.</EmptyLine>
  return (
    <table className="ds-table" aria-label={`${head}별 수집 호출`}>
      <thead><tr><th>{head}</th><th>출처</th><th>호출</th><th>입력</th><th>출력</th>{!compact && <th>캐시 읽기</th>}<th>비용</th>{!compact && <th>지연 p50·p90</th>}</tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={`${r.source}/${r.name}`}>
          <td>{r.name}</td><td>{SOURCE[r.source] ?? r.source}</td><td>{n(r.calls)}</td><td>{n(r.input_tokens)}</td><td>{n(r.output_tokens)}</td>
          {!compact && <td>{n(r.cache_read_tokens)}</td>}<td>{usd(r.cost)}</td>{!compact && <td>{ms(r.latency_p50_ms)} · {ms(r.latency_p90_ms)}</td>}
        </tr>
      ))}</tbody>
    </table>
  )
}
