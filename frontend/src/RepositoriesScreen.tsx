import { useEffect, useState } from 'react'
import { api } from './api'
import type { PullRequestRow, RepositoryRow, TrendPoint } from './api'
import { GithubPanels } from './GithubPanels'
import { EmptyLine, KpiCard, KpiGrid, PageHeader, Panel, Split } from './layout'

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))
const REPO = /^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/

/** 검증된 값으로만 GitHub 주소를 만든다. */
export function prUrl(repo: string, pr: number | null): string | null {
  return REPO.test(repo) && pr !== null && Number.isInteger(pr) && pr > 0 ? `https://github.com/${repo}/pull/${pr}` : null
}

const num = (v: number | null | undefined, digits = 3) => (v === null || v === undefined ? '—' : Number(v.toPrecision(digits)).toLocaleString('ko-KR'))
const change = (m: PullRequestRow['metrics'][string] | undefined) =>
  m?.change === null || m?.change === undefined ? '—' : `${m.change > 0 ? '+' : ''}${m.change.toFixed(2)}${m.change_kind === 'pp' ? '%p' : m.change_kind === 'pct' ? '%' : ''}`

/** 데이터셋이나 정책이 바뀐 지점에서 선을 끊는다. 값이 없는 점도 끊는다. */
export function segments(points: TrendPoint[], key: 'correctness' | 'tokens' | 'cost'): [number, number][][] {
  const out: [number, number][][] = []
  let cur: [number, number][] = []
  let prev = ''
  points.forEach((p, i) => {
    const ident = `${p.dataset_digest ?? ''}/${p.policy_version ?? ''}`
    const value = p[key]
    if (cur.length && (value === null || ident !== prev)) { out.push(cur); cur = [] }
    if (value !== null) cur.push([i, value])
    prev = ident
  })
  if (cur.length) out.push(cur)
  return out
}

// 1건 비용처럼 작은 값이 0 으로 보이지 않게 유효 숫자로 적는다
const axis = (v: number) => (v !== 0 && Math.abs(v) < 0.01 ? v.toPrecision(2) : num(v))

function Trend({ points, metric, label }: { points: TrendPoint[]; metric: 'correctness' | 'tokens' | 'cost'; label: string }) {
  const segs = segments(points, metric)
  const values = segs.flat().map(([, v]) => v)
  if (!values.length) return <EmptyLine>{label}: 값이 없습니다.</EmptyLine>
  const min = Math.min(...values), max = Math.max(...values), span = max - min || 1
  const x = (i: number) => 10 + (points.length > 1 ? (i / (points.length - 1)) * 280 : 140)
  const y = (v: number) => 70 - ((v - min) / span) * 60
  return (
    <figure className="trend">
      <figcaption>{label} {axis(min)} ~ {axis(max)}</figcaption>
      <svg viewBox="0 0 300 80" role="img" aria-label={`${label} 추세 ${values.length}점`}>
        {segs.map((s, k) => <g key={k}>
          <polyline fill="none" stroke="var(--accent)" strokeWidth="2" points={s.map(([i, v]) => `${x(i)},${y(v)}`).join(' ')} />
          {s.map(([i, v]) => <circle key={i} cx={x(i)} cy={y(v)} r="3" fill="var(--accent)" />)}
        </g>)}
      </svg>
    </figure>
  )
}

