import { useEffect, useState } from 'react'
import { api } from './api'
import type { DatasetRow, FailureRow, GithubRepoRow, PolicyRow, SetupBody, SetupPreview } from './api'
import { EmptyLine, Panel } from './layout'

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))
const REPO = /^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/

/** 검증된 값으로만 GitHub 주소를 만든다. */
export function prUrl(repo: string, pr: number | null): string | null {
  return REPO.test(repo) && pr !== null && Number.isInteger(pr) && pr > 0 ? `https://github.com/${repo}/pull/${pr}` : null
}

/** 저장소 연결(플랫폼 관리자), 연결 PR(프로젝트 관리자), CI 실패 분류(#506, #517). */
export function GithubPanels({ slug, role, platformAdmin }: { slug: string; role: string; platformAdmin: boolean }) {
  const [repos, setRepos] = useState<GithubRepoRow[]>([])
  const [configured, setConfigured] = useState<boolean | null>(null)
  const [failures, setFailures] = useState<FailureRow[]>([])
  const [msg, setMsg] = useState('')
  // PR 코멘트의 링크(?repo=&pr=)로 들어오면 그 PR 의 분류만 보여 준다
  const [only, setOnly] = useState(() => {
    const q = new URLSearchParams(window.location.search)
    return { repo: q.get('repo') ?? '', pr: Number(q.get('pr')) || null }
  })
  const filtered = Boolean(only.repo || only.pr)
  const load = () => {
    api.githubRepositories().then((r) => { setConfigured(Boolean(r.configured)); setRepos(r.repositories ?? []) }).catch((e) => setMsg(errText(e)))
  }
  useEffect(load, [slug])
  useEffect(() => {
    let live = true
    api.githubFailures(slug, only.repo, only.pr).then((f) => { if (live) setFailures(Array.isArray(f) ? f : []) }).catch((e) => setMsg(errText(e)))
    return () => { live = false }
  }, [slug, only])
  if (configured === null) return msg ? <p role="alert" className="muted">{msg}</p> : null
  const mine = repos.filter((r) => r.project === slug && r.active)
  const act = async (fn: () => Promise<unknown>) => { try { await fn(); setMsg(''); load() } catch (e) { setMsg(errText(e)) } }
  return (
    <>
      <Panel title="GitHub 저장소 연결" id="gh-repos" aside={platformAdmin && configured ? <button onClick={() => void act(api.syncRepositories)}>다시 불러오기</button> : undefined}>
        {!configured && <EmptyLine>GitHub App 설정이 없습니다. <code>docs/github-app.md</code> 의 순서로 App 을 만들고 서버에 ID 와 키를 넣습니다.</EmptyLine>}
        {configured && repos.length === 0 && <EmptyLine>설치된 저장소가 없습니다. GitHub 에서 App 을 저장소에 설치합니다.</EmptyLine>}
        {repos.length > 0 && (
          <table className="ds-table">
            <thead><tr><th>저장소</th><th>공개</th><th>프로젝트</th></tr></thead>
            <tbody>{repos.map((r) => (
              <tr key={r.id}>
                <td>{r.full_name}{r.active ? '' : ' (제거됨)'}</td>
                <td>{r.private ? '비공개' : '공개'}</td>
                <td>{r.project ?? '미연결'} {platformAdmin && (r.project === slug
                  ? <button type="button" className="btn-ghost" onClick={() => void act(() => api.linkRepository(r.id, null))}>연결 해제</button>
                  : <button type="button" className="btn-ghost" onClick={() => void act(() => api.linkRepository(r.id, slug))}>이 프로젝트에 연결</button>)}</td>
              </tr>
            ))}</tbody>
          </table>
        )}
        {platformAdmin && <p className="note">연결을 바꾸면 이후 결과부터 적용합니다.</p>}
        {msg && <p role="alert" className="muted">{msg}</p>}
      </Panel>
      {role === 'admin' && configured && mine.length > 0 && <SetupPr slug={slug} repos={mine} platformAdmin={platformAdmin} />}
      {(failures.length > 0 || filtered) && (
        <Panel title="CI 실패 분류" id="gh-failures" flush aside={filtered ? <button type="button" onClick={() => setOnly({ repo: '', pr: null })}>전체 보기</button> : undefined}>
          {filtered && <p className="note">{only.repo}{only.pr ? ` #${only.pr}` : ''} 만 보는 중입니다.{failures.length === 0 && ' 분류 결과가 없습니다.'}</p>}
          <table className="ds-table">
            <thead><tr><th>저장소</th><th>PR</th><th>작업</th><th>원인</th><th>근거</th></tr></thead>
            <tbody>{failures.map((f) => (
              <tr key={f.id}>
                <td><button type="button" className="btn-ghost" onClick={() => setOnly({ repo: f.repo, pr: null })}>{f.repo}</button></td>
                <td>{f.pr_number === null ? '—' : <button type="button" className="btn-ghost" onClick={() => setOnly({ repo: f.repo, pr: f.pr_number })}>#{f.pr_number}</button>} {prUrl(f.repo, f.pr_number) && <a href={prUrl(f.repo, f.pr_number)!} target="_blank" rel="noreferrer">GitHub</a>}</td>
                <td>{f.job_name}</td>
                <td>{f.label ?? f.status}{f.human_review_needed ? ' (사람 확인)' : ''}</td><td>{f.evidence ? <><code>{f.evidence}</code>{f.evidence_in_log === false && <span className="muted"> (로그에서 찾지 못한 인용)</span>}</> : <span className="muted">없음</span>}</td>
              </tr>
            ))}</tbody>
          </table>
        </Panel>
      )}
    </>
  )
}

function SetupPr({ slug, repos, platformAdmin }: { slug: string; repos: GithubRepoRow[]; platformAdmin: boolean }) {
  const [datasets, setDatasets] = useState<DatasetRow[]>([])
  const [policies, setPolicies] = useState<PolicyRow[]>([])
  const [form, setForm] = useState<SetupBody>({ repository_id: repos[0].id, dataset_id: '', policy_id: '', entry: '', confirm_public_cases: false })
  // 빈 값이면 서버의 승인된 데이터셋, 아니면 `arg init` 의 시작 파일
  const [task, setTask] = useState('')
  const [preview, setPreview] = useState<SetupPreview | null>(null)
  const [done, setDone] = useState<{ number: number; url: string; created: boolean } | null>(null)
  const [msg, setMsg] = useState('')
  useEffect(() => {
    api.datasets(slug).then((d) => setDatasets(d.filter((x) => (x.approved_valid ?? x.approved) && x.labels))).catch((e) => setMsg(errText(e)))
    api.policies(slug).then((p) => setPolicies(p.filter((x) => x.thresholds_approved))).catch((e) => setMsg(errText(e)))
  }, [slug])
  const set = (patch: Partial<SetupBody>) => { setForm({ ...form, confirm_public_cases: false, ...patch }); setPreview(null); setDone(null) }
  const ready = (task || (form.dataset_id && form.policy_id)) && /^[\w.]+:\w+$/.test(form.entry)
  const body = (): SetupBody => (task ? { repository_id: form.repository_id, entry: form.entry, task, confirm_public_cases: form.confirm_public_cases } : form)
  const show = async (e: React.FormEvent) => {
    e.preventDefault()
    try { setPreview(await api.previewSetupPr(slug, body())); setMsg('') } catch (x) { setMsg(errText(x)) }
  }
  const create = async () => { try { setDone(await api.createSetupPr(slug, body())); setMsg('') } catch (x) { setMsg(errText(x)) } }
  return (
    <Panel title="연결 PR 만들기" id="gh-setup">
      <form className="run-form" onSubmit={show} aria-label="연결 PR">
        <label>저장소 <select aria-label="연결할 저장소" value={form.repository_id} onChange={(e) => set({ repository_id: e.target.value })}>
          {repos.map((r) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
        </select></label>
        <label>케이스 <select aria-label="케이스 출처" value={task} onChange={(e) => { setTask(e.target.value); set({}) }}>
          <option value="">승인된 데이터셋</option>
          {['classification', 'summary', 'tool-agent'].map((t) => <option key={t} value={t}>시작 파일: {t}</option>)}
        </select></label>
        {!task && <>
        <label>데이터셋 <select aria-label="연결 데이터셋" value={form.dataset_id} onChange={(e) => set({ dataset_id: e.target.value })}>
          <option value="">승인된 데이터셋 선택</option>{datasets.map((d) => <option key={d.id} value={d.id}>{d.name}@{d.version}</option>)}
        </select></label>
        <label>정책 <select aria-label="연결 정책" value={form.policy_id} onChange={(e) => set({ policy_id: e.target.value })}>
          <option value="">승인된 정책 선택</option>{policies.map((p) => <option key={p.id} value={p.id}>{p.name} v{p.version}</option>)}
        </select></label>
        </>}
        <label>진입점 <input aria-label="진입점" value={form.entry} onChange={(e) => set({ entry: e.target.value })} placeholder="예: myapp.classify:run" /></label>
        <button type="submit" disabled={!ready}>미리보기</button>
      </form>
      {preview && !done && (
        <div>
          {preview.files.map((f) => <details key={f.path}><summary><code>{f.path}</code></summary><pre>{f.content}</pre></details>)}
          {preview.public && <label className="check"><input type="checkbox" checked={form.confirm_public_cases} onChange={(e) => setForm({ ...form, confirm_public_cases: e.target.checked })} /> 공개 저장소입니다. 케이스 내용이 누구에게나 보이는 것을 확인했습니다</label>}
          <button type="button" disabled={preview.public && !form.confirm_public_cases} onClick={() => void create()}>PR 만들기</button>
        </div>
      )}
      {done && <p role="status">{done.created ? 'PR 을 만들었습니다' : '열려 있는 연결 PR 이 있습니다'}: {done.url.startsWith('https://github.com/') ? <a href={done.url} target="_blank" rel="noreferrer">#{done.number}</a> : `#${done.number}`}</p>}
      {!task && <CiKey key={form.repository_id} slug={slug} repo={repos.find((r) => r.id === form.repository_id)?.full_name ?? ''} platformAdmin={platformAdmin} />}
      {msg && <p role="alert" className="muted">{msg}</p>}
    </Panel>
  )
}

/** CI key for one repository: a member with evaluator role in this project only, never the admin's own key. Shown once. */
export function CiKey({ slug, repo, platformAdmin }: { slug: string; repo: string; platformAdmin: boolean }) {
  const [token, setToken] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  if (!repo) return null
  if (!platformAdmin) return <p className="note">병합 전에 저장소 시크릿 <code>ARG_API_TOKEN</code> 이 필요합니다. 플랫폼 관리자에게 이 저장소용 CI 키(evaluator)를 요청하세요.</p>
  const subject = `ci-${repo.replace(/[^A-Za-z0-9._-]/g, '-')}`.slice(0, 200)
  const issue = async () => {
    setBusy(true)
    try {
      await api.setMember(slug, subject, 'evaluator')
      const k = await api.createKey({ name: `GitHub Actions ${repo}`, subject, expires_in_days: 90 })
      setToken(k.token); setMsg('')
    } catch (e) { setMsg(errText(e)) } finally { setBusy(false) }
  }
  return (
    <div className="ci-key" aria-label="CI 키">
      <p>병합 전에 저장소 시크릿 <code>ARG_API_TOKEN</code> 을 넣습니다. 이 키는 <code>{subject}</code> 로 이 프로젝트에서만 evaluator 권한이고 90일 뒤 만료됩니다.</p>
      {!token && <button type="button" disabled={busy} onClick={() => void issue()}>CI 키 발급</button>}
      {token && <>
        <p role="status">지금 한 번만 보입니다. <a href={`https://github.com/${repo}/settings/secrets/actions/new`} target="_blank" rel="noreferrer">저장소 시크릿</a> 에 이름 <code>ARG_API_TOKEN</code> 으로 넣으세요. 폐기는 API 키 탭에서 합니다.</p>
        <code className="secret" aria-label="발급한 CI 키">{token}</code>
      </>}
      {msg && <p role="alert" className="muted">{msg}</p>}
    </div>
  )
}