/** 저장소·PR 별 판정 기록(#516). */
export function RepositoriesScreen({ slug, role = 'viewer', platformAdmin = false }: { slug: string; role?: string; platformAdmin?: boolean }) {
  const params = new URLSearchParams(window.location.search)
  const [repos, setRepos] = useState<RepositoryRow[] | null>(null)
  const [repo, setRepo] = useState(params.get('repo') ?? '')
  const [pr, setPr] = useState<number | null>(Number(params.get('pr')) || null)
  const [rows, setRows] = useState<PullRequestRow[]>([])
  const [next, setNext] = useState<number | null>(null)
  const [points, setPoints] = useState<TrendPoint[]>([])
  const [history, setHistory] = useState<PullRequestRow[]>([])
  const [error, setError] = useState('')
  const fail = (e: unknown) => setError(errText(e))

  useEffect(() => {
    api.repositories(slug).then((r) => {
      setRepos(r)
      setRepo((cur) => (r.some((x) => x.repo === cur) ? cur : r[0]?.repo ?? ''))
    }).catch(fail)
  }, [slug])
  useEffect(() => {
    if (!repo) return
    let live = true
    api.pullRequests(slug, repo, 0).then((p) => { if (live) { setRows(p.items); setNext(p.next_cursor) } }).catch(fail)
    api.repositoryTrend(slug, repo).then((t) => { if (live) setPoints(t.points) }).catch(fail)
    return () => { live = false }
  }, [slug, repo])
  useEffect(() => {
    setHistory([])
    if (!repo || !pr) return
    let live = true
    api.pullRequest(slug, repo, pr).then((d) => { if (live) setHistory(d.history) }).catch(() => { /* 다른 저장소의 번호면 비워 둔다 */ })
    return () => { live = false }
  }, [slug, repo, pr])

  const current = repos?.find((r) => r.repo === repo)
  return (
    <div className="stack">
      <PageHeader eyebrow="REPOSITORIES" title="저장소" desc="CI 가 올린 저장소·PR 별 판정 기록입니다. 데이터셋이나 정책이 바뀐 지점은 추세선을 끊습니다." />
      {error && <p role="alert" className="muted">{error}</p>}
      {repos && repos.length === 0 && <Panel title="기록 없음" id="repo-empty"><EmptyLine>저장소 정보를 보낸 CI 실행이 아직 없습니다. 워크플로의 <code>arg ci-gate</code> 에 <code>--repo</code> 와 <code>--pr</code> 을 넣습니다.</EmptyLine></Panel>}
      {repos && repos.length > 0 && <>
        <label>저장소 <select aria-label="저장소 선택" value={repo} onChange={(e) => { setRepo(e.target.value); setPr(null) }}>
          {repos.map((r) => <option key={r.repo} value={r.repo}>{r.repo}{r.linked ? '' : ' (미연결)'}</option>)}
        </select></label>
        <KpiGrid>
          <KpiCard label="저장소" value={`${repos.length}개`} />
          <KpiCard label="PR" tone="muted" value={`${current?.pull_requests ?? 0}건`} />
          <KpiCard label="차단" tone={current?.blocked ? 'bad' : 'good'} value={`${current?.blocked ?? 0}건`} sub="PR 의 최신 결정 기준" />
          <KpiCard label="최근 정확도" value={num(current?.latest_correctness)} />
        </KpiGrid>
        <Split ratio="3-2">
          <Panel title="PR" id="repo-prs" flush>
            <table className="ds-table">
              <thead><tr><th>PR</th><th>결정</th><th>정확도</th><th>토큰</th><th>비용</th><th>시각</th></tr></thead>
              <tbody>
                {rows.map((r) => {
                  const url = prUrl(r.repo, r.pr_number)
                  return (
                    <tr key={r.comparison_id} aria-selected={r.pr_number === pr}>
                      <td>{r.pr_number === null ? '—' : <button type="button" className="btn-ghost" onClick={() => setPr(r.pr_number)}>#{r.pr_number}</button>} {url && <a href={url} target="_blank" rel="noreferrer">GitHub</a>}</td>
                      <td>{r.decision ? `${r.decision.effective_decision}${r.decision.mode === 'observe' ? ' (관찰)' : ''}` : '—'}</td>
                      <td>{change(r.metrics.correctness)}</td><td>{change(r.metrics.tokens)}</td><td>{change(r.metrics.cost)}</td>
                      <td>{new Date(r.created_at).toLocaleDateString('ko-KR')}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
            {next !== null && <button type="button" onClick={() => api.pullRequests(slug, repo, next).then((p) => { setRows([...rows, ...p.items]); setNext(p.next_cursor) }).catch(fail)}>더 보기</button>}
          </Panel>
          <Panel title={pr ? `#${pr} 의 결정 이력` : '추세(최근 90일)'} id="repo-side">
            {pr && history.length > 0 && <ul className="check-list">{history.map((h) => <li key={h.comparison_id}>{new Date(h.created_at).toLocaleString('ko-KR')} · {h.decision?.effective_decision ?? '결정 없음'} · {h.head_sha?.slice(0, 7) ?? ''}</li>)}</ul>}
            <Trend points={points} metric="correctness" label="정확도" />
            <Trend points={points} metric="tokens" label="토큰" />
            <Trend points={points} metric="cost" label="비용" />
          </Panel>
        </Split>
      </>}
      <GithubPanels slug={slug} role={role} platformAdmin={platformAdmin} />
    </div>
  )
}
